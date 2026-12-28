"""专家示范的起草、归纳、审核、回退与按场景检索。"""
from __future__ import annotations

import os
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.orm import Session

from .core import Actor, audit, db, require
from .harness_store import (
    Demonstration, Term, Ticket, Version, iso, now, safe_advice, scrub, terms, uid, UNSAFE,
)

router = APIRouter()
staff = require("operator", "agent", "reviewer")
PRODUCT_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$"


class Input(BaseModel):
    """禁止额外字段和隐式类型转换，避免通过表单伪造审核身份或租户。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class ExampleInput(Input):
    """保存专家问题、参考答复、归纳理由与可选的工单来源。"""

    question: str = Field(min_length=2, max_length=800)
    answer: str = Field(min_length=2, max_length=600)
    reason: str = Field(min_length=2, max_length=400)
    product_id: str = Field(default="TRAVEL-01", pattern=PRODUCT_PATTERN)
    ticket_id: str | None = Field(default=None, max_length=64)


class Edit(Input):
    """带修订号的新版本请求，缺少正文时走自动归纳。"""

    revision: int = Field(ge=1)
    summary: str | None = Field(default=None, min_length=2, max_length=600)


class Review(Input):
    """绑定修订号和目标版本的主管决定。"""

    revision: int = Field(ge=1)
    version: int = Field(ge=1)
    decision: Literal["approve", "reject", "rollback", "disable"]


def summarize(answer: str) -> str:
    """从参考答复字符串提取不重复的处置语句，返回归纳字符串，无完整语句抛 422。"""
    sentences = re.split(r"[。！？!？\n]+", answer)
    unique = dict.fromkeys(s.strip() for s in sentences if s.strip() not in ("", "您好", "你好", "谢谢"))
    if not unique:
        raise HTTPException(422, "请填写具体的处置建议")
    # 仅按句去重，不能截断否定或条件。人工提供的文字走独立路径并完整保留。
    return "。".join(unique) + "。"


def find_experience(session: Session, shop: str, product: str, question: str) -> list[dict]:
    """根据 Session、店铺、商品和问题字符串取最相关生效建议列表，数据库故障抛 SQLAlchemyError。"""
    words = terms(question)
    if not words:
        return []
    matches = session.scalars(
        select(Term.demonstration_id).where(
            Term.shop_id == shop, Term.product_id == product, Term.term.in_(words),
        ).group_by(Term.demonstration_id).order_by(func.count().desc(), Term.demonstration_id).limit(30)
    ).all()
    if not matches:
        return []
    rows = session.execute(
        select(Demonstration, Version).join(Version, and_(
            Version.demonstration_id == Demonstration.id, Version.version == Demonstration.active_version,
            Version.shop_id == shop, Version.status == "approved",
        )).where(Demonstration.shop_id == shop, Demonstration.product_id == product,
                 Demonstration.id.in_(matches)).order_by(Version.reviewed_at.desc(), Demonstration.id)
    )
    best, results = 0.0, []
    for demo, version in rows:
        indexed = terms(demo.question)
        score = 2 * len(indexed & words) / (len(indexed) + len(words))
        if score >= 0.6 and score > best and safe_advice(version.summary):
            best = score
            results = [dict(id=demo.id, kind="experience", version=version.version,
                            text=version.summary, product_id=product)]
    return results


def read_demo(session: Session, me: Actor, demo_id: str) -> Demonstration:
    """在 Session 中按 Actor 与字符串标识取示范对象，资源不可见抛 404。"""
    result = session.scalar(select(Demonstration).where(
        Demonstration.shop_id == me.shop_id, Demonstration.id == demo_id,
    ).execution_options(populate_existing=True))
    if not result:
        raise HTTPException(404, "未找到本店示范")
    return result


def serialize_demos(session: Session, me: Actor, rows: list[Demonstration]) -> list[dict]:
    """批量装配 Session 中 Actor 可看的示范及历史，返回字典列表，数据库失败抛 SQLAlchemyError。"""
    if not rows:
        return []
    grouped = {row.id: [] for row in rows}
    versions = session.scalars(select(Version).where(
        Version.shop_id == me.shop_id, Version.demonstration_id.in_(grouped.keys())
    ).order_by(Version.version.desc()).execution_options(populate_existing=True))
    for item in versions:
        grouped[item.demonstration_id].append(dict(
            version=item.version, status=item.status, manual=item.manual, summary=item.summary,
            reviewer=item.reviewer, reviewed_at=iso(item.reviewed_at) if item.reviewed_at else None,
            author=item.author, created_at=iso(item.created_at),
        ))
    return [dict(id=row.id, question=row.question, answer=row.answer, reason=row.reason,
                 product_id=row.product_id, ticket_id=row.ticket_id, revision=row.revision,
                 active_version=row.active_version, versions=grouped[row.id], created_at=iso(row.created_at))
            for row in rows]


@router.get("/tickets")
def tickets(status: Literal["open", "resolved"] | None = None, limit: int = Query(50, ge=1, le=100),
            offset: int = Query(0, ge=0), session: Session = Depends(db), me: Actor = Depends(staff)) -> dict:
    """按可选状态字符串、整数页长及偏移、Session 与 Actor 返回本店工单字典，越权抛 403。"""
    query = select(Ticket).where(Ticket.shop_id == me.shop_id)
    if status:
        query = query.where(Ticket.status == status)
    rows = session.scalars(query.order_by(Ticket.created_at.desc(), Ticket.id).offset(offset).limit(limit))
    return {"items": [dict(id=t.id, run_id=t.run_id, product_id=t.product_id, question=t.question,
                           reason=t.reason, status=t.status, created_at=iso(t.created_at),
                           demonstration_id=t.demonstration_id) for t in rows]}


@router.get("/demonstrations")
def demos(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
          session: Session = Depends(db), me: Actor = Depends(staff)) -> dict:
    """以整数页长及偏移、Session 和 Actor 查询本店示范，返回分页字典，越权抛 403。"""
    rows = session.scalars(select(Demonstration).where(Demonstration.shop_id == me.shop_id)
                           .order_by(Demonstration.created_at.desc(), Demonstration.id).offset(offset).limit(limit))
    return {"items": serialize_demos(session, me, list(rows))}


@router.get("/demonstrations/{demo_id}")
def detail(demo_id: str, session: Session = Depends(db), me: Actor = Depends(staff)) -> dict:
    """按示范标识字符串、Session 和 Actor 返回完整版本字典，不可见抛 404。"""
    return serialize_demos(session, me, [read_demo(session, me, demo_id)])[0]


@router.post("/demonstrations")
def create_example(data: ExampleInput, session: Session = Depends(db), me: Actor = Depends(staff)) -> dict:
    """以 ExampleInput、Session 和 Actor 创建示范并关联工单，返回详情字典，冲突或违规抛 409、422。"""
    # 工单编号不能代替商品授权。正式录入必须明确声明商品，随后仍须复查本店目录或工单归属。
    if os.getenv("ATLAS_ENV") == "production" and "product_id" not in data.model_fields_set:
        raise HTTPException(422, "正式示范必须明确填写本店商品编号")
    question, answer, reason = map(scrub, (data.question, data.answer, data.reason))
    if not safe_advice(answer) or UNSAFE.search(question + reason) or not terms(question):
        raise HTTPException(422, "示范仅可提供安全处置建议，不能包含敏感信息或替代业务规则")
    # 延迟导入避免目录请求模型与示范模型互相初始化。纯对端部署的首条示范必须来自本店工单。
    from .harness_catalog import find_product
    from .harness_providers import config
    product = find_product(session, me.shop_id, data.product_id, lock=True)
    if not product or not product.enabled:
        remote = config(me)["knowledge"] == "peer"
        known = remote and (data.ticket_id or session.scalar(select(Demonstration.id).where(
            Demonstration.shop_id == me.shop_id, Demonstration.product_id == data.product_id).limit(1)))
        if not known:
            raise HTTPException(404, "未找到本店可用于示范的商品")
    demo_id = uid()
    if data.ticket_id is not None:
        # 仅允许本店、同一商品、尚未结单的记录被原子领取，后到的编辑者复用已有结果。
        result = session.execute(update(Ticket).where(
            Ticket.shop_id == me.shop_id, Ticket.id == data.ticket_id, Ticket.product_id == data.product_id,
            Ticket.status == "open", Ticket.demonstration_id.is_(None), Ticket.question == question,
        ).values(status="resolved", demonstration_id=demo_id))
        if not result.rowcount:
            existing = session.scalar(select(Ticket).where(Ticket.shop_id == me.shop_id,
                Ticket.id == data.ticket_id, Ticket.product_id == data.product_id))
            if not existing or not existing.demonstration_id:
                raise HTTPException(404, "未找到对应商品的本店工单")
            return detail(existing.demonstration_id, session, me)
    session.add(Demonstration(id=demo_id, shop_id=me.shop_id, product_id=data.product_id,
                              ticket_id=data.ticket_id, question=question, answer=answer, reason=reason,
                              author=me.user_id))
    session.flush()
    session.add(Version(shop_id=me.shop_id, demonstration_id=demo_id, version=1, manual=False,
                        summary=summarize(answer), author=me.user_id))
    audit(session, me, "harness.example.create", demo_id, {"ticket_id": data.ticket_id})
    session.commit()
    return detail(demo_id, session, me)


def advance(session: Session, me: Actor, demo_id: str, revision: int) -> Demonstration:
    """以 Session、Actor、字符串标识和整数修订号原子抢占新修订，返回示范对象，失败抛 404 或 409。"""
    changed = session.execute(update(Demonstration).where(
        Demonstration.id == demo_id, Demonstration.shop_id == me.shop_id, Demonstration.revision == revision,
    ).values(revision=revision + 1))
    demo = read_demo(session, me, demo_id)
    if not changed.rowcount:
        raise HTTPException(409, "示范已被修改，请刷新并核对版本差异")
    return demo


@router.post("/demonstrations/{demo_id}/versions")
def edit(demo_id: str, data: Edit, session: Session = Depends(db), me: Actor = Depends(staff)) -> dict:
    """按字符串标识、Edit、Session 和 Actor 追加草稿，返回详情字典，版本冲突或违规抛 409、422。"""
    demo = advance(session, me, demo_id, data.revision)
    versions = select(Version).where(Version.shop_id == me.shop_id,
                                      Version.demonstration_id == demo_id).order_by(Version.version.desc())
    latest = session.scalar(versions.limit(1))
    # 自动归纳保留最新未被否决的人工修订，不会重新启用明确驳回的建议。
    manual = session.scalar(versions.where(Version.manual.is_(True), Version.status != "rejected").limit(1))
    summary = data.summary if data.summary is not None else (manual.summary if manual else summarize(demo.answer))
    if not safe_advice(scrub(summary)) or not safe_advice(summary):
        raise HTTPException(422, "不能将敏感内容或业务承诺写入示范")
    session.add(Version(shop_id=me.shop_id, demonstration_id=demo_id, version=latest.version + 1,
                        summary=summary, author=me.user_id, manual=data.summary is not None))
    audit(session, me, "harness.example.edit", demo_id, {"version": latest.version + 1, "revision": demo.revision})
    session.commit()
    return detail(demo_id, session, me)


@router.post("/demonstrations/{demo_id}/review")
def review(demo_id: str, data: Review, session: Session = Depends(db),
           me: Actor = Depends(require("reviewer"))) -> dict:
    """按标识字符串、Review、Session 和主管 Actor 审批或回退，返回详情字典，非法状态抛 409、422。"""
    demo = advance(session, me, demo_id, data.revision)
    item = session.scalar(select(Version).where(Version.shop_id == me.shop_id,
        Version.demonstration_id == demo_id, Version.version == data.version))
    if not item:
        raise HTTPException(404, "未找到目标版本")
    old = demo.active_version
    if data.decision in {"approve", "reject"}:
        if item.status != "draft":
            raise HTTPException(409, "只有待审草稿可批准或驳回")
        item.status = "approved" if data.decision == "approve" else "rejected"
        item.reviewer, item.reviewed_at = me.user_id, now()
    elif item.status != "approved" or (data.decision == "disable") != (old == item.version):
        raise HTTPException(409, "请回退到其他已批准版本，或停用当前版本")
    if data.decision != "reject":
        if data.decision != "disable" and not safe_advice(item.summary):
            raise HTTPException(422, "此版本违反当前业务规则，不能生效")
        demo.active_version = None if data.decision == "disable" else item.version
        # 发布指针与检索词同事务更新，停用后不能通过旧索引继续召回。
        session.execute(delete(Term).where(Term.shop_id == me.shop_id, Term.product_id == demo.product_id,
                                           Term.demonstration_id == demo_id))
        if demo.active_version is not None:
            session.add_all(Term(shop_id=me.shop_id, product_id=demo.product_id, term=word,
                                 demonstration_id=demo_id) for word in terms(demo.question))
    audit(session, me, "harness.example." + data.decision, demo_id,
          {"version": item.version, "previous": old, "active": demo.active_version, "revision": demo.revision})
    session.commit()
    return detail(demo_id, session, me)
