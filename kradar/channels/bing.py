"""Bing 渠道 stub：仅占接口位（design.md D10）。

Google 用户量级远超 Bing，真实渠道接入推迟；
available=False 使 collect 层在健康日志标记 unsupported，不影响主流程。
"""

from __future__ import annotations

from typing import Any


class BingChannel:
    name = "bing"
    available = False

    def fetch_batch(
        self, keywords: list[str], window: str, geo: str
    ) -> list[dict[str, Any]]:
        """stub：永远返回空结果，不抛异常（spec: Bing 适配器占位）。"""
        return []
