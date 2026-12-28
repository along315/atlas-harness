"""按店铺维护独立商品、审核知识和本地问题索引，远端检索不访问此目录。"""
from __future__ import annotations

import hashlib
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import BigInteger, ForeignKey, String, and_, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .core import Actor, Base, audit, db, require
from .harness_experts import Input, PRODUCT_PATTERN
from .harness_providers import config
from .harness_store import Reference, UNSAFE, iso, now, scrub, terms, uid

router = APIRouter(prefix="/local/products")
Store = Annotated[Session, Depends(db)]


class LocalProduct(Base):
    """店铺与商品编码共同标识本地目录项，版本控制改名、停用和重新启用的竞争。"""

    __tablename__ = "harness_local_products"
    shop_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(default=True)
    revision: Mapped[int] = mapped_column(default=1)


class ReferenceEdition(Base):
    """逐版保存人工问题、答复与发布决定，作为来源回放和管理审核的依据。"""

    __tablename__ = "harness_reference_editions"
    reference_id: Mapped[str] = mapped_column(ForeignKey("harness_references.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[str] = mapped_column(String(100))
    question: Mapped[str]
    text: Mapped[str]
    approved: Mapped[bool]
    author: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)


class ReferenceTerm(Base):
    """只为在用的已审核问题建立按店和商品隔离的倒排索引，避免按录入顺序截取答案。"""

    __tablename__ = "harness_reference_terms"
    shop_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    term: Mapped[str] = mapped_column(String(40), primary_key=True)
    reference_id: Mapped[str] = mapped_column(ForeignKey("harness_references.id"), primary_key=True)


class ProductInput(Input):
    """管理员登记本店商品，编码之后不可修改，店铺来自会话。"""

    product_id: str = Field(pattern=PRODUCT_PATTERN)
    title: str = Field(min_length=2, max_length=120)


class ProductChange(Input):
    """以客户端最近读取的修订号更新标题和可用状态。"""

    revision: int = Field(ge=1)
    title: str = Field(min_length=2, max_length=120)
    enabled: bool


class KnowledgeInput(Input):
    """保存管理员维护的问题和正文，未明确批准时作为草稿保存。"""

    question: str = Field(min_length=2, max_length=400)
    text: str = Field(min_length=2, max_length=1200)
    approved: bool = False


class KnowledgeChange(KnowledgeInput):
    """修订或下架必须携带上一版编号，避免覆盖另一位管理员的审核决定。"""

    version: int = Field(ge=1)


def local_admin(me: Actor = Depends(require("admin"))) -> Actor:
    """校验 me（已认证 Actor）及知识来源，返回本店管理员，缺权或对端管理模式抛 HTTPException。"""
    if config(me)["knowledge"] != "local":
        raise HTTPException(409, "本店知识由对端管理，请在知识服务中维护")
    return me


Admin = Annotated[Actor, Depends(local_admin)]


def validate_copy(*values: str) -> None:
    """逐项校验 values（待发布字符串），无返回，含敏感内容、控制指令或交易承诺时抛 HTTPException。"""
    for value in values:
        clean = scrub(value)
        if len(clean) < 2:
            raise HTTPException(422, "请填写至少两个有效字符")
        if ("〔已隐去〕" in clean or UNSAFE.search(clean)
                or re.search(r"报价|价格|金额|底价|优惠|退款|退费|折扣|付款成功|支付成功|下单成功|赠送|发券|保证|承诺|"
                             r"refund|discount|price|guarantee|[<>]|(?:^|\s)//", clean, re.I)):
            raise HTTPException(422, "请移除联系方式、金额、交易承诺和可疑指令")


def product_view(row: LocalProduct) -> dict:
    """将 row（LocalProduct）投影为不包含租户标识的 dict，无预期异常。"""
    return dict(product_id=row.product_id, title=row.title, enabled=row.enabled, revision=row.revision)


def edition_view(row: ReferenceEdition) -> dict:
    """将 row（ReferenceEdition）投影为管理界面的 dict，时间值越界时抛 ValueError。"""
    return dict(id=row.reference_id, version=row.version, question=row.question, text=row.text,
                approved=row.approved, author=row.author, created_at=iso(row.created_at))


def find_product(session: Session, shop: str, product: str, lock: bool = False) -> LocalProduct | None:
    """按 session（Session）、shop 和 product（店铺与商品字符串）查询，lock（bool）控制行锁，返回 LocalProduct 或 None，数据库错误向上传递。"""
    query = select(LocalProduct).where(LocalProduct.shop_id == shop, LocalProduct.product_id == product)
    return session.scalar(query.with_for_update() if lock else query)


def require_product(session: Session, me: Actor, product_id: str) -> LocalProduct:
    """按 session（Session）、me（Actor）与 product_id（str）读取本店商品，返回 LocalProduct，无法访问时抛 404。"""
    item = find_product(session, me.shop_id, product_id)
    if not item:
        raise HTTPException(404, "本店未登记此商品")
    return item


def commit(session: Session) -> None:
    """提交 session（Session）中的资料与审计，无返回，唯一键竞争回滚后抛 409，其他数据库错误向上传递。"""
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "商品编码或问题已存在，请刷新后核对") from None


