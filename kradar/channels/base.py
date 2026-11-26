"""Channel 协议与渠道错误类型（design.md Interfaces 契约）。

collect 层只依赖此协议，不感知具体渠道实现；
Bing 真实渠道接入时无需修改核心流水线（spec: Bing 适配器占位）。
"""

from __future__ import annotations

import enum
from typing import Any, Protocol, runtime_checkable


class ErrorStatus(str, enum.Enum):
    """渠道失败类别，供健康日志与退避/熔断决策。"""

    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    ERROR = "error"


class ChannelError(Exception):
    """渠道调用失败。attempts 为累计尝试次数（含首次）。"""

    def __init__(self, status: ErrorStatus, attempts: int, detail: str = "") -> None:
        self.status = status
        self.attempts = attempts
        self.detail = detail
        super().__init__(f"{status.value} after {attempts} attempt(s): {detail}")


@runtime_checkable
class Channel(Protocol):
    """渠道契约：一次调用返回一批（≤5 词）的整窗序列行。

    available=False 的实现（stub）被调用时返回空列表；
    collect 层据此在健康日志标记 unsupported。
    """

    name: str
    available: bool

    def fetch_batch(
        self, keywords: list[str], window: str, geo: str
    ) -> list[dict[str, Any]]:
        """返回整窗序列行（每词每日一行）；失败抛 ChannelError。"""
        ...
