"""工具注册表与可信业务边界，读取真实的隔离库或显式配置的对端。"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from fastapi import HTTPException
from pydantic import Field, ValidationError
from sqlalchemy import select

from .core import Actor, SessionLocal, peer
from .harness_experts import Input, PRODUCT_PATTERN, find_experience
from .harness_catalog import find_product, match_reference
from .harness_providers import Call, intents
from .harness_learning import examples
from .harness_store import Reference, Run, UNSAFE, scrub

READ_ROLES = frozenset({"visitor", "service", "agent", "operator", "reviewer", "admin"})
IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]{1,100}")
NOTES = {
    "source_changed": "来源生效版本已变化", "safety_unavailable": "风控服务暂不可用",
    "ok": "已校验来源", "no_match": "没有符合条件的已审核资料", "unknown_tool": "工具未注册，请改用可用工具",
    "invalid_arguments": "参数不符合声明，请核对当前商品编码", "invalid_id": "缺失、重复或无效的调用标识，请换用唯一标识",
    "forbidden": "操作不符合当前身份或商品权限", "unavailable": "关联服务不可用", "timeout": "等待超过执行时限",
    "invalid_response": "返回结果未通过协议校验", "tool_error": "工具执行异常", "busy": "执行资源已满",
    "dependency": "需要先确认已审知识无匹配", "configuration": "模型连接配置不完整",
    "provider_rejected": "提供方拒绝本次请求", "provider_error": "决策请求异常", "unsafe": "安全策略已拦截",
    "quote": "仅登记报价请求，由咨询服务核价", "handoff": "已申请转人工处理",
    "cancelled": "执行已取消", "retry_limit": "超过可恢复重试次数", "token_limit": "令牌预算耗尽",
    "call_limit": "调用预算耗尽", "step_limit": "决策步数耗尽", "deadline": "总运行时间耗尽",
    "interrupted": "执行中断，可从已确认的观察恢复", "no_source": "缺少可核实的业务依据",
    "partial": "部分资料暂不可用", "completed": "已依据获准来源完成", "human": "已转人工核实",
}


class ProductArgs(Input):
    """工具仅接受当前商品编码，身份、检索文字和审批决定均不可由模型填写。"""

    product_id: str = Field(pattern=PRODUCT_PATTERN, description="与本次咨询完全相同的商品编码")


@dataclass(frozen=True)
class Observation:
    """单个工具产生的受控状态和已裁剪来源，关联标识由调度器绑定。"""

    code: str
    sources: tuple[dict, ...] = ()
    candidates: tuple[dict, ...] = ()

    @property
    def status(self) -> str:
        """无额外参数，返回与结果代码对应的状态字符串，无业务异常。"""
        if self.code in {"ok", "no_match", "quote", "handoff"}:
            return "ok"
        if self.code in {"timeout", "cancelled"}:
            return self.code
        return "denied" if self.code in {"forbidden", "unsafe"} else "error"


@dataclass(frozen=True)
class Context:
    """只读执行上下文，只包括已授权的商品、店铺身份和被裁剪的本轮输入。"""

    me: Actor
    product: str
    query: str
    config: dict
    labels: frozenset[str]
    run_id: str
    timeout: float


@dataclass(frozen=True)
class Tool:
    """集中声明执行器、权限、并行资格和依赖，自注册后通过相同参数模型执行。"""

    name: str
    description: str
    handler: Callable[[Context], Observation]
    parallel: bool = False
    dependency: str | None = None
    roles: frozenset[str] = READ_ROLES
    schema: type[Input] = ProductArgs

    def declaration(self) -> dict:
        """无额外参数，返回供模型使用的工具声明字典，模式不合法抛 PydanticUserError。"""
        return {"type": "function", "function": dict(name=self.name, description=self.description,
                                                      parameters=self.schema.model_json_schema())}


def parse(call: Call, ctx: Context) -> tuple[dict, Observation | None]:
    """校验 Call 与 Context 的模式、权限及归属，返回参数字典和可选拒绝观察，不传播格式异常。"""
    tool = REGISTRY.get(call.name) if isinstance(call.name, str) else None
    if not tool:
        return {}, Observation("unknown_tool")
    try:
        value = call.arguments
        if isinstance(value, str):
            if len(value) > 4096:
                raise ValueError
            value = json.loads(value, object_pairs_hook=unique_fields)
        data = tool.schema.model_validate(value).model_dump()
    except (ValidationError, TypeError, ValueError, RecursionError):
        return {}, Observation("invalid_arguments")
    if ctx.me.role not in tool.roles or data["product_id"] != ctx.product:
        return {}, Observation("forbidden")
    if tool.name == "request_quote" and "quote" not in ctx.labels:
        return {}, Observation("forbidden")
    return data, None


def unique_fields(pairs: list[tuple]) -> dict:
    """将 JSON 键值对列表转为字典，重名字段抛 ValueError，避免不同解析器得出不同商品。"""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def sources_result(items: list[dict]) -> Observation:
    """将来源字典列表转换为成功或零命中的 Observation，无业务异常。"""
    return Observation("ok" if items else "no_match", tuple(items))


def checked_peer(ctx: Context, media: bool) -> Observation:
    """按 Context 和布尔媒体标志查询对端并审核归属，返回 Observation，远端故障由调用层转换。"""
    response = peer("atlas-assets" if media else "atlas-conversations", ctx.me, "GET",
                    "/api/search" if media else "/api/knowledge/search",
                    params={"q": ctx.query, "product_id": ctx.product, "limit": 10}, timeout=ctx.timeout)
    if response.status_code in {401, 403}:
        return Observation("forbidden")
    if response.status_code != 200:
        return Observation("unavailable")
    items = response.json()["items"]
    if not isinstance(items, list) or len(items) > 10:
        return Observation("invalid_response")
    result = []
    for source in items:
        if (source.get("shop_id", ctx.me.shop_id) != ctx.me.shop_id or source["product_id"] != ctx.product
                or source.get("status", "approved") not in {"approved", "published"}):
            return Observation("forbidden")
        identifier, text = source["id"], source["text"]
        version = source.get("version", 1 if media else None)
        if (not IDENTIFIER.fullmatch(identifier) or type(version) is not int or version < 1 or
                not isinstance(text, str) or not text.strip() or len(text) > 2000):
            return Observation("invalid_response")
        cleaned = scrub(text)
        if UNSAFE.search(cleaned) or "〔已隐去〕" in cleaned:
            return Observation("unsafe")
        kind = source["kind"] if media else "knowledge"
        entry = dict(id=identifier, text=cleaned, product_id=ctx.product, kind=kind, version=version)
        if media:
            if kind not in {"text", "image", "video"}:
                return Observation("invalid_response")
            if kind == "text" or kind not in ctx.labels:
                continue
            score = source["score"]
            if type(score) not in (int, float) or not math.isfinite(score) or not -1 <= score <= 1:
                return Observation("invalid_response")
            if score < {"image": 0.40, "video": 0.42}[kind]:
                continue
            if sum(item["kind"] == kind for item in result) >= (1 if kind == "video" else 3):
                continue
            # 媒体地址只接受资源本身的同源路由，不能让外部资料指定任意代理目标。
            url = source["url"]
            seconds = r"[0-9]{1,9}(?:\.[0-9]{1,6})?"
            if not re.fullmatch(r"/api/media/" + re.escape(identifier) + rf"(?:#t={seconds}(?:,{seconds})?)?", url):
                return Observation("invalid_response")
            anchor = url[len("/api/media/" + identifier):]
            if anchor:
                times = [float(value) for value in anchor[3:].split(",")]
                if kind != "video" or (len(times) == 2 and times[0] >= times[1]):
                    return Observation("invalid_response")
                entry["start_seconds"] = times[0]
            elif kind == "video":
                start = source.get("start_sec", 0)
                if type(start) not in (int, float) or not 0 <= start <= 999999999:
                    return Observation("invalid_response")
                entry["start_seconds"] = start
                if start:
                    anchor = "#t=" + f"{start:.6f}".rstrip("0").rstrip(".")
            entry["url"] = f"/api/runs/{ctx.run_id}/media/{identifier}" + anchor
        result.append(entry)
    return sources_result(result[:4 if media else 1])


def lookup(ctx: Context, media: bool) -> Observation:
    """依据 Context 与布尔媒体标志选择唯一数据源，返回 Observation，数据库失败抛 SQLAlchemyError。"""
    if ctx.config["assets" if media else "knowledge"] == "peer":
        return checked_peer(ctx, media)
    kinds = ctx.labels & {"image", "video"} if media else {"knowledge"}
    with SessionLocal() as session:
        product = find_product(session, ctx.me.shop_id, ctx.product)
        if not product or not product.enabled:
            return Observation("no_match")
        if media:
            refs = session.scalars(select(Reference).where(
                Reference.shop_id == ctx.me.shop_id, Reference.product_id == ctx.product,
                Reference.kind.in_(kinds), Reference.approved.is_(True),
            ).order_by(Reference.key).limit(10))
        else:
            match = match_reference(session, ctx.me.shop_id, ctx.product, ctx.query)
            refs = [match] if match else []
        result = []
        for ref in refs:
            if UNSAFE.search(ref.text) or "〔已隐去〕" in scrub(ref.text):
                return Observation("unsafe")
            entry = dict(id=ref.id, text=ref.text, product_id=ref.product_id, kind=ref.kind, version=ref.version)
            if ref.kind == "video" and ref.start_seconds is not None:
                entry["start_seconds"] = ref.start_seconds
            result.append(entry)
    return sources_result(result)


def knowledge(ctx: Context) -> Observation:
    """接收 Context 查询已审知识，返回 Observation，底层异常由执行边界裁剪。"""
    return lookup(ctx, False)


def assets(ctx: Context) -> Observation:
    """接收 Context 查询授权素材索引，返回 Observation，底层异常由执行边界裁剪。"""
    return lookup(ctx, True)


def experience(ctx: Context) -> Observation:
    """接收 Context 查询已生效专家处置建议，返回 Observation，数据库失败抛 SQLAlchemyError。"""
    with SessionLocal() as session:
        if ctx.config["provider"] != "offline":
            cases = tuple(examples(session, ctx.me.shop_id, ctx.product, ctx.query))
            return Observation("ok" if cases else "no_match", candidates=cases)
        return sources_result(find_experience(session, ctx.me.shop_id, ctx.product, ctx.query))


def quote(ctx: Context) -> Observation:
    """以 Context 生成待核价引用，返回无金额 Observation，无业务异常。"""
    return Observation("quote", (dict(id=ctx.run_id, text="需由当前店铺的定价服务核实", kind="quote",
                                      product_id=ctx.product, version=1),))


def handoff(ctx: Context) -> Observation:
    """以 Context 生成待转接意图，返回 Observation，无异常，实际工单由终态事务唯一写入。"""
    return Observation("handoff")


REGISTRY = {tool.name: tool for tool in (
    Tool("search_knowledge", "查询商品已审核的说明、指南及适用规则", knowledge, True),
    Tool("search_assets", "查询商品已审核的图片、讲解视频及时间锚点", assets, True),
    Tool("search_experience", "仅在知识无匹配后查找专家转接建议", experience, dependency="search_knowledge"),
    Tool("request_quote", "仅当用户询价时申请报价卡，金额由定价服务处理", quote),
    Tool("handoff", "请求人工核实无法解答的问题，调用后本轮结束", handoff),
)}


def invoke(tool: Tool, ctx: Context) -> Observation:
    """调用已验证的 Tool 与 Context，返回统一 Observation，隔离第三方和实现异常，不外泄异常原文。"""
    try:
        result = tool.handler(ctx)
        if not isinstance(result, Observation) or result.code not in NOTES:
            return Observation("invalid_response")
        return result
    except (httpx.TimeoutException, TimeoutError):
        return Observation("timeout")
    except (HTTPException, httpx.HTTPError):
        return Observation("unavailable")
    except (KeyError, TypeError, ValueError, AttributeError):
        return Observation("invalid_response")
    except Exception:
        return Observation("tool_error")


def safety(run: Run, me: Actor, stage: str, text: str, timeout: float) -> Observation:
    """按 Run、Actor、阶段与文本字符串、秒数浮点上限做风控，返回 Observation，网络异常保守拒绝。"""
    if UNSAFE.search(text):
        return Observation("unsafe")
    if run.config["safety"] == "local":
        return Observation("ok")
    try:
        response = peer("atlas-agentsafety", me, "POST", "/api/check", timeout=timeout,
                        json={"text": text, "stage": stage, "trace_id": run.trace_id, "session_id": run.session_id})
        if response.status_code != 200:
            return Observation("unavailable")
        allowed = response.json()["allowed"]
        if type(allowed) is not bool:
            return Observation("invalid_response")
        return Observation("ok" if allowed else "unsafe")
    except (HTTPException, httpx.HTTPError, KeyError, ValueError, TypeError):
        return Observation("unavailable")
