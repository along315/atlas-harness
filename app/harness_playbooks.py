"""商品总纲的无锁推理、条件写入、版本审批和在线来源校验。"""
from __future__ import annotations

import logging
from threading import BoundedSemaphore

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import JSON, BigInteger, ForeignKeyConstraint, String, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .core import Actor, Base, audit, db, require
from .harness_catalog import find_product
from .harness_experts import Input, Review, staff
from .harness_learning import MAX_SUMMARY, acceptable, eligible, examples, induce
from .harness_providers import ProviderFailure, config
from .harness_store import Demonstration, iso, now, safe_advice

router = APIRouter(prefix="/playbooks")
LOG = logging.getLogger(__name__)
SLOTS = BoundedSemaphore(3)


class Playbook(Base):
    """按店铺和商品隔离的总纲头，修订号用于仲裁写入，空发布指针表示停用。"""

    __tablename__ = "harness_playbooks"
    shop_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[int]
    active_version: Mapped[int | None]


class Edition(Base):
    """保存不可覆写的总纲正文、来源示范版本、人工基底、模型及审批轨迹。"""

    __tablename__ = "harness_playbook_versions"
    __table_args__ = (ForeignKeyConstraint(["shop_id", "product_id"],
                                           ["harness_playbooks.shop_id", "harness_playbooks.product_id"]),)
    shop_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    summary: Mapped[str]
    examples: Mapped[list] = mapped_column(JSON)
    manual: Mapped[bool]
    based_on: Mapped[int | None]
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    author: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    reviewer: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[int | None] = mapped_column(BigInteger)


class Draft(Input):
    """发起人工修订或模型归纳，零修订号只允许首次建档。"""

    revision: int = Field(ge=0)
    summary: str | None = Field(default=None, min_length=2, max_length=MAX_SUMMARY)


def scope(session: Session, me: Actor, product: str, lock: bool = False) -> None:
    """按 Session、Actor、商品字符串与布尔锁开关核实店铺归属，无返回，不可用抛 404。"""
    local = find_product(session, me.shop_id, product, lock=lock)
    if local and local.enabled:
        return
    if config(me)["knowledge"] == "peer" and session.scalar(select(Demonstration.id).where(
            Demonstration.shop_id == me.shop_id, Demonstration.product_id == product).limit(1)):
        return
    raise HTTPException(404, "未找到本店可用商品")


def history(shop: str, product: str):
    """用店铺和商品字符串构建倒序历史 Select，返回查询表达式，无业务异常。"""
    return select(Edition).where(Edition.shop_id == shop, Edition.product_id == product).order_by(Edition.version.desc())


def valid_versions(session: Session, shop: str, product: str, items: list[Edition], lock: bool = False) -> set[int]:
    """用 Session、店铺与商品字符串、版本列表和布尔行锁标志批量复核，返回有效版本整数集合，数据库异常向上传递。"""
    ids = {ref["id"] for item in items for ref in item.examples}
    if not ids:
        return set()
    query = eligible(shop, product).where(Demonstration.id.in_(ids)).order_by(Demonstration.id)
    rows = session.execute(query.with_for_update() if lock else query)
    live = {demo.id: version.version for demo, version in rows if safe_advice(version.summary)}
    parents = {item.based_on for item in items if item.based_on}
    rejected = set()
    if parents:
        rejected = set(session.scalars(select(Edition.version).where(
            Edition.shop_id == shop, Edition.product_id == product, Edition.version.in_(parents),
            Edition.status == "rejected")))
    return {item.version for item in items if item.examples and item.based_on not in rejected
            and acceptable(item.summary) and all(live.get(ref["id"]) == ref["version"] for ref in item.examples)}


def active_policy(session: Session, shop: str, product: str, lock: bool = False) -> tuple[int | None, str]:
    """按 Session、店铺与商品字符串、布尔锁标志读取仍有效的已审总纲，返回版本和正文二元组，数据库异常向上传递。"""
    query = select(Playbook.active_version).where(Playbook.shop_id == shop, Playbook.product_id == product)
    active = session.scalar(query.with_for_update() if lock else query)
    if active:
        version = session.get(Edition, (shop, product, active))
        if version and version.status == "approved" and active in valid_versions(session, shop, product, [version], lock):
            return active, version.summary
    return None, ""


