"""隔离模型和工具故障，按租约提交每轮观察，终态和工单原子落库。"""
from __future__ import annotations

import json
import logging
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import BoundedSemaphore
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from .core import Actor, SessionLocal, audit
from .harness_catalog import find_product
from .harness_learning import arbitrate, semantic_messages
from .harness_playbooks import active_policy
from .harness_providers import Call, Decision, ProviderFailure, intents, provider_for, transcript
from .harness_store import Demonstration, Reference, Run, Ticket, now, uid
from .harness_tools import Context, IDENTIFIER, NOTES, Observation, REGISTRY, invoke, parse, safety

LOG = logging.getLogger(__name__)
# 并发上限跨请求共享。线程不能强杀，迟到的只读请求直到实际结束才归还配额。
POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="harness-read")
SLOTS = BoundedSemaphore(16)
QUEUE_TTL_MS = 30_000


class Stopped(Exception):
    """当前执行者已无领取权，后续结果只能丢弃。"""


class Limit(Exception):
    """预算或安全门禁终止本次运行，异常仅携带内部状态码。"""


def release_slot(_: Future) -> None:
    """Future 真实完成后归还一个执行位，无返回；计数不匹配抛 ValueError。"""
    SLOTS.release()


def submit(callback, *args) -> Future:
    """按可调用对象及其参数元组尝试提交，返回 Future，执行池关闭抛 RuntimeError。"""
    if not SLOTS.acquire(blocking=False):
        busy = Future()
        busy.set_result(Observation("busy"))
        return busy
    try:
        task = POOL.submit(callback, *args)
    except RuntimeError:
        SLOTS.release()
        raise
    task.add_done_callback(release_slot)
    return task


def claim(run_id: str, me: Actor, resume: bool) -> Run:
    """按运行标识字符串、Actor 和布尔恢复标志领取任务，返回脱离会话的 Run，状态不符抛 409。"""
    timestamp, lease = now(), uid()
    if resume:
        eligible = or_(Run.status == "interrupted",
                       and_(Run.status == "running", Run.lease_until <= timestamp),
                       and_(Run.status == "queued", Run.created_at <= timestamp - QUEUE_TTL_MS))
    else:
        eligible = Run.status == "queued"
    with SessionLocal.begin() as session:
        # 初次领取和过期接管均由数据库做最终判定，进程间没有共享锁假设。
        conditions = [Run.shop_id == me.shop_id, Run.id == run_id, eligible, Run.purged.is_(False)]
        if me.role != "admin":
            conditions.append(Run.user_id == me.user_id)
        row = session.scalar(update(Run).where(*conditions).values(
            lease=lease, lease_until=timestamp + 35_000, status="running", reason="", updated_at=timestamp,
        ).returning(Run))
        if not row:
            raise HTTPException(409, "运行已结束、仍有人处理或尚不可恢复")
        audit(session, me, "harness.resume" if resume else "harness.claim", run_id, {"trace_id": row.trace_id})
        session.expunge(row)
        return row


def current_sources(session: Session, run: Run) -> bool:
    """按 Session 和 Run 复核本地来源生效版本，返回布尔值，数据库错误向上传递。"""
    local, advice = {}, {}
    for source in run.sources:
        kind = source["kind"]
        if kind == "experience":
            advice[source["id"]] = source["version"]
        elif ((kind == "knowledge" and run.config["knowledge"] == "local") or
              (kind in {"image", "video"} and run.config["assets"] == "local")):
            local[source["id"]] = source["version"]
    # 目录下架、重新启用或改名都会改变修订号。在终态事务内锁定商品，防止在途模型引用旧上下文。
    if local or (run.config["knowledge"] == run.config["assets"] == "local" and "local_revision" in run.config):
        product = find_product(session, run.shop_id, run.product_id, lock=True)
        if not product or not product.enabled or product.revision != run.config.get("local_revision", product.revision):
            return False
    if local:
        refs = session.execute(select(Reference.id, Reference.version).where(
            Reference.shop_id == run.shop_id, Reference.product_id == run.product_id,
            Reference.id.in_(local), Reference.approved.is_(True)).with_for_update()).all()
        if dict(refs) != local:
            return False
    # 与审批保持商品、总纲、示范的一致加锁顺序。已撤回的处置原则也不能影响在途答复。
    if run.config.get("playbook_version"):
        version, _ = active_policy(session, run.shop_id, run.product_id, lock=True)
        if version != run.config["playbook_version"]:
            return False
    if advice:
        demos = session.execute(select(Demonstration.id, Demonstration.active_version).where(
            Demonstration.shop_id == run.shop_id, Demonstration.product_id == run.product_id,
            Demonstration.id.in_(advice)).with_for_update()).all()
        if dict(demos) != advice:
            return False
    return True


