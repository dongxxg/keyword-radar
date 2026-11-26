"""集中配置：所有默认值来自 design.md 决策；config_hash 用于 manifest 审计。"""

from __future__ import annotations

import dataclasses
import hashlib
import json


@dataclasses.dataclass(frozen=True)
class Config:
    """不可变配置（默认值 = design.md D4/D6/D7/D8 与 specs 阈值）。"""

    anchor: str = "weather"
    geo: str = "US"
    # spike 实测：now 7-d 为小时粒度；日粒度候选 today 1-m，待 spike v2 确认
    window: str = "today 1-m"
    schema_version: int = 1

    volume_threshold: int = 2  # "有量"判定下限（指数 >= 2）
    anchor_floor: int = 10  # 锚值护栏：批内锚指数低于此值 → 该批比值无效

    promotion_window_days: int = 30  # 晋升尾随窗口
    promotion_min_days: int = 5  # 窗口内有量天数阈值
    watchlist_capacity: int = 1000
    pool_capacity: int = 3000
    pool_daily_budget: int = 200  # 候选池每日采样预算

    dormant_strikes: int = 3  # 连续 N 次观测无量 → dormant
    retire_blank_days: int = 30  # 观察词连续 N 观测日无量 → retired
    related_interval_days: int = 7  # related queries 周扫节奏

    batch_min_delay_s: int = 15  # 批间抖动区间下限
    batch_max_delay_s: int = 30  # 批间抖动区间上限
    backoff_base_s: int = 30  # 退避序列：30s → 60s（两次退避；第 3 次尝试失败即终止）
    max_retries: int = 3  # 429 指数退避重试上限
    circuit_breaker_k: int = 4  # 连续 K 次限流 → 熔断


def config_hash(config: Config) -> str:
    """配置指纹：写入 manifest，重算时可判断口径是否一致。"""
    payload = json.dumps(dataclasses.asdict(config), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