@router.get("")
def products(session: Store, me: Admin, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)) -> dict:
    """用 session（Session）分页返回 me（Actor）本店商品 dict，offset 和 limit 为整数偏移及页长，数据库异常向上传递。"""
    rows = session.scalars(select(LocalProduct).where(LocalProduct.shop_id == me.shop_id)
                           .order_by(LocalProduct.product_id).offset(offset).limit(limit + 1)).all()
    return {"items": [product_view(row) for row in rows[:limit]], "more": len(rows) > limit}


@router.post("")
def register(data: ProductInput, session: Store, me: Admin) -> dict:
    """将 data（ProductInput）登记到 me（Actor）的店铺，session 为 Session，返回商品 dict，危险内容或重复编号抛 422、409。"""
    validate_copy(data.title)
    row = LocalProduct(shop_id=me.shop_id, product_id=data.product_id, title=scrub(data.title))
    session.add(row)
    audit(session, me, "harness.product.create", data.product_id, {"revision": 1})
    commit(session)
    return product_view(row)


@router.put("/{product_id}")
def change_product(product_id: str, data: ProductChange, session: Store, me: Admin) -> dict:
    """以 product_id（str）和 data（ProductChange）更新 me（Actor）本店商品，session 为 Session，返回 dict，越权、冲突或内容错误抛 404、409、422。"""
    validate_copy(data.title)
    require_product(session, me, product_id)
    row = session.scalar(update(LocalProduct).where(
        LocalProduct.shop_id == me.shop_id, LocalProduct.product_id == product_id,
        LocalProduct.revision == data.revision,
    ).values(title=scrub(data.title), enabled=data.enabled, revision=LocalProduct.revision + 1)
        .returning(LocalProduct).execution_options(populate_existing=True))
    if not row:
        raise HTTPException(409, "商品已更新，请刷新后重试")
    audit(session, me, "harness.product.change", product_id, {"revision": row.revision, "enabled": row.enabled})
    commit(session)
    return product_view(row)


def append_edition(session: Session, row: Reference, question: str, author: str) -> ReferenceEdition:
    """为 session（Session）中的 row（Reference）写入 question 和 author（问题与操作者字符串），返回 ReferenceEdition，数据库异常向上传递。"""
    edition = ReferenceEdition(shop_id=row.shop_id, reference_id=row.id, version=row.version,
                               question=question, text=row.text, approved=row.approved, author=author)
    session.add(edition)
    # 只有当前批准版本参与召回。旧词与新词在同一写事务内替换，防止修订后的旧问题继续命中。
    session.execute(delete(ReferenceTerm).where(
        ReferenceTerm.shop_id == row.shop_id, ReferenceTerm.product_id == row.product_id,
        ReferenceTerm.reference_id == row.id))
    if row.approved:
        session.add_all(ReferenceTerm(shop_id=row.shop_id, product_id=row.product_id, term=word, reference_id=row.id)
                        for word in terms(question))
    return edition


