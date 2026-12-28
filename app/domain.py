"""工具运行时的同源 API、合成种子及运行访问控制。"""
from __future__ import annotations

import hashlib
import json
import os
import re

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response
from pydantic import Field
from sqlalchemy import and_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import harness_catalog, harness_experts, harness_playbooks
from .core import Actor, actor, audit, db, peer, require
from .harness_experts import Input, PRODUCT_PATTERN
from .harness_loop import QUEUE_TTL_MS, execute
from .harness_providers import config, intents
from .harness_store import Reference, Run, iso, now, scrub, uid
from .harness_tools import NOTES, REGISTRY

router = APIRouter()
router.include_router(harness_experts.router)
router.include_router(harness_catalog.router)
router.include_router(harness_playbooks.router)
HANDLE = r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$"
TERMINAL = ("completed", "handoff", "cancelled")


class RunInput(Input):
    """业务调用方只能提供问题、商品和请求标识，可主动调低本轮步数。"""

    message: str = Field(min_length=1, max_length=2000)
    product_id: str = Field(default="TRAVEL-01", pattern=PRODUCT_PATTERN)
    session_id: str = Field(pattern=HANDLE)
    request_id: str = Field(default_factory=uid, pattern=HANDLE)
    max_steps: int | None = Field(default=None, ge=1, le=16)
    background: bool = False


def seed(session: Session, shop_id: str) -> None:
    """向 Session 按店铺标识字符串幂等插入已审合成索引，无返回，数据库异常由外层事务处理。"""
    if shop_id not in {"shop-a", "shop-b"}:
        return
    if not harness_catalog.find_product(session, shop_id, "TRAVEL-01"):
        session.add(harness_catalog.LocalProduct(shop_id=shop_id, product_id="TRAVEL-01", title="远行服务包"))
    count = "两" if shop_id == "shop-a" else "一"
    samples = [
        ("guide", "knowledge", f"远行服务包附{count}份使用指南。", True),
        ("photo", "image", "远行服务包介绍图", True),
        ("clip", "video", "远行服务包使用讲解", True),
        ("discarded", "knowledge", "远行服务包附四份使用指南。", False),
    ]
    existing = set(session.scalars(select(Reference.key).where(
        Reference.shop_id == shop_id, Reference.product_id == "TRAVEL-01",
    )))
    for key, kind, text, approved in samples:
        if key not in existing:
            row = Reference(id=uid(), shop_id=shop_id, product_id="TRAVEL-01", key=key,
                            kind=kind, text=text, approved=approved, version=1,
                            start_seconds=125 if kind == "video" else None)
            session.add(row)
            if kind == "knowledge":
                session.flush()
                question = "远行服务包附几份使用指南？" if approved else "已撤回的指南说明"
                harness_catalog.append_edition(session, row, question, "seed")
    session.flush()


def scope(me: Actor, write: bool = False) -> tuple:
    """依据 Actor 和布尔写入标志返回运行的 SQL 条件元组，无业务异常。"""
    if me.role == "admin" or (not write and me.role in {"agent", "operator", "reviewer"}):
        return (Run.shop_id == me.shop_id,)
    return (Run.shop_id == me.shop_id, Run.user_id == me.user_id)


def get_run(session: Session, me: Actor, run_id: str, write: bool = False) -> Run:
    """按 Session、Actor、字符串标识及布尔写入模式读取 Run，不可见时审计并抛 404。"""
    row = session.scalar(select(Run).where(Run.id == run_id, *scope(me, write))
                         .execution_options(populate_existing=True))
    if not row:
        audit(session, me, "harness.access.denied", "run",
              {"reference": hashlib.sha256(run_id.encode()).hexdigest()[:16]})
        session.commit()
        raise HTTPException(404, "未找到可访问的运行")
    return row


