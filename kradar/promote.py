"""晋升/退役决策（任务 5.3）：纯函数。

输入：raw 派生的有效日值 + 池/清单状态；输出：晋升/排队/退役决策。
排队按"达标时间"（第 N 个有量日）排序，容量有空位时先进先出晋升。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from .config import Config
from .pool import STATUS_POOL


@dataclasses.dataclass(frozen=True)
class PromotionOutcome:
    promoted: list[str]
    queue: list[dict[str, str]]
    retired: list[str]


def build_observations(
    rows: Iterable[Mapping[str, object]], *, anchor: str, anchor_floor: int
) -> dict[str, dict[str, tuple[int, str]]]:
    """raw 行 → {词: {date: (value, batch_id)}}。

    锚值护栏（spec：demand-aggregation）：批内锚指数低于下限 → 该批行剔除；
    锚词行不入表；同一日期多次观测取最大值（防御性）。
    """
    anchor_by_batch = {
        str(row["batch_id"]): int(row["value"])  # type: ignore[arg-type]
        for row in rows
        if row["keyword"] == anchor
    }
    observations: dict[str, dict[str, tuple[int, str]]] = {}
    for row in rows:
        keyword = str(row["keyword"])
        if keyword == anchor:
            continue
        anchor_value = anchor_by_batch.get(str(row["batch_id"]))
        if anchor_value is None or anchor_value < anchor_floor:
            continue
        per_date = observations.setdefault(keyword, {})
        day = str(row["date"])
        value = int(row["value"])  # type: ignore[arg-type]
        current = per_date.get(day)
        if current is None or value > current[0]:
            per_date[day] = (value, str(row["batch_id"]))
    return observations


def build_daily_values(
    rows: Iterable[Mapping[str, object]], *, anchor: str, anchor_floor: int
) -> dict[str, dict[str, int]]:
    """{词: {date: value}}——build_observations 的纯值视图（晋升规则用）。"""
    observations = build_observations(rows, anchor=anchor, anchor_floor=anchor_floor)
    return {
        keyword: {day: value for day, (value, _batch_id) in per_date.items()}
        for keyword, per_date in observations.items()
    }


def evaluate(
    pool_state: Mapping[str, Mapping[str, object]],
    daily_values: Mapping[str, Mapping[str, int]],
    watchlist_words: set[str],
    existing_queue: Iterable[Mapping[str, str]],
    *,
    config: Config,
    window_end: str,
) -> PromotionOutcome:
    end = date.fromisoformat(window_end)
    start = end - timedelta(days=config.promotion_window_days - 1)

    def in_window(day: str) -> bool:
        return start <= date.fromisoformat(day) <= end

    def word_status(keyword: str) -> str:
        return str(pool_state.get(keyword, {}).get("status", STATUS_POOL))

    # 池词窗口内的有量日（升序）
    volume_days: dict[str, list[str]] = {}
    for keyword, values in daily_values.items():
        if keyword in watchlist_words or word_status(keyword) != STATUS_POOL:
            continue
        volume_days[keyword] = sorted(
            day
            for day, value in values.items()
            if in_window(day) and value >= config.volume_threshold
        )

    # 新达标词：qualified_date = 第 min_days 个有量日
    merged: set[tuple[str, str]] = {
        (days[config.promotion_min_days - 1], keyword)
        for keyword, days in volume_days.items()
        if len(days) >= config.promotion_min_days
    }
    # 既有队列条目（词须仍是 pool；保留原达标时间）
    for entry in existing_queue:
        keyword = entry["keyword"]
        if keyword not in watchlist_words and word_status(keyword) == STATUS_POOL:
            merged.add((entry["qualified_date"], keyword))

    promoted: list[str] = []
    queue_left: list[dict[str, str]] = []
    taken: set[str] = set()
    capacity = config.watchlist_capacity - len(watchlist_words)
    for qualified_date, keyword in sorted(merged):
        if keyword in taken:
            continue
        if len(promoted) < capacity:
            promoted.append(keyword)
            taken.add(keyword)
        else:
            queue_left.append({"keyword": keyword, "qualified_date": qualified_date})

    # 退役：观察词窗口内观测日 ≥ retire_blank_days 且无一天有量
    retired: list[str] = []
    for keyword in sorted(watchlist_words):
        values = {
            day: value
            for day, value in daily_values.get(keyword, {}).items()
            if in_window(day)
        }
        volume = sum(1 for value in values.values() if value >= config.volume_threshold)
        if len(values) >= config.retire_blank_days and volume == 0:
            retired.append(keyword)

    return PromotionOutcome(promoted=promoted, queue=queue_left, retired=retired)
