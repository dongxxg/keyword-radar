"""采集流水线：组批 / T-1 快照提取（纯函数）与批执行（网络，后续任务）。

本模块当前只包含可离线 TDD 的纯函数部分；
限速/退避/熔断/幂等（任务 4.2~4.4）在 Channel 接线时补齐。
"""

from __future__ import annotations

import dataclasses
from typing import Any

SOURCE_GOOGLE_TRENDS = "google_trends"
METRIC_TRENDS_INDEX = "trends_index"
BATCH_SIZE = 4  # 每批 ≤4 候选 + 1 锚词（Trends 单次查询上限 5 词）


@dataclasses.dataclass(frozen=True)
class Batch:
    """一个采集批：≤4 候选词 + 锚词，确定性 batch_id。"""

    batch_id: str
    keywords: tuple[str, ...]


def plan_batches(
    words: list[str], anchor: str, run_date: str
) -> list[Batch]:
    """把已归一化的候选词分批（排序后切分，保证输入顺序无关的确定性）。

    候选词若与锚词相同 SHALL 剔除（锚词只以锚身份出现，避免批内重复查询）。
    """
    ordered = sorted({word for word in set(words) if word != anchor})
    batches: list[Batch] = []
    for start in range(0, len(ordered), BATCH_SIZE):
        seq = len(batches) + 1
        chunk = ordered[start : start + BATCH_SIZE]
        batches.append(
            Batch(batch_id=f"{run_date}-{seq:03d}", keywords=(*chunk, anchor))
        )
    return batches


def extract_t1(series_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """从整窗序列行中取最后一个完结日（is_partial=False）点。

    返回 {keyword, date, value}；无完结日点时返回 None（spec: 固定窗口快照语义）。
    """
    for row in reversed(series_rows):
        if not row.get("is_partial", True):
            return {
                "keyword": row["keyword"],
                "date": row["data_date"],
                "value": int(row["value"]),
            }
    return None


def snapshot_row(meta: dict[str, Any], completed: dict[str, Any]) -> dict[str, Any]:
    """把 T-1 提取点补上审计字段，形成完整 raw 行（spec: raw 快照不可变）。"""
    return {
        "keyword": completed["keyword"],
        "date": completed["date"],
        "geo": meta["geo"],
        "source": SOURCE_GOOGLE_TRENDS,
        "metric": METRIC_TRENDS_INDEX,
        "value": completed["value"],
        "batch_id": meta["batch_id"],
        "schema_version": meta["schema_version"],
        "window": meta["window"],
        "anchor": meta["anchor"],
        "collected_at": meta["collected_at"],
    }
