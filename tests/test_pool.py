"""TDD RED: 池子纯函数——归一化 / 入池 / 去重 / blocklist（任务 5.1）。

spec 依据：pool-discovery「关键词归一化规则」「热搜榜采集入池」「related queries 扩展」
「池子状态流转与容量控制」。
"""

import dataclasses

from kradar.pool import IngestResult, ingest_related, ingest_trending, normalize_keyword

DATE = "2026-11-26"


def test_normalize_merges_case_and_whitespace() -> None:
    assert normalize_keyword("Wordle Game") == normalize_keyword("wordle  game")
    assert normalize_keyword("  Pokémon   TCG ") == "pokémon tcg"
    assert normalize_keyword("UPPER") == "upper"


def test_ingest_trending_new_entries() -> None:
    state, result = ingest_trending({}, ["Wordle Game", "Connections"], DATE, capacity=3000)
    assert "wordle game" in state and "connections" in state
    w = state["wordle game"]
    assert w["first_seen"] == DATE
    assert w["last_seen"] == DATE
    assert w["sources"] == ["trending"]
    assert sorted(result.added) == ["connections", "wordle game"]
    assert result == IngestResult(
        added=sorted(result.added), updated=[], rejected_blocklist=[], rejected_capacity=[]
    )


def test_ingest_existing_updates_last_seen_only() -> None:
    state = {
        "wordle game": {
            "first_seen": "2026-11-01",
            "last_seen": "2026-11-01",
            "sources": ["trending"],
        }
    }
    new_state, result = ingest_trending(state, ["Wordle  Game"], DATE, capacity=3000)
    w = new_state["wordle game"]
    assert w["first_seen"] == "2026-11-01", "first_seen SHALL 不变"
    assert w["last_seen"] == DATE
    assert w["sources"] == ["trending"], "同源重复 SHALL 不重复累积"
    assert result.updated == ["wordle game"]
    assert result.added == []


def test_ingest_never_mutates_input_state() -> None:
    state = {
        "wordle game": {
            "first_seen": "2026-11-01",
            "last_seen": "2026-11-01",
            "sources": ["trending"],
        }
    }
    snapshot = dataclasses.replace(
        IngestResult(added=[], updated=[], rejected_blocklist=[], rejected_capacity=[])
    )
    del snapshot
    import copy

    frozen = copy.deepcopy(state)
    ingest_trending(state, ["wordle game", "fresh"], DATE, capacity=3000)
    assert state == frozen, "入池 SHALL 返回新状态，不改原状态（不可变规则）"


def test_blocklist_rejects_brand_words() -> None:
    state, result = ingest_trending(
        {}, ["Netflix", "wordle"], DATE, capacity=3000, blocklist=frozenset({"netflix"})
    )
    assert "netflix" not in state
    assert "wordle" in state
    assert result.rejected_blocklist == ["netflix"]


def test_capacity_rejects_new_words_when_full() -> None:
    full = {
        f"kw{i}": {"first_seen": DATE, "last_seen": DATE, "sources": ["trending"]}
        for i in range(3)
    }
    new_state, result = ingest_trending(full, ["new1", "new2"], DATE, capacity=3)
    assert len(new_state) == 3
    assert sorted(result.rejected_capacity) == ["new1", "new2"]
    assert result.added == []


def test_ingest_related_marks_seed_source() -> None:
    state, result = ingest_related(
        {}, "wordle", ["wordle hints", "WORDLE  ANSWER"], DATE, capacity=3000
    )
    assert state["wordle hints"]["sources"] == ["related:wordle"]
    assert "wordle answer" in state
    assert sorted(result.added) == ["wordle answer", "wordle hints"]


def test_ingest_related_accumulates_distinct_sources() -> None:
    state = {
        "wordle hints": {
            "first_seen": "2026-11-01",
            "last_seen": "2026-11-01",
            "sources": ["trending"],
        }
    }
    new_state, _ = ingest_related(state, "wordle", ["wordle hints"], DATE, capacity=3000)
    w = new_state["wordle hints"]
    assert w["sources"] == ["trending", "related:wordle"], "不同来源 SHALL 累积"