def render(run: Run, cause: str) -> tuple[str, str, str]:
    """将 Run 可信来源和结束码字符串转换为状态、原因及文字字符串三元组，无业务异常。"""
    if cause in {"forbidden", "unsafe", "safety_unavailable"}:
        run.sources = []
        return "handoff", cause, "本次请求需要人工核实。"
    kinds = {source["kind"]: source for source in run.sources}
    parts = []
    if "knowledge" in kinds:
        parts.append(kinds["knowledge"]["text"])
    if "image" in kinds or "video" in kinds:
        labels = "和".join(value for key, value in (("image", "图片"), ("video", "讲解视频")) if key in kinds)
        parts.append("已找到" + labels + ("索引。" if run.config["assets"] == "local" else "。"))
    if "quote" in kinds:
        parts.append("当前报价请以定价服务核实后的卡片为准。")
    wanted = intents(run.message, run.previous_intents)
    partial = False
    for category, description in (("image", "图片"), ("video", "视频"), ("quote", "报价")):
        if category in wanted and category not in kinds:
            partial = True
            parts.append(description + "暂不可用。")
    if "experience" in kinds and "knowledge" not in kinds:
        parts.append("专家处置建议：" + kinds["experience"]["text"])
    if cause or not kinds or ("knowledge" in wanted and not kinds.keys() & {"knowledge", "experience"}) or "human" in wanted:
        parts.append("已转交人工核实。")
        return "handoff", cause or "no_source", "".join(parts)
    return "completed", "partial" if partial else "completed", "".join(parts)


@dataclass
class Prepared:
    """通过预检或带有受控拒绝结果的候选工具，统一携带可回填的唯一标识。"""

    id: str
    name: str
    arguments: dict
    error: Observation | None = None


