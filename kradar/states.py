"""控制状态文件 IO（任务 5.4）：candidates.jsonl / watchlist.json / blocklist。

candidates.jsonl 与 watchlist.json 是"控制状态 + 审阅工件"（design.md D9），
由 CLI 确定性重写——git diff 可见晋升/退役动作。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .pool import PoolState, normalize_keyword
from .store import read_jsonl, write_jsonl

CANDIDATES_FILE = Path("pool") / "candidates.jsonl"
WATCHLIST_FILE = Path("watchlist.json")


def save_pool_state(data_dir: Path, state: PoolState) -> None:
    rows = [{"keyword": keyword, **dict(word)} for keyword, word in sorted(state.items())]
    write_jsonl(data_dir / CANDIDATES_FILE, rows)


def load_pool_state(data_dir: Path) -> PoolState:
    rows = read_jsonl(data_dir / CANDIDATES_FILE)
    state: PoolState = {}
    for row in rows:
        keyword = str(row.pop("keyword"))
        state[keyword] = row
    return state


def save_watchlist(data_dir: Path, watch: Mapping[str, Any]) -> None:
    path = data_dir / WATCHLIST_FILE
    path.write_text(
        json.dumps(watch, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def load_watchlist(data_dir: Path) -> dict[str, Any]:
    path = data_dir / WATCHLIST_FILE
    if not path.exists():
        return {"words": {}, "queue": []}
    return json.loads(path.read_text(encoding="utf-8"))


def load_blocklist(path: Path) -> frozenset[str]:
    """blocklist：# 注释、空行跳过、逐条归一化。"""
    if not path.exists():
        return frozenset()
    entries: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            entries.append(normalize_keyword(line))
    return frozenset(entries)
