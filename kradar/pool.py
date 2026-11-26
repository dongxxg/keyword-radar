"""候选池纯函数（任务 5.1）：归一化、入池、去重、blocklist、容量控制。

状态表示：``dict[norm_key, {first_seen, last_seen, sources}]``；
全部函数返回新状态，不修改入参（不可变规则）。
归一化规则是全工作区唯一 join key（pool-discovery spec）。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping

WordState = Mapping[str, object]  # {first_seen, last_seen, sources, status?, dormant_strikes?}
PoolState = dict[str, WordState]

STATUS_POOL = "pool"
STATUS_WATCHLIST = "watchlist"
STATUS_DORMANT = "dormant"
STATUS_RETIRED = "retired"


@dataclasses.dataclass(frozen=True)
class IngestResult:
    added: list[str]
    updated: list[str]
    rejected_blocklist: list[str]
    rejected_capacity: list[str]


def normalize_keyword(raw: str) -> str:
    """唯一 join key：小写化、去首尾空白、连续空白折叠为单空格。"""
    return " ".join(raw.split()).lower()


def ingest(
    state: PoolState,
    entries: Iterable[str],
    date: str,
    *,
    source: str,
    capacity: int,
    blocklist: frozenset[str] = frozenset(),
) -> tuple[PoolState, IngestResult]:
    """词条入池：新词记录 first_seen，旧词只更新 last_seen 与来源。"""
    result = IngestResult([], [], [], [])
    new_state: PoolState = dict(state)
    for raw in sorted({normalize_keyword(entry) for entry in entries if entry.strip()}):
        if raw in blocklist:
            result.rejected_blocklist.append(raw)
            continue
        if raw in new_state:
            word = dict(new_state[raw])
            word["last_seen"] = date
            sources: list[str] = list(word.get("sources", []))  # type: ignore[arg-type]
            if source not in sources:
                sources.append(source)
            word["sources"] = sources
            if word.get("status") == STATUS_DORMANT:
                # dormant 词重新出现在热搜榜/related queries → 复活恢复轮转
                word["status"] = STATUS_POOL
                word["dormant_strikes"] = 0
            new_state[raw] = word
            result.updated.append(raw)
        elif _live_count(new_state) < capacity:
            new_state[raw] = {
                "first_seen": date,
                "last_seen": date,
                "sources": [source],
            }
            result.added.append(raw)
        else:
            result.rejected_capacity.append(raw)
    return new_state, result


def ingest_trending(
    state: PoolState,
    entries: Iterable[str],
    date: str,
    *,
    capacity: int,
    blocklist: frozenset[str] = frozenset(),
) -> tuple[PoolState, IngestResult]:
    return ingest(state, entries, date, source="trending", capacity=capacity, blocklist=blocklist)


def ingest_related(
    state: PoolState,
    seed_keyword: str,
    entries: Iterable[str],
    date: str,
    *,
    capacity: int,
    blocklist: frozenset[str] = frozenset(),
) -> tuple[PoolState, IngestResult]:
    seed = normalize_keyword(seed_keyword)
    return ingest(
        state, entries, date, source=f"related:{seed}", capacity=capacity, blocklist=blocklist
    )


def _live_count(state: PoolState) -> int:
    """容量计数：retired 词不占用池容量（评审 M5——死词永久滞留不阻断新词）。"""
    return sum(
        1 for word in state.values() if word.get("status", STATUS_POOL) != STATUS_RETIRED
    )


def select_candidates(state: PoolState, budget: int) -> list[str]:
    """池中词按 last_seen 升序轮转采样（久未观测优先），预算截断。

    仅 status=pool（或缺省，兼容旧状态）参与；watchlist 全量采集不在此列。
    """
    candidates = [
        (str(word.get("last_seen", "")), keyword)
        for keyword, word in state.items()
        if word.get("status", STATUS_POOL) == STATUS_POOL
    ]
    candidates.sort()
    return [keyword for _, keyword in candidates[:budget]]


def apply_dormancy(
    state: PoolState,
    observations: Mapping[str, int],
    *,
    threshold: int,
    strikes_limit: int,
) -> PoolState:
    """根据当日观测更新休眠计数：低于阈值 +1（达上限 → dormant），达标清零。

    只触碰本轮实际观测且 status=pool 的词；未观测词不受影响。
    """
    new_state: PoolState = dict(state)
    for keyword, value in observations.items():
        word = new_state.get(keyword)
        if word is None or word.get("status", STATUS_POOL) != STATUS_POOL:
            continue
        updated = dict(word)
        strikes = int(updated.get("dormant_strikes", 0))
        if value >= threshold:
            strikes = 0
        else:
            strikes += 1
            if strikes >= strikes_limit:
                updated["status"] = STATUS_DORMANT
        updated["dormant_strikes"] = strikes
        new_state[keyword] = updated
    return new_state
