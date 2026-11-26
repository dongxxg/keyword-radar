"""TDD RED: config 默认值与 config_hash 稳定性（任务 2.2）。

默认值来源：design.md D4/D6/D7/D8 与 specs 阈值。
"""

import dataclasses

from kradar.config import Config, config_hash


def test_config_defaults_match_design() -> None:
    c = Config()
    assert c.anchor == "weather"
    assert c.geo == "US"
    assert c.schema_version == 1
    # 有量判定与锚护栏
    assert c.volume_threshold == 2
    assert c.anchor_floor == 10
    # 晋升：尾随 30 天内有量 >= 5 天
    assert c.promotion_window_days == 30
    assert c.promotion_min_days == 5
    # 容量与采样预算
    assert c.watchlist_capacity == 1000
    assert c.pool_capacity == 3000
    assert c.pool_daily_budget == 200
    # 休眠 / 退役 / 熔断 / 重试
    assert c.dormant_strikes == 3
    assert c.retire_blank_days == 30
    assert c.circuit_breaker_k == 4
    assert c.max_retries == 3
    # 限速抖动区间（GHA 共享 IP 下的安全值）
    assert c.batch_min_delay_s == 15
    assert c.batch_max_delay_s == 30
    assert c.batch_min_delay_s < c.batch_max_delay_s
    # related queries 周扫节奏
    assert c.related_interval_days == 7


def test_config_is_immutable() -> None:
    c = Config()
    assert dataclasses.is_dataclass(c)
    try:
        c.anchor = "news"  # type: ignore[misc]
    except dataclasses.FrozenInstanceError:
        pass
    else:
        raise AssertionError("Config SHALL be frozen（不可变规则）")


def test_config_hash_is_stable_and_sensitive() -> None:
    a = config_hash(Config())
    b = config_hash(Config())
    assert a == b
    assert len(a) == 64
    assert config_hash(Config(anchor="news")) != a