def public(row: Run, me: Actor) -> dict:
    """从 Run 与当前 Actor 投影前端权限和咨询结果字典，不返回租约和内部身份，损坏配置抛 KeyError。"""
    timestamp = now()
    expired = ((row.status == "running" and row.lease_until <= timestamp) or
               (row.status == "queued" and row.created_at <= timestamp - QUEUE_TTL_MS))
    # 在风控审查结束前不通过轮询暴露来源正文，防止中间结果绕过出站门禁。
    sources = row.sources if row.status in {"completed", "handoff"} else []
    reason = "interrupted" if expired else row.reason
    return dict(id=row.id, session_id=row.session_id, product_id=row.product_id, trace_id=row.trace_id,
                provider=row.config["provider"], model=row.config["model"],
                can_control=me.role == "admin" or row.user_id == me.user_id,
                can_forget=row.user_id == me.user_id,
                status="interrupted" if expired else row.status, message=row.message, answer=row.answer,
                reason=reason, reason_text=NOTES.get(reason, ""), steps=row.steps, sources=sources,
                ticket_id=row.ticket_id, created_at=iso(row.created_at), updated_at=iso(row.updated_at),
                elapsed_ms=row.elapsed_ms, model_steps=row.model_steps, tool_calls=row.tool_calls,
                max_steps=row.config["limits"]["max_steps"], retries=row.retries, tokens=row.tokens,
                usage=row.config.get("usage", []), playbook_version=row.config.get("playbook_version"),
                experience_mode=row.config.get("experience_mode", "none"),
                experience_version=next((s["version"] for s in sources if s["kind"] == "experience"), None),
                quote_requested=any(source["kind"] == "quote" for source in sources), purged=row.purged)


@router.get("/runtime")
def runtime(me: Actor = Depends(actor), session: Session = Depends(db)) -> dict:
    """按当前 Actor 与 Session 返回适配模式、预算和本店演练能力的字典，错误配置抛 503。"""
    settings = config(me)
    tools = [dict(**tool.declaration()["function"], parallel=tool.parallel, dependency=tool.dependency,
                  timeout_ms=settings["limits"]["tool_timeout_ms"]) for tool in REGISTRY.values()
             if me.role in tool.roles]
    sample = None
    if (settings["provider"] == "offline" and settings["knowledge"] == settings["assets"] == "local"
            and os.getenv("ATLAS_ENV", "").strip().lower() != "production"):
        # 只认可本店当前仍启用且来自合成初始化的已审资料，不把客户自有的第一个商品当演练商品。
        edition, product = harness_catalog.ReferenceEdition, harness_catalog.LocalProduct
        sample = session.scalar(select(Reference.product_id).join(edition, and_(
            edition.shop_id == Reference.shop_id, edition.reference_id == Reference.id,
            edition.version == Reference.version,
        )).join(product, and_(product.shop_id == Reference.shop_id, product.product_id == Reference.product_id))
            .where(Reference.shop_id == me.shop_id, Reference.approved.is_(True), edition.author == "seed",
                   edition.approved.is_(True), product.enabled.is_(True)).order_by(Reference.product_id).limit(1))
    return dict(**settings, tools=tools, demo_enabled=bool(sample), demo_product_id=sample or "")


@router.get("/runtime/ready")
def ready(me: Actor = Depends(actor)) -> dict:
    """依据当前 Actor 检查必需适配器的店铺绑定，返回配置就绪字典，缺少依赖抛 503。"""
    settings = config(me)
    if not settings["ready"]:
        raise HTTPException(503, "本店缺少必要配置：" + "、".join(settings["missing"]))
    return {"ready": True, "provider": settings["provider"], "scope": "configuration"}


@router.get("/runs")
def runs(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
         trace_id: str | None = Query(None, max_length=64), session: Session = Depends(db),
         me: Actor = Depends(actor)) -> dict:
    """按整数页长和偏移、可选追踪串、Session 及 Actor 返回本店运行列表字典，数据库错误向上传递。"""
    query = select(Run).where(*scope(me))
    if trace_id is not None:
        query = query.where(Run.trace_id == trace_id)
    rows = session.scalars(query.order_by(Run.created_at.desc(), Run.id).offset(offset).limit(limit))
    return {"items": [public(row, me) for row in rows]}


@router.get("/runs/{run_id}")
def run_detail(run_id: str, session: Session = Depends(db), me: Actor = Depends(actor)) -> dict:
    """按字符串标识、Session 和 Actor 返回运行详情字典，越权或不存在抛 404。"""
    return public(get_run(session, me, run_id), me)


