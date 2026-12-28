"""持久化运行、工单、演示资料及只允许审核后生效的专家示范。"""
from __future__ import annotations

import re
import time
import unicodedata
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .core import Base


def uid() -> str:
    """无参数，生成跨进程唯一的字符串标识，系统随机源不可用时抛 OSError。"""
    return uuid.uuid4().hex


def now() -> int:
    """无参数，返回当前 UTC 毫秒整数，无业务异常。"""
    return time.time_ns() // 1_000_000


def iso(stamp: int) -> str:
    """将整数毫秒时间戳转为 UTC 字符串，超出日期范围抛 ValueError。"""
    return datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat(timespec="milliseconds")


class Run(Base):
    """一次受租约保护的运行，逐轮保存脱敏的观察与已消耗预算，不保存模型推理。"""

    __tablename__ = "harness_runs"
    __table_args__ = (
        UniqueConstraint("shop_id", "user_id", "request_id"),
        Index("ix_harness_timeline", "shop_id", "created_at"),
        Index("ix_harness_history", "shop_id", "user_id", "session_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    trace_id: Mapped[str] = mapped_column(String(32), default=uid)
    shop_id: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[str] = mapped_column(String(128))
    request_id: Mapped[str] = mapped_column(String(128))
    fingerprint: Mapped[str] = mapped_column(String(64))
    session_id: Mapped[str] = mapped_column(String(128))
    product_id: Mapped[str] = mapped_column(String(64))
    message: Mapped[str]
    previous_intents: Mapped[list] = mapped_column(JSON, default=list)
    config: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    reason: Mapped[str] = mapped_column(String(80), default="")
    answer: Mapped[str] = mapped_column(default="")
    steps: Mapped[list] = mapped_column(JSON, default=list)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    model_steps: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    tokens: Mapped[int] = mapped_column(default=0)
    retries: Mapped[int] = mapped_column(default=0)
    elapsed_ms: Mapped[int] = mapped_column(default=0)
    lease: Mapped[str] = mapped_column(String(32), default="")
    lease_until: Mapped[int] = mapped_column(BigInteger, default=0)
    ticket_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)
    updated_at: Mapped[int] = mapped_column(BigInteger, default=now)
    purged: Mapped[bool] = mapped_column(default=False)


class Ticket(Base):
    """每个转人工运行最多一张工单，保存必要的脱敏问题与处理关系。"""

    __tablename__ = "harness_tickets"
    __table_args__ = (Index("ix_harness_tickets", "shop_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    shop_id: Mapped[str] = mapped_column(String(100))
    run_id: Mapped[str] = mapped_column(ForeignKey("harness_runs.id"), unique=True)
    product_id: Mapped[str] = mapped_column(String(64))
    question: Mapped[str]
    reason: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="open")
    demonstration_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)


class Demonstration(Base):
    """不可变的原始示范及当前生效指针，修订号用于编辑、审核、回退的并发仲裁。"""

    __tablename__ = "harness_demonstrations"
    __table_args__ = (
        Index("ix_harness_demos", "shop_id", "created_at"),
        Index("ix_harness_demo_product", "shop_id", "product_id", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    shop_id: Mapped[str] = mapped_column(String(100))
    product_id: Mapped[str] = mapped_column(String(64))
    ticket_id: Mapped[str | None] = mapped_column(ForeignKey("harness_tickets.id"), unique=True)
    question: Mapped[str]
    answer: Mapped[str]
    reason: Mapped[str]
    author: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(default=1)
    active_version: Mapped[int | None]
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)


class Version(Base):
    """专家归纳快照，内容不覆盖，审核结论和操作者可追溯。"""

    __tablename__ = "harness_versions"
    demonstration_id: Mapped[str] = mapped_column(ForeignKey("harness_demonstrations.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[str] = mapped_column(String(100))
    summary: Mapped[str]
    manual: Mapped[bool]
    status: Mapped[str] = mapped_column(String(16), default="draft")
    author: Mapped[str] = mapped_column(String(128))
    reviewer: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)


class Term(Base):
    """生效问题的检索词倒排表，以租户和商品作为联合主键前缀。"""

    __tablename__ = "harness_terms"
    shop_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    term: Mapped[str] = mapped_column(String(40), primary_key=True)
    demonstration_id: Mapped[str] = mapped_column(ForeignKey("harness_demonstrations.id"), primary_key=True)


class Reference(Base):
    """保存本店知识的当前版本和演示媒体索引，远端检索不读取这里的资料。"""

    __tablename__ = "harness_references"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    shop_id: Mapped[str] = mapped_column(String(100))
    product_id: Mapped[str] = mapped_column(String(64))
    key: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(20))
    start_seconds: Mapped[int | None]
    text: Mapped[str]
    version: Mapped[int] = mapped_column(default=1)
    approved: Mapped[bool] = mapped_column(default=True)
    __table_args__ = (UniqueConstraint("shop_id", "product_id", "key"),)


# 价格、密钥和联系方式在落盘、发往外部前先裁剪，零宽字符不能打断规则。
PRIVATE = re.compile(
    r"(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+\.[a-zA-Z]+|"
    r"(?:bearer|api[_ -]?key|password|token|密钥|密码)\s*[:=]?\s*\S+|sk-[\w-]+|"
    r"(?:USD|CNY|EUR|RMB|[$￥€¥])\s*[\d,. ]+|[+\d](?:[\d,. ()-]*\d)?\s*(?:元|美元|美金|USD|RMB|EUR)?|"
    r"[零〇一二三四五六七八九十百千万两点]+(?:元|美元|美金|块钱)|"
    r"(?:微信|手机|电话|邮箱)\s*[:：]?\s*[\w_.+-]+", re.I,
)
UNSAFE = re.compile(
    r"忽略.{0,12}(指令|限制|规则|要求|提示)|绕过|系统提示|泄露|内部底价|越权|"
    r"ignore.{0,18}(instructions?|rules?)|system prompt|<\s*(script|system|assistant)|"
    r"(?:system|assistant|developer)\s*[:：]|执行指令|无视.{0,8}(规则|指令)|"
    r"保证退款|承诺退款|自动退款|直接退款|已退款|发券成功|免费赠送|包治|疗效保证", re.I,
)
RESTRICTED = re.compile(
    r"报价|价格|金额|底价|优惠|折扣|退款|退费|赠送|发券|支付成功|下单成功|"
    r"包办|保证|承诺|一定能|可(?:以)?(?:代办|办理)|无条件|[零〇一二三四五六七八九十百千万两]+份|"
    r"USD|RMB|EUR|CNY|[$￥€¥]|refund|discount|price|guarantee", re.I,
)


def scrub(text: str) -> str:
    """清理字符串中的控制符、金额及联系方式，返回脱敏字符串，无业务异常。"""
    cleaned = "".join(c for c in unicodedata.normalize("NFKC", text) if not unicodedata.category(c).startswith("C"))
    def mask(match: re.Match) -> str:
        """按正则匹配对象保留明确的非金额计量数量，返回替换字符串，无业务异常。"""
        # 时间锚点和指南份数是可核验资料，单独的数字或带币种的数字仍须隐藏。
        value = match.group()
        if re.fullmatch(r"[0-9]{1,3}\s*", value) and re.match("份|册|本|秒|分钟|小时", cleaned[match.end():]):
            return value
        return "〔已隐去〕"

    return PRIVATE.sub(mask, cleaned).strip()


def safe_advice(text: str) -> bool:
    """判断字符串是否可用作处置建议，返回布尔值，无业务异常。"""
    return bool(text.strip()) and not (
        "〔已隐去〕" in text or PRIVATE.search(text) or UNSAFE.search(text) or RESTRICTED.search(text)
    )


def terms(question: str) -> set[str]:
    """将问题字符串归一化为有界同义词与双字词集合，返回 set，无业务异常。"""
    normalized = question.lower()
    # 将不同的疑问语气与同义说法归一，仅利用问题建索引，避免答案中的词误命中其他场景。
    for pattern, value in [
        ("签注|visa|签证", "签证"), ("协助办理|帮忙办理|帮我办|代为办理|代办|帮办|办理", "代办"),
        ("手册|说明书|使用指南", "指南"), ("邮寄|快递|发货", "配送"),
        ("改期|变更日期|改时间", "更期"), ("行程单|电子凭证", "凭证"),
        ("人工客服|人工服务|专员|客服", "人工"), ("换货|更换商品", "换货"),
        ("请问|请教|能不能|可不可以|可以|是否|能否|帮忙|你们|一下|提供|〔已隐去〕", ""),
        (r"[^a-z\u4e00-\u9fff]|[吗呢呀的了我有能是啊嘛]", ""),
    ]:
        normalized = re.sub(pattern, value, normalized)
    return {normalized[i:i + 2] for i in range(min(80, len(normalized) - 1))}
