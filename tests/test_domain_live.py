"""仅在明确指定隔离回环服务时使用真实本地模型验证工具选择。"""
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain import seed


@pytest.mark.skipif(not os.getenv("P04_TEST_OLLAMA_PORT"), reason="真实本地推理须显式选择隔离 Ollama")
def test_local_model(client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """通过客户端、Session 和环境替换器执行真实本地工具回合，无返回，模式或证据不符抛 AssertionError。"""
    port = int(os.environ["P04_TEST_OLLAMA_PORT"])
    assert 0 < port <= 65535
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{port}")
    seed(session, "shop-a")
    session.commit()
    for field in ("KNOWLEDGE", "ASSETS", "SAFETY"):
        monkeypatch.setenv("HARNESS_" + field, "local")
    monkeypatch.setenv("HARNESS_PROVIDER", "cli")
    monkeypatch.setenv("ATLAS_LLM_MODE", "cli")
    monkeypatch.setenv("ATLAS_LLM_MODEL", "qwen2.5:3b")
    monkeypatch.setenv("HARNESS_MODEL_TIMEOUT_MS", "150000")
    monkeypatch.setenv("HARNESS_TIMEOUT_MS", "320000")
    row = client.post("/api/runs", json={"session_id": "live-synthetic", "message": "远行服务包附几份使用指南？"}).json()
    print({key: row[key] for key in ("provider", "model", "status", "model_steps", "tool_calls", "elapsed_ms", "reason")})
    print([(s["step"], s["tool"], s["code"], s["elapsed_ms"]) for s in row["steps"]])
    assert row["provider"] == "cli" and row["model"] == "qwen2.5:3b"
    assert row["status"] == "completed" and "两份" in row["answer"], row["steps"]
    assert any(s["tool"] == "search_knowledge" and s["code"] == "ok" for s in row["steps"])