def question_key(question: str) -> str:
    """把 question（已清理的问题字符串）转换成唯一约束和精确查找使用的字符串键，无预期异常。"""
    return hashlib.sha256(question.casefold().encode()).hexdigest()[:40]


def save_reference(session: Session, me: Actor, product_id: str, data: KnowledgeInput,
                   reference_id: str | None = None) -> dict:
    """用 session（Session）为 me（Actor）写入 product_id（str）下的 data（KnowledgeInput），reference_id（可选 str）指定修订，返回版本 dict，异常抛 404、409 或 422。"""
    require_product(session, me, product_id)
    validate_copy(data.question, data.text)
    question, text = scrub(data.question), scrub(data.text)
    if not terms(question):
        raise HTTPException(422, "请填写至少含两个有效检索字符的问题")
    # 用规范化问题生成稳定业务键，店铺与商品唯一约束在并发提交时拒绝重复问题。
    key = question_key(question)
    values = dict(key=key, text=text, approved=data.approved)
    try:
        if reference_id is None:
            row = Reference(id=uid(), shop_id=me.shop_id, product_id=product_id, kind="knowledge", version=1, **values)
            session.add(row)
            session.flush()
        else:
            scope = (Reference.shop_id == me.shop_id, Reference.product_id == product_id,
                     Reference.id == reference_id, Reference.kind == "knowledge")
            if not session.scalar(select(Reference.id).where(*scope)):
                raise HTTPException(404, "未找到本商品的知识")
            if not isinstance(data, KnowledgeChange):
                raise HTTPException(422, "修订时请提供当前版本")
            row = session.scalar(update(Reference).where(*scope, Reference.version == data.version)
                                 .values(**values, version=Reference.version + 1).returning(Reference))
            if not row:
                raise HTTPException(409, "知识已更新，请刷新后重试")
        edition = append_edition(session, row, question, me.user_id)
        audit(session, me, "harness.reference.change", row.id, {
            "product_id": product_id, "version": row.version, "approved": row.approved})
        commit(session)
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "本商品已存在同一问题，请修订原记录") from None
    return edition_view(edition)


@router.get("/{product_id}/references")
def references(product_id: str, session: Store, me: Admin, offset: int = Query(0, ge=0),
               limit: int = Query(30, ge=1, le=100)) -> dict:
    """以 product_id（str）、session（Session）和 me（Actor）分页查询当前版本，offset、limit 为整数，返回 dict，商品不可见抛 404。"""
    product = require_product(session, me, product_id)
    query = select(ReferenceEdition).join(Reference, and_(
        Reference.id == ReferenceEdition.reference_id, Reference.shop_id == ReferenceEdition.shop_id,
        Reference.version == ReferenceEdition.version,
    )).where(Reference.shop_id == me.shop_id, Reference.product_id == product_id, Reference.kind == "knowledge")
    rows = session.scalars(query.order_by(ReferenceEdition.created_at.desc(), Reference.id)
                           .offset(offset).limit(limit + 1)).all()
    return {"product": product_view(product), "items": [edition_view(row) for row in rows[:limit]], "more": len(rows) > limit}


@router.post("/{product_id}/references")
def create_reference(product_id: str, data: KnowledgeInput, session: Store, me: Admin) -> dict:
    """使用 product_id（str）、data（KnowledgeInput）、session（Session）及 me（Actor）新增问题，返回 dict，错误抛 404、409 或 422。"""
    return save_reference(session, me, product_id, data)


@router.put("/{product_id}/references/{reference_id}")
def change_reference(product_id: str, reference_id: str, data: KnowledgeChange, session: Store, me: Admin) -> dict:
    """按 product_id 及 reference_id（字符串）修订知识，data 为 KnowledgeChange，session 为 Session，me 为 Actor，返回 dict，错误抛 404、409 或 422。"""
    return save_reference(session, me, product_id, data, reference_id)