@router.post("/runs")
def start(data: RunInput, background_tasks: BackgroundTasks, session: Session = Depends(db),
          me: Actor = Depends(actor)) -> dict:
    """以 RunInput、后台任务容器、Session 和 Actor 开始运行，返回快照字典，冲突或超额抛 409、422。"""
    settings = config(me)
    if me.role == "service" and data.background:
        raise HTTPException(422, "服务调用仅支持同步获取结果")
    if data.max_steps is not None:
        if data.max_steps > settings["limits"]["max_steps"]:
            raise HTTPException(422, "步数不能超过服务端上限")
        settings["limits"]["max_steps"] = data.max_steps
    message = scrub(data.message)
    if not message:
        raise HTTPException(422, "请填写有效问题")
    fingerprint = hashlib.sha256(json.dumps(
        data.model_dump(exclude={"background", "request_id"}), sort_keys=True, ensure_ascii=False,
    ).encode()).hexdigest()
    key_query = select(Run).where(Run.shop_id == me.shop_id, Run.user_id == me.user_id,
                                  Run.request_id == data.request_id)
    existing = session.scalar(key_query)
    if not existing:
        # 保留已存在请求的幂等回读。新运行不得从旧协议默认值推断商品，跨服务工具也遵循同一规则。
        if os.getenv("ATLAS_ENV") == "production" and "product_id" not in data.model_fields_set:
            raise HTTPException(422, "正式运行必须明确填写本店商品编号")
        if "local" in {settings["knowledge"], settings["assets"]}:
            product = harness_catalog.find_product(session, me.shop_id, data.product_id)
            if product and product.enabled:
                settings["local_revision"] = product.revision
            elif settings["knowledge"] == settings["assets"] == "local":
                # 本地商品即使没有已审知识也可走工单。空库和已停用商品均不能靠样本编号绕过登记。
                audit(session, me, "harness.access.denied", "product")
                session.commit()
                raise HTTPException(404, "本店未登记或已停用此商品")
        settings["playbook_version"], _ = harness_playbooks.active_policy(session, me.shop_id, data.product_id)
        # 只带入同一调用者上一轮的意图，商品切换时清空。历史答复、金额和来源不进入模型输入。
        previous = session.scalar(select(Run).where(
            Run.shop_id == me.shop_id, Run.user_id == me.user_id, Run.session_id == data.session_id,
            Run.status == "completed", Run.purged.is_(False),
        ).order_by(Run.created_at.desc(), Run.id).limit(1))
        labels = sorted(intents(previous.message, previous.previous_intents)) if (
            previous and previous.product_id == data.product_id) else []
        row = Run(shop_id=me.shop_id, user_id=me.user_id, request_id=data.request_id, fingerprint=fingerprint,
                  product_id=data.product_id, session_id=data.session_id, config=settings, message=message,
                  previous_intents=labels)
        try:
            session.add(row)
            session.flush()
            audit(session, me, "harness.queued", row.id, {"trace_id": row.trace_id, "provider": settings["provider"]})
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.scalar(key_query)
            if not existing:
                raise
    if existing:
        if existing.fingerprint != fingerprint or existing.purged:
            raise HTTPException(409, "请求编号已被占用，请使用新的编号")
        return public(existing, me)
    if data.background:
        background_tasks.add_task(execute, row.id, me)
        return public(row, me)
    execute(row.id, me)
    return run_detail(row.id, session, me)


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, session: Session = Depends(db), me: Actor = Depends(actor)) -> dict:
    """用字符串标识、Session 及 Actor 撤回运行，返回当前快照字典，越权抛 404，终态冲突抛 409。"""
    row = get_run(session, me, run_id, True)
    changed = session.execute(update(Run).where(*scope(me, True), Run.id == run_id,
        Run.status.in_(("queued", "running", "interrupted"))).values(
            status="cancelled", reason="cancelled", lease="", lease_until=0, updated_at=now(),
            answer="", sources=[]))
    if changed.rowcount:
        audit(session, me, "harness.cancelled", run_id, {"trace_id": row.trace_id})
    session.commit()
    result = run_detail(run_id, session, me)
    if result["status"] != "cancelled":
        raise HTTPException(409, "运行已经结束")
    return result


