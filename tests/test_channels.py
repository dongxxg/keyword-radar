"""TDD RED: Channel 协议契约与 Bing stub 行为（任务 3.1 / 3.3）。

spec 依据：daily-collection「Bing 适配器占位」——
stub 返回空结果 + available=False 供健康日志标 unsupported，不抛中断异常。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kradar.channels.base import Channel, ChannelError, ErrorStatus
from kradar.channels.bing import BingChannel


def test_channel_error_carries_status_and_attempts() -> None:
    err = ChannelError(ErrorStatus.RATE_LIMITED, attempts=3, detail="HTTP 429")
    assert err.status is ErrorStatus.RATE_LIMITED
    assert err.attempts == 3
    assert "rate_limited" in str(err)
    assert "429" in str(err)


def test_error_status_values() -> None:
    assert {s.value for s in ErrorStatus} == {"rate_limited", "timeout", "error"}


def test_bing_stub_returns_empty_and_never_raises() -> None:
    ch = BingChannel()
    assert ch.name == "bing"
    assert ch.available is False, "stub SHALL 标记不可用，供健康日志记录 unsupported"
    rows = ch.fetch_batch(["a", "b", "c", "d", "weather"], "today 1-m", "US")
    assert rows == []
    # 连续多次调用稳定空结果（幂等）
    assert ch.fetch_batch(["x", "y", "z", "w", "weather"], "now 7-d", "GB") == []


def test_protocol_structure() -> None:
    """Channel 协议成员定义 + Bing 实现结构兼容。"""
    assert "name" in Channel.__annotations__
    assert "available" in Channel.__annotations__
    assert "fetch_batch" in dir(Channel)
    assert isinstance(BingChannel(), Channel)  # runtime_checkable 结构检查