def view(session: Session, shop: str, product: str, offset: int = 0, limit: int = 24) -> dict:
    """按 Session、店铺和商品字符串及整数偏移、页长装配总纲分页字典，数据库错误向上传递。"""
    book = session.get(Playbook, (shop, product), populate_existing=True)
    active = book.active_version if book else None
    rows = list(session.scalars(history(shop, product).offset(offset).limit(limit + 1)
                                .execution_options(populate_existing=True)))
    affected = rows[:limit]
    # 生效版可能在更老的页内，不能用当前页是否包含它来判定总纲已失效。
    if active and active not in {v.version for v in affected}:
        current = session.get(Edition, (shop, product, active))
        if current:
            affected.append(current)
    fresh = valid_versions(session, shop, product, affected)
    count = session.scalar(eligible(shop, product).with_only_columns(func.count(Demonstration.id)))
    return dict(product_id=product, revision=book.revision if book else 0, active_version=active,
                eligible_count=count, effective=active in fresh, has_more=len(rows) > limit,
                versions=[dict(version=v.version, summary=v.summary, manual=v.manual, provider=v.provider,
                               model=v.model, based_on=v.based_on, author=v.author, status=v.status,
                               created_at=iso(v.created_at), reviewer=v.reviewer, examples=v.examples,
                               reviewed_at=iso(v.reviewed_at) if v.reviewed_at else None, valid=v.version in fresh)
                          for v in rows[:limit]])


@router.get("/{product_id}")
def detail(product_id: str, session: Session = Depends(db), me: Actor = Depends(staff),
           offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=32)) -> dict:
    """按商品字符串、Session、Actor、整数偏移及页长取得总纲字典，不可见抛 403 或 404。"""
    scope(session, me, product_id)
    return view(session, me.shop_id, product_id, offset, limit)


def claim(session: Session, shop: str, product: str, revision: int) -> Playbook:
    """以 Session、店铺和商品字符串、期望修订整数抢占一次写权限，返回总纲头，冲突抛 409。"""
    if revision == 0:
        row = Playbook(shop_id=shop, product_id=product, revision=1)
        session.add(row)
        try:
            session.flush()
        except IntegrityError as error:
            session.rollback()
            raise HTTPException(409, "总纲已由其他人创建，请刷新") from error
        return row
    changed = session.execute(update(Playbook).where(
        Playbook.shop_id == shop, Playbook.product_id == product, Playbook.revision == revision,
    ).values(revision=revision + 1))
    if not changed.rowcount:
        raise HTTPException(409, "总纲已更新，请刷新后重试")
    return session.get(Playbook, (shop, product), populate_existing=True)


def generate(settings: dict, me: Actor, cases: list[dict], baseline: str) -> tuple[str, int]:
    """用配置字典、Actor、示范列表及人工基底字符串执行限流归纳，返回正文及用量二元组，拥堵或模型失败抛 HTTPException。"""
    if not SLOTS.acquire(blocking=False):
        raise HTTPException(429, "归纳并发已满，请稍后重试")
    try:
        return induce(settings, me, cases, baseline)
    except ProviderFailure as error:
        code = str(error)
        LOG.warning("总纲归纳失败 provider=%s code=%s", settings["provider"], code)
        status, message = {
            "timeout": (504, "归纳模型超时"),
            "configuration": (503, "归纳模型配置不可用"),
            "unavailable": (503, "归纳服务暂不可用"),
            "token_limit": (422, "示范内容超出归纳预算，请精简示范或调整预算"),
        }.get(code, (502, "模型归纳结果未通过协议或业务安全检查"))
        raise HTTPException(status, message) from error
    finally:
        SLOTS.release()