@router.post("/runs/{run_id}/resume")
def resume(run_id: str, session: Session = Depends(db), me: Actor = Depends(actor)) -> dict:
    """按字符串标识、Session 与 Actor 接管超时或中断任务，返回详情字典，失权或冲突抛 404、409。"""
    get_run(session, me, run_id, True)
    session.rollback()
    execute(run_id, me, resume=True)
    return run_detail(run_id, session, me)


@router.get("/runs/{run_id}/media/{media_id}")
def media(run_id: str, media_id: str, byte_range: str | None = Header(None, alias="Range"),
          session: Session = Depends(db), me: Actor = Depends(actor)) -> Response:
    """按运行、媒体标识字符串、可选字节范围、Session 和 Actor 返回媒体 Response，拒绝抛 404、416、502。"""
    row = get_run(session, me, run_id)
    source = next((s for s in public(row, me)["sources"] if s["id"] == media_id and s["kind"] in {"image", "video"}), None)
    if not source or row.config["assets"] != "peer" or not re.fullmatch("[a-zA-Z0-9_-]{1,100}", media_id):
        raise HTTPException(404, "媒体不可见")
    if byte_range and not re.fullmatch(r"bytes=(?:\d{1,15}-\d{0,15}|-\d{1,15})", byte_range):
        raise HTTPException(416, "字节范围无效")
    session.rollback()
    response = peer("atlas-assets", me, "GET", "/api/media/" + media_id,
                    headers={"Range": byte_range} if byte_range else {}, timeout=10)
    if response.status_code not in {200, 206}:
        raise HTTPException(416 if response.status_code == 416 else 404, "媒体不可用")
    mime = response.headers.get("content-type", "").split(";")[0]
    if mime not in {"image/png", "image/jpeg", "image/webp", "video/mp4", "video/webm"}:
        raise HTTPException(502, "媒体格式无效")
    return Response(content=response.content, status_code=response.status_code, media_type=mime,
                    headers={k: response.headers[k] for k in ("accept-ranges", "content-range") if k in response.headers})


def purge(session: Session, me: Actor, filters: tuple, limit: int) -> int:
    """按 Session、Actor、SQL 过滤元组和整数上限清除已结束运行正文，返回行数，数据库异常向上传递。"""
    ids = session.scalars(select(Run.id).where(Run.shop_id == me.shop_id, Run.status.in_(TERMINAL),
        Run.purged.is_(False), *filters).order_by(Run.created_at).limit(limit)).all()
    if not ids:
        return 0
    result = session.execute(update(Run).where(Run.shop_id == me.shop_id, Run.id.in_(ids), *filters,
        Run.status.in_(TERMINAL), Run.purged.is_(False)).values(
            message="", answer="", sources=[], previous_intents=[], purged=True))
    audit(session, me, "harness.purge", "runs", {"count": result.rowcount})
    session.commit()
    return result.rowcount


@router.delete("/sessions/{session_id}")
def forget(session_id: str, session: Session = Depends(db), me: Actor = Depends(actor)) -> dict:
    """按会话标识字符串、Session 与 Actor 删除本人已结束会话正文，返回数量字典，运行中抛 409。"""
    filters = (Run.user_id == me.user_id, Run.session_id == session_id)
    if session.scalar(select(Run.id).where(Run.shop_id == me.shop_id, *filters,
                                            Run.status.not_in(TERMINAL)).limit(1)):
        raise HTTPException(409, "请先结束会话中仍在执行的运行")
    return {"count": purge(session, me, filters, 500)}


@router.post("/retention")
def retention(days: int = Query(30, ge=1, le=3650), session: Session = Depends(db),
              me: Actor = Depends(require())) -> dict:
    """按整数保留天数、Session 和管理员 Actor 批量清理本店过期记录，返回数量字典，越权抛 403。"""
    return {"count": purge(session, me, (Run.updated_at < now() - days * 86400000,), 500)}