class Runner:
    """单次领取的同步调度器，数据库事务只跨本地快照变更，不包围网络调用。"""

    def __init__(self, run: Run, me: Actor):
        """从已领取的 Run 和 Actor 初始化预算与快照，不返回值，配置缺失抛 KeyError。"""
        self.run, self.me = run, me
        self.started = monotonic()
        self.spent = run.elapsed_ms
        self.renewed = self.started
        self.limits = run.config["limits"]
        self.provider = provider_for(run, me)
        self.declarations = [tool.declaration() for tool in REGISTRY.values() if me.role in tool.roles]
        self.context = Context(me, run.product_id, run.message, run.config,
                               frozenset(intents(run.message, run.previous_intents)), run.id,
                               self.limits["tool_timeout_ms"] / 1000)

    def elapsed(self) -> int:
        """无额外参数，返回累计实际执行毫秒整数，不计宕机等待，无业务异常。"""
        return self.spent + int((monotonic() - self.started) * 1000)

    def owned(self) -> tuple:
        """无额外参数，返回身份、状态及未过期租约的 SQL 条件元组，无业务异常。"""
        return (Run.id == self.run.id, Run.shop_id == self.me.shop_id, Run.user_id == self.run.user_id,
                Run.status == "running", Run.lease == self.run.lease, Run.lease_until > now())

    def guard(self) -> int:
        """无额外参数，返回剩余毫秒整数，超时抛 Limit，取消或失去租约抛 Stopped。"""
        with SessionLocal() as session:
            if monotonic() - self.renewed >= 10:
                # 慢速本地推理可能长于单个领取周期，仅活跃且持有旧令牌的执行者可续约。
                if not session.execute(update(Run).where(*self.owned()).values(
                        lease_until=now() + 35_000, elapsed_ms=self.elapsed(), updated_at=now())).rowcount:
                    raise Stopped
                session.commit()
                self.renewed = monotonic()
            elif not session.scalar(select(Run.id).where(*self.owned())):
                raise Stopped
        available = self.limits["timeout_ms"] - self.elapsed()
        if available <= 0:
            raise Limit("deadline")
        return available

    def persist(self, status: str = "running", reason: str = "", answer: str = "") -> None:
        """按状态、原因、答复字符串提交检查点或终态，无返回，领取失效抛 Stopped，数据库故障向上传递。"""
        run = self.run
        ticket_id = uid() if status == "handoff" else None
        fields = dict(status=status, reason=reason, answer=answer, elapsed_ms=self.elapsed(),
                      updated_at=now(), steps=run.steps, sources=run.sources, model_steps=run.model_steps, config=run.config,
                      tool_calls=run.tool_calls, tokens=run.tokens, retries=run.retries, ticket_id=ticket_id,
                      lease=run.lease if status == "running" else "",
                      lease_until=now() + 35_000 if status == "running" else 0)
        with SessionLocal.begin() as session:
            if not session.execute(update(Run).where(*self.owned()).values(**fields)).rowcount:
                raise Stopped
            # 本地复核与终态提交在同一事务内，覆盖推理期间的示范停用、回退与资料撤销。
            if status in {"completed", "handoff"} and not current_sources(session, run):
                status, reason, ticket_id = "handoff", "source_changed", ticket_id or uid()
                session.execute(update(Run).where(Run.id == run.id, Run.shop_id == run.shop_id,
                    Run.user_id == run.user_id).values(status=status, reason=reason, ticket_id=ticket_id,
                    sources=[], answer="资料已更新，本次请求已交由人工核实。"))
            if ticket_id:
                # 只有获胜的终态更新可创建工单，落库失败时整次状态修改一并回滚。
                session.add(Ticket(id=ticket_id, shop_id=self.me.shop_id, run_id=run.id,
                                   product_id=run.product_id, question=run.message[:800], reason=reason))
            if status != "running":
                audit(session, self.me, "harness." + status, run.id, dict(
                    trace_id=run.trace_id, reason=reason, calls=run.tool_calls,
                    steps=run.model_steps, elapsed_ms=fields["elapsed_ms"], ticket_id=ticket_id))
        if status != "running":
            LOG.info("运行结束 trace_id=%s status=%s reason=%s calls=%s elapsed_ms=%s",
                     run.trace_id, status, reason, run.tool_calls, fields["elapsed_ms"])

    def collect(self, jobs: dict[str, Future], timeout_ms: int) -> dict:
        """按调用编号与 Future 字典、整数时限收集结果，返回配对字典，超时或撤销抛 Limit、Stopped。"""
        started = self.elapsed()
        pending = {future: key for key, future in jobs.items()}
        results = {}
        try:
            while pending:
                left = min(self.guard(), timeout_ms - (self.elapsed() - started))
                if left <= 0:
                    break
                done, _ = wait(pending, timeout=min(left / 1000, 0.2), return_when=FIRST_COMPLETED)
                for future in done:
                    identifier = pending.pop(future)
                    try:
                        value = future.result()
                    except ProviderFailure as error:
                        value = Observation(str(error))
                    except Exception:
                        value = Observation("provider_error")
                    results[identifier] = (value, self.elapsed() - started)
            for key in pending.values():
                results[key] = (Observation("timeout"), self.elapsed() - started)
            return results
        finally:
            for future in pending:
                future.cancel()

    def record(self, item: Prepared, result: Observation, start: int, duration: int, parallel: bool) -> None:
        """按 Prepared、Observation、起点和耗时整数及并行布尔标志追加脱敏记录，无返回，非法状态抛 KeyError。"""
        summary = NOTES[result.code]
        if result.sources and result.code == "ok":
            summary += f"（{len(result.sources)} 条）"
        self.run.steps.append(dict(
            call_id=item.id, tool=item.name, arguments=item.arguments, status=result.status, code=result.code,
            step=self.run.model_steps, summary=summary, elapsed_ms=duration, offset_ms=start, parallel=parallel,
            source_ids=[source["id"] for source in result.sources],
        ))
        for source in result.sources:
            self.run.sources.append(dict(source, call_id=item.id))

    def check(self, stage: str, text: str) -> None:
        """按阶段和文本字符串调用输入或输出风控，无返回，拒绝、宕机或超时抛 Limit。"""
        start = self.elapsed()
        timeout = min(self.guard(), self.limits["tool_timeout_ms"])
        task = submit(safety, self.run, self.me, stage, text, timeout / 1000)
        result, duration = self.collect({"check": task}, timeout)["check"]
        if result.code != "ok":
            self.record(Prepared(uid(), "safety", {"stage": stage}), result, start, duration, False)
            raise Limit("unsafe" if result.code == "unsafe" else "safety_unavailable")

    def decide(self, candidates: tuple[dict, ...] = ()) -> Decision | None:
        """按可选示范字典元组执行语义或工具决策，返回 Decision 或重试标志 None，耗尽抛 Limit，失权抛 Stopped。"""
        run = self.run
        if run.model_steps >= self.limits["max_steps"]:
            raise Limit("step_limit")
        policy = ""
        if run.config.get("playbook_version"):
            with SessionLocal() as session:
                version, summary = active_policy(session, run.shop_id, run.product_id)
            if version != run.config["playbook_version"]:
                raise Limit("source_changed")
            policy = "硬规则优先，以下已审总纲优先于个例，仅用于判断处置场景。\n" + summary + "\n"
        messages = semantic_messages(run.message, candidates, policy) if candidates else transcript(run)
        if not candidates and policy:
            messages[0]["content"] += policy
        # 无供应商分词器时以序列化字节数保守预留。实际返回计量更高时按较大值补扣。
        estimate = len(json.dumps([messages, [] if candidates else self.declarations], ensure_ascii=False).encode())
        available = self.limits["max_tokens"] - run.tokens - estimate
        if available <= 0:
            raise Limit("token_limit")
        run.model_steps += 1
        run.tokens += estimate
        self.persist()
        start = self.elapsed()
        timeout = min(self.guard(), self.limits["model_timeout_ms"])
        remaining = dict(timeout_ms=timeout, tokens=available, retries=self.limits["max_retries"] - run.retries,
                         steps=self.limits["max_steps"] - run.model_steps, calls=self.limits["max_calls"] - run.tool_calls)
        if candidates:
            job = submit(arbitrate, run.config, self.me, messages, len(candidates), remaining)
        else:
            job = submit(self.provider.decide, messages, self.declarations, remaining)
        result, elapsed = self.collect({"model": job}, timeout)["model"]
        # 预算预留和供应商实报分列，缺少计量时不能据此推断费用为零。
        measured = result.tokens if isinstance(result, Decision) and result.tokens > 0 else None
        run.config.setdefault("usage", []).append(dict(
            step=run.model_steps, elapsed_ms=elapsed, provider_tokens=measured,
            purpose="semantic" if candidates else "actions",
            budget_units=max(estimate, measured or 0),
            status="ok" if isinstance(result, Decision) else result.code,
        ))
        if isinstance(result, Decision):
            run.tokens += max(0, result.tokens - estimate)
            if run.tokens >= self.limits["max_tokens"]:
                raise Limit("token_limit")
            return result
        self.record(Prepared(uid(), "provider", {}), result, start, elapsed, False)
        # 外部推理超时可能已经计费。只重试尚未发出的请求或本地推理的瞬时失败。
        retryable = result.code == "busy" or (run.config["provider"] in {"offline", "cli"}
                                                 and result.code in {"timeout", "unavailable"})
        if retryable and remaining["retries"] > 0:
            run.retries += 1
            self.persist()
            return None
        raise Limit(result.code)

    def prepare(self, calls: tuple[Call, ...]) -> list[Prepared]:
        """校验候选 Call 元组的额度、标识及参数，返回执行列表，预算不足抛 Limit。"""
        run = self.run
        if len(calls) > self.limits["max_calls"] - run.tool_calls:
            raise Limit("call_limit")
        run.tool_calls += len(calls)
        counts = Counter(call.id for call in calls if isinstance(call.id, str))
        used = {step["call_id"] for step in run.steps}
        prepared = []
        for call in calls:
            args, error = parse(call, self.context)
            name = call.name if isinstance(call.name, str) and call.name in REGISTRY else "unknown_tool"
            identifier = call.id
            if (not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier) or
                    counts[identifier] != 1 or identifier in used or identifier.lower().startswith(("sk-", "bearer"))):
                # 避免把歧义 ID 传给下轮模型。唯一的本地错误引用只用于纠正，不执行原调用。
                identifier, args, error = "invalid_" + uid(), {}, Observation("invalid_id")
            used.add(identifier)
            prior_failure = any(step["tool"] == name and step["status"] != "ok" for step in run.steps)
            if prior_failure:
                if run.retries >= self.limits["max_retries"]:
                    error = Observation("retry_limit")
                else:
                    run.retries += 1
            prepared.append(Prepared(identifier, name, args, error))
        self.persist()
        return prepared

    def resolve(self, candidates: tuple[dict, ...]) -> Observation:
        """用候选字典元组请求语义确认，返回仅含获选已审正文的 Observation，预算、模型或租约失败抛 Limit 或 Stopped。"""
        # 只接受对本轮只读快照的编号引用。即使模型另有措辞，也没有直接产出客户答复的通道。
        decision = self.decide(candidates)
        while decision is None:
            decision = self.decide(candidates)
        if not decision.selection:
            return Observation("no_match")
        chosen = candidates[decision.selection - 1]
        return Observation("ok", (dict(id=chosen["id"], kind="experience", version=chosen["version"],
                                       product_id=self.run.product_id, text=chosen["answer"]),))

    def batch(self, items: list[Prepared]) -> None:
        """调度相互独立的 Prepared 列表，无返回，拒绝、转人工或失权抛 Limit、Stopped。"""
        run = self.run
        start = self.elapsed()
        jobs, results = {}, {}
        for item in items:
            if not item.error:
                tool = REGISTRY[item.name]
                # 仅最近一次成功的空检索可解锁示范。更早的空结果不能掩盖当前知识服务故障。
                if tool.dependency and next((s["code"] for s in reversed(run.steps)
                                             if s["tool"] == tool.dependency), None) != "no_match":
                    item.error = Observation("dependency")
                if tool.dependency and any(s["kind"] == "knowledge" for s in run.sources):
                    item.error = Observation("dependency")
            if item.error:
                results[item.id] = (item.error, 0)
            else:
                self.guard()
                jobs[item.id] = submit(invoke, REGISTRY[item.name], self.context)
        results.update(self.collect(jobs, self.limits["tool_timeout_ms"]))
        stop = ""
        # 结果依据标识取回，观察按声明顺序入库，可逆序完成且单项异常不吞掉其他结果。
        for item in items:
            result, duration = results[item.id]
            if item.name == "search_experience" and result.code in {"ok", "no_match"}:
                run.config["experience_mode"] = "lexical" if run.config["provider"] == "offline" else "semantic"
            if result.candidates:
                try:
                    result = self.resolve(result.candidates)
                except Limit as failure:
                    self.record(item, Observation(str(failure)), start, self.elapsed() - start, False)
                    raise
                duration = self.elapsed() - start
                if result.code == "no_match":
                    # 模型已明确拒绝候选，不能反复抽样直到命中或由其他素材掩盖不确定性。
                    stop = "no_source"
            self.record(item, result, start, duration, len(jobs) > 1 and item.id in jobs)
            # 同一并发组内安全拒绝优先级最高，不能被普通预算故障覆写。
            if result.code in {"forbidden", "unsafe"} or (result.code == "retry_limit" and not stop):
                stop = result.code
            if result.code == "handoff" and not stop:
                stop = "human" if "human" in self.context.labels else "no_source"
        if stop:
            raise Limit(stop)
        self.persist()

    def drive(self) -> None:
        """无额外参数，循环决策、观察并提交终态，无返回，取消或接管抛 Stopped，故障由上层处理。"""
        run = self.run
        try:
            self.check("input", run.message)
            while True:
                decision = self.decide()
                if decision is None:
                    continue
                if not decision.calls:
                    break
                group = []
                for item in self.prepare(decision.calls):
                    if item.name in REGISTRY and REGISTRY[item.name].parallel:
                        group.append(item)
                        continue
                    if group:
                        self.batch(group)
                        group = []
                    self.batch([item])
                if group:
                    self.batch(group)
            self.guard()
            status, reason, answer = render(run, "")
            self.check("output", answer)
            self.guard()
        except Limit as stop:
            code = str(stop)
            # 模型未能最终确认、主动转接或预算耗尽时，不把在途专家意见当成已确认结论。
            run.sources = [source for source in run.sources if source["kind"] != "experience"]
            status, reason, answer = render(run, code)
            # 非正常结束时也不能绕过出站风控；总时限到达时只允许固定保守文案。
            if code in {"deadline", "token_limit", "unsafe", "forbidden", "safety_unavailable"}:
                run.sources = []
                answer = "本次请求需要人工核实。"
            elif run.config["safety"] == "peer":
                try:
                    self.check("output", answer)
                except Limit as denied:
                    run.sources = []
                    reason, answer = str(denied), "本次请求需要人工核实。"
        self.persist(status, reason, answer)


def execute(run_id: str, me: Actor, resume: bool = False) -> None:
    """领取字符串标识对应的运行，按 Actor 和布尔恢复标志执行，无返回，恢复冲突抛 409。"""
    try:
        run = claim(run_id, me, resume)
    except HTTPException:
        if resume:
            raise
        return
    runner = Runner(run, me)
    try:
        runner.drive()
    except Stopped:
        return
    except Exception as exc:
        # 不记录第三方错误详情或堆栈参数，只保留检索故障所需的类型和追踪标识。
        LOG.error("运行中断 trace_id=%s type=%s", run.trace_id, type(exc).__name__)
        try:
            runner.persist("interrupted", "interrupted")
        except Stopped:
            return
