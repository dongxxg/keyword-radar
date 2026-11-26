"""run 三连流水线（任务 7.1）：collect → 入池/休眠/晋升 → 聚合。

网络边界（Channel / trending_fetcher / related_fetcher）全部参数注入，
核心编排可离线测试；真实渠道接线在 cli 的 run 子命令。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import date as date_cls
from datetime import timedelta
from pathlib import Path
from typing import Any

from .aggregate import aggregate_daily, aggregate_month
from .channels.base import Channel
from .collect import plan_batches
from .collect_runner import run_collect
from .config import Config
from .pool import (
    STATUS_RETIRED,
    STATUS_WATCHLIST,
    apply_dormancy,
    ingest_related,
    ingest_trending,
    select_candidates,
)
from .promote import build_daily_values, build_observations, evaluate
from .states import (
    load_blocklist,
    load_pool_state,
    load_watchlist,
    save_pool_state,
    save_watchlist,
)
from .store import append_jsonl, read_jsonl, write_csv

META_FILE = Path("pool") / "meta.json"


def _load_meta(data_dir: Path) -> dict[str, Any]:
    path = data_dir / META_FILE
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_meta(data_dir: Path, meta: Mapping[str, Any]) -> None:
    path = data_dir / META_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(meta, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def run_pipeline(
    data_dir: Path,
    run_date: str,
    *,
    channel: Channel,
    config: Config,
    sleeper: Callable[[float], None] = lambda _s: None,
    trending_fetcher: Callable[[], list[str]] | None = None,
    related_fetcher: Callable[[list[str]], dict[str, list[str]]] | None = None,
    force: bool = False,
    blocklist_path: Path | None = None,
) -> dict[str, Any]:
    """单日全流程；返回摘要（manifest 状态、晋升/退役/排队数）。"""
    data_date = (date_cls.fromisoformat(run_date) - timedelta(days=1)).isoformat()
    blocklist = load_blocklist(blocklist_path) if blocklist_path else frozenset()
    state = load_pool_state(data_dir)
    watch = load_watchlist(data_dir)

    # 1) 热搜榜入池
    if trending_fetcher is not None:
        try:
            entries = trending_fetcher()
        except Exception:  # noqa: BLE001 —— 抓取失败不得中断当日流程
            entries = []
        if entries:
            state, _ = ingest_trending(
                state, entries, run_date, capacity=config.pool_capacity, blocklist=blocklist
            )

    # 2) related queries 周扫（独立排程，不占批预算）
    meta = _load_meta(data_dir)
    last_related = meta.get("last_related_run")
    related_due = last_related is None or (
        date_cls.fromisoformat(run_date) - date_cls.fromisoformat(str(last_related))
    ).days >= config.related_interval_days
    if related_fetcher is not None and related_due:
        seeds = [
            keyword
            for keyword, word in state.items()
            if word.get("status") == STATUS_WATCHLIST
        ]
        related_ok = False
        try:
            related_map = related_fetcher(seeds)
            related_ok = True
        except Exception as exc:  # noqa: BLE001 —— 失败可见：进健康日志，不吞掉
            append_jsonl(
                data_dir / "health" / f"{run_date[:7]}.jsonl",
                [{"ts": run_date, "channel": "google_trends", "status": "related_failed",
                  "batch_id": "-", "attempts": 0, "detail": str(exc)[:200]}],
            )
        if related_ok:
            for seed, related_entries in sorted(related_map.items()):
                # fetch_related 返回 {kind: [query]}；展平为去重词表（勿把 dict keys 当词——E2E 教训）
                entries = (
                    sorted({q for queries in related_entries.values() for q in queries})
                    if isinstance(related_entries, dict)
                    else related_entries
                )
                state, _ = ingest_related(
                    state, seed, entries, run_date,
                    capacity=config.pool_capacity, blocklist=blocklist,
                )
            # 只有成功的周扫才消耗本周名额；失败次日自动重试
            meta["last_related_run"] = run_date
            _save_meta(data_dir, meta)

    # 3) 组批：watchlist 全量 + pool 预算采样
    watchlist_words = set(watch.get("words", {}))
    sample = select_candidates(state, config.pool_daily_budget)
    words = sorted(watchlist_words | set(sample))
    batches = plan_batches(words, config.anchor, run_date)

    # 4) 采集；不可用渠道（stub）前置短路——不调用、不写 manifest（评审 M4）
    if channel.available:
        manifest = run_collect(
            data_dir, batches, channel, config, run_date, sleeper=sleeper, force=force
        )
    else:
        manifest = None
        append_jsonl(
            data_dir / "health" / f"{run_date[:7]}.jsonl",
            [{"ts": run_date, "channel": channel.name, "status": "unsupported",
              "batch_id": "-", "attempts": 0}],
        )

    # 5) 读 raw：run 月份文件（今日数据落此处）+ data 月份 + 其上月（评审/Tester：跨月窗口不截断）
    month = data_date[:7]
    prev_month = (date_cls.fromisoformat(month + "-01") - timedelta(days=1)).strftime("%Y-%m")
    months_to_read = sorted({run_date[:7], month, prev_month})
    raw_rows: list[dict[str, Any]] = []
    for raw_month in months_to_read:
        raw_rows.extend(read_jsonl(data_dir / "raw" / f"{raw_month}.jsonl"))

    # 休眠计数：本轮采样词的当日观测——走锚值护栏观测（与 promote/aggregate 同口径，评审 M6）
    observations = build_observations(
        raw_rows, anchor=config.anchor, anchor_floor=config.anchor_floor
    )
    sample_set = set(sample)
    today_values = {
        keyword: observations[keyword][data_date][0]
        for keyword in sample_set
        if keyword in observations and data_date in observations[keyword]
    }
    state = apply_dormancy(
        state, today_values,
        threshold=config.volume_threshold, strikes_limit=config.dormant_strikes,
    )

    # 6) 晋升/退役（跨月 raw 评估尾随窗口）
    daily_values = build_daily_values(
        raw_rows, anchor=config.anchor, anchor_floor=config.anchor_floor
    )
    outcome = evaluate(
        state, daily_values, watchlist_words, watch.get("queue", []),
        config=config, window_end=data_date,
    )
    for keyword in outcome.promoted:
        word = dict(state.get(keyword, {}))
        word["status"] = STATUS_WATCHLIST
        state[keyword] = word
        watch.setdefault("words", {}).setdefault(keyword, {"promoted_on": data_date})
    for keyword in outcome.retired:
        word = dict(state.get(keyword, {}))
        word["status"] = STATUS_RETIRED
        state[keyword] = word
        watch.get("words", {}).pop(keyword, None)
    watch["queue"] = outcome.queue

    save_pool_state(data_dir, state)
    save_watchlist(data_dir, watch)

    # 7) 聚合：日榜（含 degraded）+ 当月月榜（全量重算，始终新鲜）
    planned_n = int(manifest.get("batches_planned", 0)) if manifest is not None else 0
    planned = {f"{run_date}-{seq:03d}" for seq in range(1, planned_n + 1)}
    failed_ids = planned - set(manifest.get("done_batches", [])) if manifest is not None else set()
    day = aggregate_daily(
        raw_rows,
        anchor=config.anchor,
        anchor_floor=config.anchor_floor,
        volume_threshold=config.volume_threshold,
        data_date=data_date,
        failed_batch_ids=failed_ids,
    )
    write_csv(data_dir / "daily" / f"daily-{data_date}.csv", day["header"], day["rows"])
    month_table = aggregate_month(
        raw_rows,
        anchor=config.anchor,
        anchor_floor=config.anchor_floor,
        volume_threshold=config.volume_threshold,
        month=data_date[:7],
    )
    write_csv(
        data_dir / "monthly" / f"ranking-{data_date[:7]}.csv",
        month_table["header"],
        month_table["rows"],
    )

    return {
        "run_date": run_date,
        "data_date": data_date,
        "manifest": manifest or {"date": run_date, "status": "unavailable"},
        "promoted": outcome.promoted,
        "retired": outcome.retired,
        "queued": len(outcome.queue),
    }
