"""kradar CLI：watch add / list（5.4）+ recompute（6.4）；run 于 7.1 接入。"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .aggregate import aggregate_daily, aggregate_month
from .config import Config
from .pool import normalize_keyword
from .states import (
    load_blocklist,
    load_pool_state,
    load_watchlist,
    save_pool_state,
    save_watchlist,
)
from .store import read_jsonl, read_manifest, write_csv

DEFAULT_BLOCKLIST = Path(__file__).resolve().parent.parent / "config" / "blocklist.txt"
STATUS_CHOICES = ("pool", "watchlist", "dormant", "retired")


def _resolve_blocklist(explicit: str) -> Path:
    """双路径解析（评审 H2）：显式 > CWD 相对 > 包同级；均不存在时返回 CWD 路径并告警。"""
    if explicit:
        return Path(explicit)
    candidates = [Path.cwd() / "config" / "blocklist.txt", DEFAULT_BLOCKLIST]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    print(
        f"WARNING: blocklist 不存在（{candidates[0]} 与 {candidates[1]} 均无）——"
        "品牌词红线失效，入池将不过滤",
        file=sys.stderr,
    )
    return candidates[0]


def _cmd_watch_add(args: argparse.Namespace, data_dir: Path) -> int:
    keyword = normalize_keyword(args.keyword)
    blocklist_path = _resolve_blocklist(args.blocklist)
    if keyword in load_blocklist(blocklist_path):
        print(f"rejected (blocklist): {keyword}", file=sys.stderr)
        return 1
    today = args.date or datetime.now(UTC).date().isoformat()
    state = load_pool_state(data_dir)
    watch = load_watchlist(data_dir)
    word = dict(
        state.get(keyword)
        or {"first_seen": today, "last_seen": today, "sources": ["manual"]}
    )
    word["status"] = "watchlist"
    word["last_seen"] = today
    state[keyword] = word
    watch.setdefault("words", {}).setdefault(keyword, {"promoted_on": today})
    save_pool_state(data_dir, state)
    save_watchlist(data_dir, watch)
    print(f"watchlist + {keyword}")
    return 0


def _cmd_watch_list(args: argparse.Namespace, data_dir: Path) -> int:
    state = load_pool_state(data_dir)
    for keyword in sorted(state):
        status = str(state[keyword].get("status", "pool"))
        if args.status and status != args.status:
            continue
        print(f"{keyword}\t{status}\t{state[keyword].get('last_seen', '')}")
    return 0


def _cmd_run(args: argparse.Namespace, data_dir: Path) -> int:
    """run 三连（任务 7.1）。trending/related 接线在任务 5.6（依赖网络验证）。"""
    import json as _json

    from .channels.google import PytrendsChannel
    from .pipeline import run_pipeline

    cfg = Config()
    # run_date = 运行日本身（data_date 天然 T-1）——与测试/recompute 归因一致（评审 H1）
    run_date = args.date or datetime.now(UTC).date().isoformat()
    channel = PytrendsChannel(window=cfg.window, geo=cfg.geo)
    summary = run_pipeline(
        data_dir,
        run_date,
        channel=channel,
        config=cfg,
        related_fetcher=channel.fetch_related,  # 周扫由 pipeline 控节奏（5.6）
        force=args.force,
    )
    print(_json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _failed_batch_ids(data_dir: Path, run_date: str) -> set[str]:
    """从 manifest 重建失败批列表：planned 序列号 − done。"""
    manifest = read_manifest(data_dir, run_date)
    if not manifest or not manifest.get("batches_planned"):
        return set()
    planned = {
        f"{manifest['date']}-{seq:03d}" for seq in range(1, int(manifest["batches_planned"]) + 1)
    }
    return planned - set(manifest.get("done_batches", []))


def _cmd_recompute(args: argparse.Namespace, data_dir: Path) -> int:
    """从 raw 全量重建当月 daily/monthly 派生文件（spec：汇总可重算）。"""
    cfg = Config()
    month = args.month
    raw = read_jsonl(data_dir / "raw" / f"{month}.jsonl")
    if not raw:
        print(f"no raw data for {month}", file=sys.stderr)
        return 1
    data_dates = sorted({str(row["date"]) for row in raw})
    for data_date in data_dates:
        run_date = (date.fromisoformat(data_date) + timedelta(days=1)).isoformat()
        day = aggregate_daily(
            raw,
            anchor=cfg.anchor,
            anchor_floor=cfg.anchor_floor,
            volume_threshold=cfg.volume_threshold,
            data_date=data_date,
            failed_batch_ids=_failed_batch_ids(data_dir, run_date),
        )
        write_csv(data_dir / "daily" / f"daily-{data_date}.csv", day["header"], day["rows"])
    month_table = aggregate_month(
        raw,
        anchor=cfg.anchor,
        anchor_floor=cfg.anchor_floor,
        volume_threshold=cfg.volume_threshold,
        month=month,
    )
    write_csv(
        data_dir / "monthly" / f"ranking-{month}.csv",
        month_table["header"],
        month_table["rows"],
    )
    # 清理孤儿派生文件（评审 L3：raw 已无对应日期数据的旧 daily）
    date_set = set(data_dates)
    for stale in (data_dir / "daily").glob(f"daily-{month}-*.csv"):
        if stale.stem.replace("daily-", "") not in date_set:
            stale.unlink()
    print(f"recomputed {len(data_dates)} daily file(s) + ranking-{month}.csv")
    return 0


def _add_common(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """公共参数挂在叶子子命令上（argparse 根参数必须在子命令之前，不符合常用习惯）。"""
    p.add_argument("--data-dir", default="data", help="数据目录（默认 ./data）")
    p.add_argument("--blocklist", default=str(DEFAULT_BLOCKLIST), help="blocklist 路径")
    return p


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kradar", description="keyword-radar 数据平面")
    sub = parser.add_subparsers(dest="command", required=True)

    watch = sub.add_parser("watch", help="人工观察清单管理")
    watch_sub = watch.add_subparsers(dest="watch_command", required=True)
    p_add = _add_common(watch_sub.add_parser("add", help="人工加词入观察清单"))
    p_add.add_argument("keyword")
    p_add.add_argument("--date", default=None, help="YYYY-MM-DD（默认今天 UTC）")
    p_list = _add_common(watch_sub.add_parser("list", help="列出词与状态"))
    p_list.add_argument("--status", default=None, choices=list(STATUS_CHOICES))

    p_recompute = _add_common(sub.add_parser("recompute", help="从 raw 重算派生文件"))
    p_recompute.add_argument("--month", required=True, help="YYYY-MM")

    p_run = _add_common(sub.add_parser("run", help="单日采集三连（collect→promote→aggregate）"))
    p_run.add_argument("--date", default=None, help="运行日 YYYY-MM-DD（默认昨天 UTC）")
    p_run.add_argument("--force", action="store_true", help="忽略 manifest，当日全量重采")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = Path(args.data_dir)
    if args.command == "watch" and args.watch_command == "add":
        return _cmd_watch_add(args, data_dir)
    if args.command == "watch" and args.watch_command == "list":
        return _cmd_watch_list(args, data_dir)
    if args.command == "recompute":
        return _cmd_recompute(args, data_dir)
    if args.command == "run":
        return _cmd_run(args, data_dir)
    return 2
