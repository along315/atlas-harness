"""复核小模型总纲纠正的身份、时间、输出预算和安全边界。"""
from __future__ import annotations

import pytest

from app import harness_learning as learning
from app.harness_providers import ProviderFailure

CASES = [{"question": "导览设备坏了怎么办？", "reason": "报修需注明设备型号。", "answer": "联系设备管理员。"}]


def limits(provider: str, retries: int = 1) -> dict:
    """按通道名字符串和最大重试计数整数构造隔离配置，返回字典，无异常。"""
    return {"provider": provider, "limits": {"max_tokens": 24000, "max_retries": retries,
                                            "timeout_ms": 60000, "model_timeout_ms": 12000}}


def test_local_retry_preserves_original_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    """用 monkeypatch 环境替换器检查本地重发的内容、用量和时限，无返回，未通过抛 AssertionError。"""
    calls = []

    def invoke(config: dict, actor: object, messages: list, name: str, fields: dict, timeout: float, tokens: int) -> tuple[dict, int]:
        """接收配置、身份、消息列表、任务名、字段、时限和输出额度，返回模拟摘要与用量，无预期异常。"""
        calls.append((messages, timeout))
        return {"summary": "联系错误中心。" if len(calls) == 1 else "报修时核实设备型号。"}, 16

    monkeypatch.setattr(learning, "structured", invoke)
    output, count = learning.induce(limits("cli"), None, CASES, "设备必须登记。")
    assert output == "设备必须登记。\n补充原则：报修时核实设备型号。" and count == 32
    assert len(calls) == 2 and calls[0][1] >= calls[1][1] > 0
    assert calls[0][0][1] == calls[1][0][1] and "错误中心" not in str(calls[1])


@pytest.mark.parametrize("channel,code,retries,expected", [
    ("appkey", "invalid_response", 1, 1), ("cli", "timeout", 1, 1),
    ("cli", "unavailable", 1, 1), ("cli", "invalid_response", 0, 1), ("cli", "invalid_response", 3, 2),
])
def test_retry_limit(monkeypatch: pytest.MonkeyPatch, channel: str, code: str, retries: int, expected: int) -> None:
    """用替换器、通道与故障字符串、重试与期望次数整数检查拒绝和重发上限，无返回，错误时抛断言异常。"""
    attempts = []

    def reject(*args: object) -> tuple[dict, int]:
        """接收模型调用的位置参数对象，记录次数，恒抛 ProviderFailure，正常无返回。"""
        attempts.append(1)
        raise ProviderFailure(code)

    monkeypatch.setattr(learning, "structured", reject)
    with pytest.raises(ProviderFailure, match=code):
        learning.induce(limits(channel, retries), None, CASES, "")
    assert len(attempts) == expected
