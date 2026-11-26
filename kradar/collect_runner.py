"""采集执行引擎（任务 4.2~4.4）：批执行、限速退避、熔断、健康日志、幂等。

幂等语义（design.md D5）：
- manifest complete → 跳过；partial → 只补采未完成批（append-only 兼容续跑）
- ``--force`` → 清除当日计划批的所有行后全量重采（不可变 = 已完结日期）
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .channels.base import Channel, ChannelError
from .collect import Batch, extract_t1, snapshot_row
from .config import Config, config_hash
from .store import append_jsonl, read_jsonl, read_manifest, write_jsonl, write_manifest

TYPE_OK = "ok"


def run_collect(
    data_dir: Path,
    batches: list[Batch],
    channel: Channel,
    config: Config,
    run_date: str,
    sleeper: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """执行一批采集，返回最终 manifest。crash-safe：成功批即时落盘。"""
    now = now_fn or (lambda: datetime.now(UTC).isoformat())
    month = run_date[:7]
    raw_path = data_dir / "raw" / f"{month}.jsonl"
    health_path = data_dir / "health" / f"{month}.jsonl"
    planned_ids = {b.batch_id for b in batches}

    manifest = read_manifest(data_dir, run_date)
    if manifest is not None and manifest.get("status") == "complete" and not force:
        return manifest

    done: set[str] = set()
    if force:
        # 只清当日计划批的行（历史日期数据不可触碰）
        kept = [r for r in read_jsonl(raw_path) if r.get("batch_id") not in planned_ids]
        write_jsonl(raw_path, kept)
    else:
        done = set(manifest.get("done_batches", [])) & planned_ids if manifest else set()

    breaker_tripped = False
    consecutive_rate_limited = 0
    executed_count = 0
    for batch in batches:
        if batch.batch_id in done or breaker_tripped:
            continue
        if executed_count > 0:
            sleeper(random.uniform(config.batch_min_delay_s, config.batch_max_delay_s))
        executed_count += 1
        collected_at = now()
        batch_started = time.monotonic()
        series, attempts, status = _execute_batch(batch, channel, config, sleeper)
        health: dict[str, Any] = {
            "ts": now(),
            "batch_id": batch.batch_id,
            "status": status,
            "attempts": attempts,
            "latency_ms": int((time.monotonic() - batch_started) * 1000),
        }
        if status == TYPE_OK:
            rows = _to_raw_rows(batch, series, config, collected_at)
            append_jsonl(raw_path, rows)
            done.add(batch.batch_id)
            consecutive_rate_limited = 0
            health["rows"] = len(rows)
        else:
            if status == "rate_limited":
                consecutive_rate_limited += 1
                if consecutive_rate_limited >= config.circuit_breaker_k:
                    breaker_tripped = True
            health["rows"] = 0
        append_jsonl(health_path, [health])
        # 每批落盘 partial manifest（崩溃检查点：次日续采不重复已成功批，评审 M1）
        write_manifest(data_dir, _manifest_snapshot(
            run_date, "partial", batches, done, breaker_tripped, config, now()
        ))

    finished = planned_ids <= done
    out_manifest = _manifest_snapshot(
        run_date, "complete" if finished else "partial",
        batches, done, breaker_tripped, config, now(),
    )
    write_manifest(data_dir, out_manifest)
    return out_manifest


def _manifest_snapshot(
    run_date: str,
    status: str,
    batches: list[Batch],
    done: set[str],
    breaker_tripped: bool,
    config: Config,
    updated_at: str,
) -> dict[str, Any]:
    planned_ids = {batch.batch_id for batch in batches}
    return {
        "date": run_date,
        "status": status,
        "batches_planned": len(batches),
        "batches_done": len(done & planned_ids),
        "done_batches": sorted(done & planned_ids),
        "breaker_tripped": breaker_tripped,
        "anchor": config.anchor,
        "schema_version": config.schema_version,
        "config_hash": config_hash(config),
        "updated_at": updated_at,
    }


def _execute_batch(
    batch: Batch,
    channel: Channel,
    config: Config,
    sleeper: Callable[[float], None],
) -> tuple[list[dict[str, Any]], int, str]:
    """单批执行：指数退避重试；返回 (整窗序列行, 尝试次数, 终态)。"""
    attempts = 0
    backoff = float(config.backoff_base_s)
    final_status = "error"
    while attempts < config.max_retries:
        attempts += 1
        try:
            series = channel.fetch_batch(list(batch.keywords), config.window, config.geo)
        except ChannelError as exc:
            final_status = exc.status.value
            if attempts < config.max_retries:
                sleeper(backoff)
                backoff *= 2
            continue
        return series, attempts, TYPE_OK
    return [], attempts, final_status


def _to_raw_rows(
    batch: Batch, series: list[dict[str, Any]], config: Config, collected_at: str
) -> list[dict[str, Any]]:
    """整窗序列 → 每词一行 T-1 快照 raw 行（含锚词行，聚合算 ratio 需要）。"""
    meta = {
        "batch_id": batch.batch_id,
        "window": config.window,
        "anchor": config.anchor,
        "geo": config.geo,
        "collected_at": collected_at,
        "schema_version": config.schema_version,
    }
    by_keyword: dict[str, list[dict[str, Any]]] = {}
    for row in series:
        by_keyword.setdefault(row["keyword"], []).append(row)
    rows: list[dict[str, Any]] = []
    for keyword in batch.keywords:
        completed = extract_t1(by_keyword.get(keyword, []))
        if completed is not None:
            rows.append(snapshot_row(meta, completed))
    return rows
