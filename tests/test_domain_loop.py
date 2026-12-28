"""模型和工具的故障注入、预算、租约与并发边界验收。"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import harness_loop
from app.core import Actor, SessionLocal
from app.domain import seed
from app.harness_loop import Runner, Stopped, claim
from app.harness_providers import Call, Decision, OfflineProvider, config
from app.harness_store import Run, Ticket, uid
from app.harness_tools import Context, Observation, REGISTRY, assets, knowledge

PRODUCT = {"product_id": "TRAVEL-01"}
ADMIN = Actor("admin-a", "admin", "shop-a", "admin-a")


@pytest.fixture(autouse=True)
def isolated(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """用 Session 和环境替换器确保仅启用合成资料与离线策略，无返回，数据库错误向上传递。"""
    monkeypatch.setenv("HARNESS_PROVIDER", "offline")
    seed(session, ADMIN.shop_id)
    session.commit()


def execute(client: TestClient, message: str = "指南有几份？", **kwargs) -> dict:
    """以测试客户端、问题字符串和请求选项发起运行，返回结果字典，异常响应抛 AssertionError。"""
    response = client.post("/api/runs", json=dict(session_id="synthetic", message=message, **kwargs))
    assert response.status_code == 200, response.text
    return response.json()


def test_reverse_completion(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """通过客户端和替换器强制素材先于知识完成，验证调用和来源配对，无返回，失败抛 AssertionError。"""
    finished, order = Event(), []

    def delayed(ctx: Context) -> Observation:
        """接收 Context 等待素材结束后返回知识 Observation，串行执行抛 AssertionError。"""
        assert finished.wait(2)
        result = knowledge(ctx)
        order.append("knowledge")
        return result

    def early(ctx: Context) -> Observation:
        """接收 Context 先查询素材再释放等待，返回 Observation，数据库错误向上传递。"""
        result = assets(ctx)
        order.append("image")
        finished.set()
        return result

    monkeypatch.setitem(REGISTRY, "search_knowledge", replace(REGISTRY["search_knowledge"], handler=delayed))
    monkeypatch.setitem(REGISTRY, "search_assets", replace(REGISTRY["search_assets"], handler=early))
    run = execute(client, "几份手册，能看图片吗？")
    assert order == ["image", "knowledge"]
    first, second = run["steps"]
    assert first["offset_ms"] == second["offset_ms"] and first["parallel"] and second["parallel"]
    assert {s["call_id"]: s["kind"] for s in run["sources"]} == {
        first["call_id"]: "knowledge", second["call_id"]: "image",
    }


@pytest.mark.parametrize("failure", ["timeout", "tool_error", "invalid_response"])
def test_partial_failure(client: TestClient, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    """对测试客户端按故障字符串替换素材执行器，验证有界重试及部分成功，无返回，失败抛 AssertionError。"""
    calls = []

    def broken(ctx: Context) -> Observation:
        """接收 Context 注入超时、异常或非法结果，返回 Observation 或抛 RuntimeError。"""
        calls.append(ctx.product)
        if failure == "tool_error":
            raise RuntimeError("机密信息不应出现在响应")
        if failure == "timeout":
            time.sleep(0.35)
            return Observation("ok")
        return Observation("unknown")

    monkeypatch.setitem(REGISTRY, "search_assets", replace(REGISTRY["search_assets"], handler=broken))
    monkeypatch.setenv("HARNESS_TOOL_TIMEOUT_MS", "100")
    run = execute(client, "几份指南，能看图片吗？")
    assert run["reason"] == "partial" and "两份" in run["answer"] and "图片暂不可用" in run["answer"]
    assert "机密信息" not in str(run)
    assert [s["code"] for s in run["steps"] if s["tool"] == "search_assets"] == [failure] * len(calls)
    assert len(calls) == (1 if failure == "invalid_response" else 2)
    assert run["retries"] == len(calls) - 1 and len(run["sources"]) == 1


def test_protocol_repairs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """以客户端与替换器验证模型看到受控错误后能修正未知工具和歧义标识，无返回，失败抛 AssertionError。"""
    seen = []

    def scripted(self: OfflineProvider, messages: list, tools: list, remaining: dict) -> Decision:
        """用离线实例、消息、工具及预算模拟两轮纠正，返回 Decision，协议不符由外层断言发现。"""
        seen.append(messages)
        if len(seen) == 1:
            return Decision((
                Call("old", "missing", {"secret": "敏感参数"}),
                Call("dup", "request_quote", PRODUCT), Call("dup", "handoff", PRODUCT),
                Call("", "handoff", PRODUCT), Call("asset", "search_assets", PRODUCT),
            ))
        if len(seen) == 2:
            return Decision((Call("new", "search_knowledge", json.dumps(PRODUCT)),))
        return Decision()

    monkeypatch.setattr(OfflineProvider, "decide", scripted)
    run = execute(client, "手册有几份，能看图吗？")
    assert run["status"] == "completed" and "两份" in run["answer"]
    assert [s["code"] for s in run["steps"]] == ["unknown_tool", "invalid_id", "invalid_id", "invalid_id", "ok", "ok"]
    replies = [m for m in seen[1] if m["role"] == "tool"]
    assert len({m["tool_call_id"] for m in replies}) == 5
    assert {s["call_id"] for s in run["sources"]} == {"asset", "new"}
    assert "敏感参数" not in str(seen) and "敏感参数" not in str(run)


@pytest.mark.parametrize("arguments, code", [
    ({"product_id": "OTHER"}, "forbidden"), ({"shop_id": "shop-b", **PRODUCT}, "invalid_arguments"),
    ('{"product_id":"TRAVEL-01","product_id":"OTHER"}', "invalid_arguments"), (None, "invalid_arguments"),
    ("{bad", "invalid_arguments"), ([], "invalid_arguments"),
])
def test_invalid_arguments(client: TestClient, monkeypatch: pytest.MonkeyPatch,
                           arguments: object, code: str) -> None:
    """以客户端、替换器、候选参数和代码字符串核对拒绝边界，无返回，失败抛 AssertionError。"""
    def scripted(self: OfflineProvider, messages: list, tools: list, remaining: dict) -> Decision:
        """按离线实例、消息列表、工具列表和预算字典提出非法请求，返回 Decision，无异常。"""
        return Decision((Call("first", "search_knowledge", arguments),)) if len(messages) == 2 else Decision()

    monkeypatch.setattr(OfflineProvider, "decide", scripted)
    run = execute(client)
    assert run["steps"][0]["code"] == code and run["steps"][0]["arguments"] == {}
    assert run["status"] == "handoff" and not run["sources"]


@pytest.mark.parametrize("key, value, expected", [
    ("MAX_STEPS", 1, "step_limit"), ("MAX_CALLS", 1, "call_limit"),
    ("MAX_TOKENS", 8, "token_limit"), ("TIMEOUT_MS", 1, "deadline"),
])
def test_limits(client: TestClient, monkeypatch: pytest.MonkeyPatch, key: str, value: int, expected: str) -> None:
    """以客户端、配置替换器、参数名、整数上限与预期码验证超限行为，无返回，失败抛 AssertionError。"""
    monkeypatch.setenv("HARNESS_" + key, str(value))
    run = execute(client, "有几份说明书，能看照片吗？")
    assert run["status"] == "handoff" and run["reason"] == expected and run["ticket_id"]
    if key in {"MAX_CALLS", "MAX_TOKENS"}:
        assert not run["steps"] and run["tool_calls"] == 0


def test_cancel_late_worker(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """以客户端及替换器在读取进行时发起取消，确认迟到结果无效，无返回，失败抛 AssertionError。"""
    entered, release = Event(), Event()

    def slow(ctx: Context) -> Observation:
        """以 Context 模拟已发出的只读工具，返回迟到的 Observation，等待失败抛 AssertionError。"""
        entered.set()
        assert release.wait(5)
        return Observation("ok", (dict(id="late", text="不能覆盖取消", kind="knowledge", version=1),))

    monkeypatch.setitem(REGISTRY, "search_knowledge", replace(REGISTRY["search_knowledge"], handler=slow))
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(execute, client)
        try:
            assert entered.wait(5)
            run_id = client.get("/api/runs").json()["items"][0]["id"]
            assert client.post(f"/api/runs/{run_id}/resume").status_code == 409
            for _ in range(2):
                assert client.post(f"/api/runs/{run_id}/cancel").json()["status"] == "cancelled"
        finally:
            release.set()
        row = result.result(timeout=5)
    assert row["status"] == "cancelled" and not row["answer"] and not row["sources"] and not row["ticket_id"]


def test_lease_fencing(client: TestClient, session: Session) -> None:
    """用客户端和 Session 模拟持久化后崩溃、过期抢占及迟到写入，无返回，失效租约应抛 Stopped。"""
    row = Run(user_id=ADMIN.user_id, shop_id=ADMIN.shop_id, session_id="restore", request_id=uid(),
              fingerprint="sample", product_id="TRAVEL-01", message="几份手册", config=config(ADMIN))
    session.add(row)
    session.commit()
    worker = Runner(claim(row.id, ADMIN, False), ADMIN)
    worker.batch(worker.prepare(worker.decide().calls))
    assert len(worker.run.sources) == 1
    with SessionLocal.begin() as transaction:
        transaction.get(Run, row.id).lease_until = 1
    assert client.get(f"/api/runs/{row.id}").json()["status"] == "interrupted"
    result = client.post(f"/api/runs/{row.id}/resume").json()
    assert result["status"] == "completed" and result["tool_calls"] == 1 and len(result["steps"]) == 1
    with pytest.raises(Stopped):
        worker.persist("handoff", "no_source", "迟到结果")
    assert session.scalar(select(func.count()).select_from(Ticket)) == 0


def test_concurrent_request(client: TestClient, session: Session) -> None:
    """用客户端和 Session 并发提交同一业务请求，验证运行和工单唯一，无返回，失败抛 AssertionError。"""
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = [pool.submit(execute, client, "能代办签证吗？", request_id="same-operation") for _ in range(4)]
        results = [future.result(timeout=10) for future in pending]
    assert len({row["id"] for row in results}) == 1
    assert session.scalar(select(func.count()).select_from(Run)) == 1
    assert session.scalar(select(func.count()).select_from(Ticket)) == 1


def test_withdrawn_during_decision(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """在 TestClient 运行途中用替换器模拟审核撤回，确认终态重验来源，无返回，失败抛 AssertionError。"""
    from app.harness_store import Reference

    original = OfflineProvider.decide

    def withdraw(self: OfflineProvider, messages: list, tools: list, remaining: dict) -> Decision:
        """接收适配器、消息、工具及预算，模拟并发撤回并返回 Decision，数据库故障向上传递。"""
        if any(item["role"] == "tool" for item in messages):
            with SessionLocal.begin() as txn:
                ref = txn.scalar(select(Reference).where(Reference.key == "guide", Reference.shop_id == "shop-a"))
                ref.approved = False
        return original(self, messages, tools, remaining)

    monkeypatch.setattr(OfflineProvider, "decide", withdraw)
    result = execute(client)
    assert result["status"] == "handoff" and result["reason"] == "source_changed"
    assert not result["sources"] and "两份" not in result["answer"]
