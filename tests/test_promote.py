"""TDD RED: 晋升/退役规则（任务 5.3）。

spec 依据：pool-discovery「池子状态流转与容量控制」——
尾随窗口有量 ≥5 天晋升、满员按达标时间排队、观察词连续 30 观测日无量退役；
demand-aggregation「锚值护栏」——低锚批次不参与持续性统计。
"""

import dataclasses
from datetime import date, timedelta

from kradar.config import Config
from kradar.promote import build_daily_values, evaluate

WINDOW_END = "2026-11-30"


def make_rows(entries: list[tuple[str, str, int, str, int]]) -> list[dict]:
    """(keyword, date, value, batch_id, anchor_value) → raw 行列表。"""
    return [
        {
            "keyword": kw, "date": d, "value": value, "batch_id": batch_id,
            "geo": "US", "source": "google_trends", "metric": "trends_index",
            "schema_version": 1, "window": "today 1-m", "anchor": "weather",
            "collected_at": "2026-11-30T12:00:00+00:00",
        }
        for kw, d, value, batch_id, _anchor_value in entries
    ]


def with_anchor(rows: list[dict], anchor_by_batch: dict[str, int]) -> list[dict]:
    """给 fixture 补锚词行。"""
    out = list(rows)
    for batch_id, anchor_value in anchor_by_batch.items():
        sample = rows[0]
        out.append(
            {**sample, "keyword": "weather", "value": anchor_value, "batch_id": batch_id}
        )
    return out


def pool_word(last_seen: str = "2026-11-30") -> dict:
    return {
        "first_seen": "2026-10-01",
        "last_seen": last_seen,
        "sources": ["trending"],
        "status": "pool",
    }


def days_back(n: int) -> list[str]:
    """窗口内最近 n 天（含 WINDOW_END），全部落在晋升窗口内。"""
    end = date.fromisoformat(WINDOW_END)
    return [(end - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def evaluate_small(daily_values, watchlist, queue, pool_state, **overrides):
    base = {
        "volume_threshold": 2,
        "promotion_window_days": 30,
        "promotion_min_days": 5,
        "watchlist_capacity": 1000,
        "retire_blank_days": 30,
    }
    cfg = dataclasses.replace(Config(), **{**base, **overrides})
    return evaluate(
        pool_state,
        daily_values,
        watchlist,
        queue,
        config=cfg,
        window_end=WINDOW_END,
    )


def test_build_daily_values_applies_anchor_guard() -> None:
    rows = with_anchor(
        make_rows([
            ("good", "2026-11-01", 30, "b1", 5),   # 锚值 5 < 10 → 该批无效
            ("good", "2026-11-02", 8, "b2", 40),   # 有效
        ]),
        {"b1": 5, "b2": 40},
    )
    values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    assert values["good"] == {"2026-11-02": 8}, "低锚批 SHALL 被剔除"


def test_pool_word_promotes_after_min_volume_days() -> None:
    good_days = days_back(6)[:5]  # 5 个有效日
    entries = [("good", d, 6, f"b{i}", 50) for i, d in enumerate(good_days)]
    rows = with_anchor(make_rows(entries), {f"b{i}": 50 for i in range(5)})
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values, watchlist=set(), queue=[], pool_state={"good": pool_word()}
    )
    assert outcome.promoted == ["good"]
    assert outcome.queue == []


def test_below_min_days_not_promoted() -> None:
    few_days = days_back(4)
    entries = [("weak", d, 6, f"b{i}", 50) for i, d in enumerate(few_days)]
    rows = with_anchor(make_rows(entries), {f"b{i}": 50 for i in range(4)})
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values, watchlist=set(), queue=[], pool_state={"weak": pool_word()}
    )
    assert outcome.promoted == []
    assert outcome.queue == [], "未达标 SHALL 不入队"


def test_full_watchlist_enqueues_with_qualification_date() -> None:
    vol_days = days_back(6)[:5]
    entries = [("hot", d, 6, f"b{i}", 50) for i, d in enumerate(vol_days)]
    rows = with_anchor(make_rows(entries), {f"b{i}": 50 for i in range(5)})
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values,
        watchlist={"a", "b"},
        queue=[],
        pool_state={"hot": pool_word()},
        watchlist_capacity=2,
    )
    assert outcome.promoted == []
    assert outcome.queue == [{"keyword": "hot", "qualified_date": vol_days[4]}], \
        "达标日 SHALL 是第 5 个有量日"


def test_queue_fifo_promotes_oldest_first() -> None:
    entries_old = [("old", d, 6, f"bo{i}", 50) for i, d in enumerate(days_back(8)[:5])]
    entries_new = [("new", d, 6, f"bn{i}", 50) for i, d in enumerate(days_back(6)[:5])]
    rows = with_anchor(
        make_rows(entries_old + entries_new),
        {**{f"bo{i}": 50 for i in range(5)}, **{f"bn{i}": 50 for i in range(5)}},
    )
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values,
        watchlist={"a"},
        queue=[{"keyword": "old", "qualified_date": "2026-11-23"}],
        pool_state={
            "old": pool_word(),
            "new": pool_word(),
        },
        watchlist_capacity=2,
    )
    assert outcome.promoted == ["old"], "队列先进先出"
    assert outcome.queue == [{"keyword": "new", "qualified_date": days_back(6)[4]}]


def test_watchlist_word_retires_after_blank_days() -> None:
    blank_days = days_back(30)
    entries = [("cold", d, 1, f"b{i}", 50) for i, d in enumerate(blank_days)]
    rows = with_anchor(make_rows(entries), {f"b{i}": 50 for i in range(30)})
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values,
        watchlist={"cold"},
        queue=[],
        pool_state={"cold": {**pool_word(), "status": "watchlist"}},
    )
    assert outcome.retired == ["cold"]


def test_watchlist_word_with_volume_not_retired() -> None:
    days = days_back(30)
    values = [1] * 29 + [9]  # 末日有量
    entries = [("warm", d, v, f"b{i}", 50) for i, (d, v) in enumerate(zip(days, values))]
    rows = with_anchor(make_rows(entries), {f"b{i}": 50 for i in range(30)})
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values,
        watchlist={"warm"},
        queue=[],
        pool_state={"warm": {**pool_word(), "status": "watchlist"}},
    )
    assert outcome.retired == []


def test_watchlist_word_partially_observed_not_retired() -> None:
    entries = [("sparse", d, 1, f"b{i}", 50) for i, d in enumerate(days_back(10))]
    rows = with_anchor(make_rows(entries), {f"b{i}": 50 for i in range(10)})
    daily_values = build_daily_values(rows, anchor="weather", anchor_floor=10)
    outcome = evaluate_small(
        daily_values,
        watchlist={"sparse"},
        queue=[],
        pool_state={"sparse": {**pool_word(), "status": "watchlist"}},
    )
    assert outcome.retired == [], "观测日不足 retire_blank_days SHALL 不退役"
