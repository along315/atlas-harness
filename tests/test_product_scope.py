"""验证正式新运行和专家示范不得隐式绑定演练商品，旧运行仍可按原请求回读。"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.harness_store import Demonstration, Run

RUN = {"message": "手册丢失怎么补领", "session_id": "manual-scope", "request_id": "first-scope"}
EXAMPLE = {"question": "手册丢失怎么补领", "answer": "请到服务台申请补领。", "reason": "补领需要核对申请信息。"}


def test_production_rejects_implicit_product(client: TestClient, session: Session,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """使用 TestClient、隔离 Session 和 pytest 环境补丁验证存在兼容商品时仍不得自动绑定，无返回，偏差抛 AssertionError。"""
    client.post("/api/local/products", json={"product_id": "TRAVEL-01", "title": "在册商品"}).raise_for_status()
    monkeypatch.setenv("ATLAS_ENV", "production")
    for path, body in (("/api/runs", RUN), ("/api/demonstrations", EXAMPLE)):
        for request in (body, dict(body, product_id=""), dict(body, product_id="   ")):
            assert client.post(path, json=request).status_code == 422
    assert session.scalar(select(Run.id).limit(1)) is None
    assert session.scalar(select(Demonstration.id).limit(1)) is None
    # 远端工具没有本地商品查找这道防线，必须在运行占用之前拒绝缺商品的新请求。
    monkeypatch.setenv("HARNESS_KNOWLEDGE", "peer")
    monkeypatch.setenv("HARNESS_ASSETS", "peer")
    assert client.post("/api/runs", json=RUN).status_code == 422
    assert session.scalar(select(Run.id).limit(1)) is None


def test_previous_request_and_explicit_product(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """以 TestClient 与 pytest 环境补丁验证老请求幂等、异参冲突和显式商品，无返回，协议偏差抛 AssertionError。"""
    for sku in ("TRAVEL-01", "PAPER-7"):
        client.post("/api/local/products", json={"product_id": sku, "title": "纸质手册"}).raise_for_status()
    legacy = client.post("/api/runs", json=RUN).raise_for_status().json()
    monkeypatch.setenv("ATLAS_ENV", "production")
    replay = client.post("/api/runs", json=RUN).raise_for_status().json()
    assert replay["id"] == legacy["id"] and replay["product_id"] == "TRAVEL-01"
    assert client.post("/api/runs", json=dict(RUN, product_id="PAPER-7")).status_code == 409
    request = dict(RUN, request_id="own-scope", product_id="PAPER-7")
    own = client.post("/api/runs", json=request).raise_for_status().json()
    assert own["id"] != legacy["id"] and own["product_id"] == "PAPER-7"
    example = client.post("/api/demonstrations", json=dict(EXAMPLE, product_id="PAPER-7")).raise_for_status().json()
    assert example["product_id"] == "PAPER-7"
