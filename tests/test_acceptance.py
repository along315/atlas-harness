"""独立验收 P04。验证预算停止、调用关联和示范的审核边界。"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain import seed


def test_exhausted_run_replay_keeps_one_ticket(
    visitor_client: TestClient, client: TestClient, other_client: TestClient, session: Session
) -> None:
    """检验耗尽预算后的重放。参数为甲店访客、甲乙店管理员客户端与隔离会话。无返回值，断言失败抛 AssertionError。"""
    seed(session, "shop-a")
    session.commit()
    request = {
        "message": "指南有几份，能看图片和讲解视频吗，今天多少钱？",
        "session_id": "qa-bounded", "request_id": "qa-bounded-request", "max_steps": 1,
    }
    stopped = visitor_client.post("/api/runs", json=request).raise_for_status().json()
    assert stopped["status"] == "handoff" and stopped["ticket_id"] and stopped["reason"]
    assert stopped["model_steps"] == 1
    replay = visitor_client.post("/api/runs", json=request).raise_for_status().json()
    assert (replay["id"], replay["ticket_id"], replay["steps"]) == (
        stopped["id"], stopped["ticket_id"], stopped["steps"],
    )
    tickets = client.get("/api/tickets").json()["items"]
    assert [row["id"] for row in tickets if row["run_id"] == stopped["id"]] == [stopped["ticket_id"]]
    assert other_client.get("/api/runs/" + stopped["id"]).status_code == 404


def test_multi_tool_observations_keep_unique_ids(client: TestClient, session: Session) -> None:
    """检查并行观察与报价引用。参数为管理员客户端与隔离会话。无返回值，断言失败抛 AssertionError。"""
    seed(session, "shop-a")
    session.commit()
    result = client.post("/api/runs", json={
        "session_id": "qa-parallel", "message": "请展示图片和视频，告诉我有几份指南，价格如何？",
    }).raise_for_status().json()
    assert result["status"] == "completed" and result["model_steps"] >= 2
    steps = result["steps"]
    assert len(steps) == len({step["call_id"] for step in steps}) >= 2
    assert all(step["call_id"] and step["status"] == "ok" for step in steps)
    assert {"image", "video", "knowledge"} <= {source["kind"] for source in result["sources"]}
    assert result["quote_requested"] and "两份" in result["answer"]
    # 随机追踪号也可能包含这四位数字，只检查真正展示的正文和工具输入。
    visible = [result["answer"], *(source["text"] for source in result["sources"])]
    assert all("2480" not in text.replace(",", "") for text in visible)
    assert all(not {"amount_cents", "price_cents", "price"}.intersection(step["arguments"]) for step in steps)


def test_only_reviewed_demo_resolves_repeat_question(
    client: TestClient, operator_client: TestClient, reviewer_client: TestClient, other_client: TestClient, session: Session
) -> None:
    """检验示范草稿与审批锁。参数为甲店管理员、运营、审核员及乙店管理员客户端和隔离 Session。无返回值，断言失败抛 AssertionError。"""
    # 运行前显式登记演示商品，签证问题在其已审知识中没有匹配项。
    seed(session, "shop-a")
    session.commit()
    question = "能代办签证吗？"
    first = client.post("/api/runs", json={"session_id": "qa-unanswered", "message": question}).json()
    assert first["status"] == "handoff"
    demo = operator_client.post("/api/demonstrations", json={
        "question": question, "answer": "签证材料需要自行提交至领事馆。", "reason": "补充适用范围",
        "ticket_id": first["ticket_id"],
    }).raise_for_status().json()
    path = "/api/demonstrations/" + demo["id"]
    review = {"revision": demo["revision"], "version": 1, "decision": "approve"}
    assert other_client.get(path).status_code == 404
    assert operator_client.post(path + "/review", json=review).status_code == 403
    pending = client.post("/api/runs", json={"session_id": "qa-pending", "message": question}).json()
    assert "领事馆" not in pending["answer"]
    assert reviewer_client.post(path + "/review", json=review).json()["active_version"] == 1
    assert client.post(path + "/versions", json={"revision": demo["revision"]}).status_code == 409
    live = client.post("/api/runs", json={"session_id": "qa-live", "message": question}).json()
    assert live["status"] == "completed" and "领事馆" in live["answer"]
    assert any(row["kind"] == "experience" and row["version"] == 1 for row in live["sources"])