@router.get("/{product_id}/references/{reference_id}/history")
def history(product_id: str, reference_id: str, session: Store, me: Admin, offset: int = Query(0, ge=0),
            limit: int = Query(30, ge=1, le=100)) -> dict:
    """按商品与知识字符串、Session 及 Actor 查本店历史，offset 与 limit 为整数，返回版本列表 dict，不可见抛 404。"""
    row = session.scalar(select(Reference).where(Reference.shop_id == me.shop_id, Reference.product_id == product_id,
                                                Reference.id == reference_id, Reference.kind == "knowledge"))
    if not row:
        raise HTTPException(404, "未找到本商品的知识")
    rows = session.scalars(select(ReferenceEdition).where(
        ReferenceEdition.shop_id == me.shop_id, ReferenceEdition.reference_id == row.id,
    ).order_by(ReferenceEdition.version.desc()).offset(offset).limit(limit + 1)).all()
    return {"items": [edition_view(item) for item in rows[:limit]], "more": len(rows) > limit}


def topic(text: str, title: str = "") -> set[str]:
    """从 text（问句字符串）去除当前商品名 title（字符串）、请求语及数量结构，返回双字主题集合，无业务异常。"""
    # 商品由已鉴权的目录确定。只去掉本商品全称，保留其他商品实体，避免把串品问题归入当前问答。
    if title:
        text = text.replace(title, "")
    text = re.sub(r"^(?:请|麻烦|能否|想|帮忙)*(?:告诉我|问一下|介绍一下|咨询一下|了解一下|请问|问问)", "", text.strip())
    cleaned = re.sub(r"(?:里面|其中)?(?:附带|附送|包含|包括|有|附)?(?:多少|几|[一二两三四五六七八九十]+)(?:份|册|本|件|个)", "", text)
    return terms(cleaned)


def match_reference(session: Session, shop: str, product: str, query: str) -> Reference | None:
    """在 session（Session）中用 shop、product、query（三个字符串）匹配已审问题，返回 Reference 或 None，查询错误向上传递。"""
    # 同店同商品先精确匹配，避免长问题共用前八十个词时被候选截断或选中别的回答。
    exact = session.scalar(select(Reference).where(
        Reference.shop_id == shop, Reference.product_id == product, Reference.kind == "knowledge",
        Reference.key == question_key(scrub(query))))
    if exact:
        return exact if exact.approved else None
    words = terms(query)
    if words:
        candidates = session.scalars(select(ReferenceTerm.reference_id).where(
            ReferenceTerm.shop_id == shop, ReferenceTerm.product_id == product, ReferenceTerm.term.in_(words),
        ).group_by(ReferenceTerm.reference_id).order_by(func.count().desc(), ReferenceTerm.reference_id).limit(30)).all()
        if candidates:
            rows = session.execute(select(Reference, ReferenceEdition.question).outerjoin(ReferenceEdition, and_(
                ReferenceEdition.reference_id == Reference.id, ReferenceEdition.version == Reference.version,
                ReferenceEdition.shop_id == Reference.shop_id,
            )).where(Reference.shop_id == shop, Reference.product_id == product, Reference.approved.is_(True),
                     Reference.kind == "knowledge", Reference.id.in_(candidates)).order_by(Reference.id))
            selected = find_product(session, shop, product)
            title = selected.title if selected else ""
            parts = [topic(part, title) for part in re.split(r"[？?，,。！!；;]", query)]
            best, match = 0.0, None
            for row, question in rows:
                # 历史系统可能只更新了正文版本。此时必须由倒排命中且正文含主题，不能靠业务键猜测。
                indexed = terms(question or row.text)
                score = 2 * len(indexed & words) / max(1, len(indexed) + len(words))
                # 多意图问题按分句比对实体，数量问法和语序变化不能让“包含”等泛词直接命中任意商品。
                subject = topic(question or row.text, title)
                if subject and subject in parts:
                    score = max(score, 0.95)
                if score >= 0.56 and score > best:
                    best, match = score, row
            if match:
                return match
    return None