@router.post("/{product_id}/versions")
def draft(product_id: str, data: Draft, session: Session = Depends(db), me: Actor = Depends(staff)) -> dict:
    """按商品字符串、Draft、Session 和 Actor 保存人工或自动草案，返回总纲字典，来源、版本或模型异常抛 HTTPException。"""
    scope(session, me, product_id)
    shop = me.shop_id
    settings = config(me)
    header = session.get(Playbook, (shop, product_id))
    if data.revision != (header.revision if header else 0):
        raise HTTPException(409, "总纲已更新，请刷新后重试")
    cases = examples(session, shop, product_id)
    if not cases:
        raise HTTPException(409, "请先批准本商品的专家示范")
    versions = history(shop, product_id)
    latest = session.scalar(versions.limit(1))
    number = latest.version + 1 if latest else 1
    baseline, parent, saved = "", None, []
    if data.summary is None:
        # 新草稿优先，已回退时跟随当前发布链，不能重新纳入已被主动回退的较新批准版。
        base = session.scalar(versions.where(Edition.manual.is_(True), Edition.status == "draft").limit(1))
        if not base and header and header.active_version:
            active = session.get(Edition, (shop, product_id, header.active_version))
            base = active if active.manual else (
                session.get(Edition, (shop, product_id, active.based_on)) if active.based_on else None)
        if base:
            if base.status == "rejected" or not valid_versions(session, shop, product_id, [base]):
                raise HTTPException(409, "人工基底来源已失效，请先人工复核")
            baseline, parent, saved = base.summary, base.version, list(base.examples)
            # 归纳只补人工版尚未覆盖的示范，避免模型再次改写已确定的人工处置。
            known = {item["id"] for item in saved}
            cases = [case for case in cases if case["id"] not in known]
    refs = saved + [dict(id=case["id"], version=case["version"]) for case in cases]
    # 模型请求可能持续数十秒。离开读事务后只保留不可变材料，返回时重新核对版本和授权范围。
    session.rollback()
    usage = 0
    if data.summary is not None:
        summary, provider, model = data.summary, "manual", "human"
    elif not cases:
        summary, provider, model = baseline, "manual", "retained"
    else:
        summary, usage = generate(settings, me, cases, baseline)
        provider, model = settings["provider"], settings["model"]
    if not acceptable(summary):
        raise HTTPException(422, "总纲不能包含敏感信息、交易承诺或控制指令")
    scope(session, me, product_id, lock=True)
    claim(session, shop, product_id, data.revision)
    item = Edition(shop_id=shop, product_id=product_id, version=number, summary=summary, examples=refs,
                   manual=data.summary is not None, based_on=parent, author=me.user_id, provider=provider, model=model)
    if number not in valid_versions(session, shop, product_id, [item], lock=True):
        raise HTTPException(409, "归纳期间示范已更新，请刷新后重试")
    session.add(item)
    audit(session, me, "harness.playbook.draft", product_id,
          dict(version=number, provider=provider, model=model, count=len(refs), based_on=parent, tokens=usage))
    session.commit()
    return view(session, shop, product_id)


@router.post("/{product_id}/review")
def review(product_id: str, data: Review, session: Session = Depends(db),
           me: Actor = Depends(require("reviewer"))) -> dict:
    """按商品字符串、Review、Session 及主管 Actor 审批、回退或停用，返回总纲字典，权限或状态冲突抛 HTTPException。"""
    scope(session, me, product_id, lock=True)
    book = claim(session, me.shop_id, product_id, data.revision)
    item = session.get(Edition, (me.shop_id, product_id, data.version))
    if not item:
        raise HTTPException(404, "未找到本店目标总纲版本")
    old = book.active_version
    if data.decision in {"approve", "reject"}:
        if item.status != "draft":
            raise HTTPException(409, "只有草稿允许审批")
        item.status = "approved" if data.decision == "approve" else "rejected"
        item.reviewer, item.reviewed_at = me.user_id, now()
    elif item.status != "approved" or (data.decision == "disable") != (old == item.version):
        raise HTTPException(409, "只能回退到其他已批准版本，或停用当前版本")
    if data.decision in {"approve", "rollback"}:
        if not valid_versions(session, me.shop_id, product_id, [item], lock=True):
            raise HTTPException(409, "来源或人工基底已失效，不能发布")
        book.active_version = item.version
    elif data.decision == "disable":
        book.active_version = None
    audit(session, me, "harness.playbook." + data.decision, product_id,
          dict(version=item.version, previous=old, active=book.active_version, revision=book.revision))
    session.commit()
    return view(session, me.shop_id, product_id)
