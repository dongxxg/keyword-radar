"""聚合纯函数（任务 6.1~6.3）：raw → 日榜 / 月榜 CSV 行。

确定性硬前提（spec：重算字节一致）：排序稳定、浮点 round(…, 6)、日期升序遍历。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .promote import build_observations

DAILY_HEADER = [
    "keyword", "index", "ratio_to_anchor", "rank", "present", "degraded", "missing_batches",
]
MONTHLY_HEADER = [
    "keyword", "days_present", "observed_days", "presence_rate", "mean_ratio",
    "first_ratio", "last_ratio", "trend_direction", "persistence_score", "rank",
]
TREND_RISING_FACTOR = 1.2
TREND_DECLINING_FACTOR = 0.8
RATIO_DIGITS = 6


def aggregate_daily(
    rows: Iterable[Mapping[str, Any]],
    *,
    anchor: str,
    anchor_floor: int,
    volume_threshold: int,
    data_date: str,
    failed_batch_ids: frozenset[str] | set[str] = frozenset(),
) -> dict[str, Any]:
    """日榜：目标数据日每词一行（指数/排名/有量标记），携带 degraded 标记。"""
    anchor_by_batch = {
        str(row["batch_id"]): int(row["value"])  # type: ignore[arg-type]
        for row in rows
        if row["keyword"] == anchor
    }
    observations = build_observations(rows, anchor=anchor, anchor_floor=anchor_floor)
    best: dict[str, tuple[int, str]] = {}
    for keyword, per_date in observations.items():
        if data_date in per_date:
            best[keyword] = per_date[data_date]
    ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
    missing = "|".join(sorted(failed_batch_ids))
    out: list[dict[str, Any]] = []
    for rank, (keyword, (value, batch_id)) in enumerate(ranked, 1):
        out.append(
            {
                "keyword": keyword,
                "index": value,
                "ratio_to_anchor": round(value / anchor_by_batch[batch_id], RATIO_DIGITS),
                "rank": rank,
                "present": value >= volume_threshold,
                "degraded": bool(failed_batch_ids),
                "missing_batches": missing,
            }
        )
    return {"header": DAILY_HEADER, "rows": out}


def aggregate_month(
    rows: Iterable[Mapping[str, Any]],
    *,
    anchor: str,
    anchor_floor: int,
    volume_threshold: int,
    month: str,
) -> dict[str, Any]:
    """月榜：持续性排名表（design.md D8）——days_present 主键、score 次键。"""
    anchor_by_batch = {
        str(row["batch_id"]): int(row["value"])  # type: ignore[arg-type]
        for row in rows
        if row["keyword"] == anchor
    }
    month_rows = [row for row in rows if str(row["date"]).startswith(month)]
    observations = build_observations(month_rows, anchor=anchor, anchor_floor=anchor_floor)
    stats: list[dict[str, Any]] = []
    for keyword in sorted(observations):
        per_date = observations[keyword]
        dates = sorted(per_date)
        values = [per_date[day][0] for day in dates]
        ratios = [
            round(per_date[day][0] / anchor_by_batch[per_date[day][1]], RATIO_DIGITS)
            for day in dates
        ]
        days_present = sum(1 for value in values if value >= volume_threshold)
        observed = len(dates)
        mean_ratio = round(sum(ratios) / observed, RATIO_DIGITS)
        first_ratio, last_ratio = ratios[0], ratios[-1]
        if last_ratio > first_ratio * TREND_RISING_FACTOR:
            trend = "rising"
        elif last_ratio < first_ratio * TREND_DECLINING_FACTOR:
            trend = "declining"
        else:
            trend = "flat"
        stats.append(
            {
                "keyword": keyword,
                "days_present": days_present,
                "observed_days": observed,
                "presence_rate": round(days_present / observed, RATIO_DIGITS),
                "mean_ratio": mean_ratio,
                "first_ratio": first_ratio,
                "last_ratio": last_ratio,
                "trend_direction": trend,
                "persistence_score": round(days_present * mean_ratio, RATIO_DIGITS),
            }
        )
    stats.sort(key=lambda s: (-s["days_present"], -s["persistence_score"], s["keyword"]))
    rows_out = [{**stat, "rank": rank} for rank, stat in enumerate(stats, 1)]
    return {"header": MONTHLY_HEADER, "rows": rows_out}
