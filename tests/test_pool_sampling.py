"""TDD RED: 轮转采样与休眠规则（任务 5.2）。

spec 依据：pool-discovery「候选池轮转采样与休眠」——
last_seen 升序轮转、每日预算、连续 K 次无量 → dormant、热搜复活恢复采样。
"""

from kradar.pool import (
    STATUS_DORMANT,
    STATUS_POOL,
    apply_dormancy,
    ingest_trending,
    select_candidates,
)

DATE = "2026-11-26"


def make_word(last_seen: str, status: str = STATUS_POOL) -> dict:
    return {"first_seen": "2026-11-01", "last_seen": last_seen, "sources": ["trending"], "status": status}


def test_select_candidates_orders_by_last_seen_ascending() -> None:
    state = {
        "late": make_word("2026-11-20"),
        "early": make_word("2026-11-05"),
        "mid": make_word("2026-11-10"),
    }
    picked = select_candidates(state, budget=2)
    assert picked == ["early", "mid"], "久未观测的 SHALL 优先"


def test_select_candidates_excludes_non_pool_words() -> None:
    state = {
        "watched": make_word("2026-11-01", status="watchlist"),
        "sleeping": make_word("2026-11-02", status=STATUS_DORMANT),
        "retired": make_word("2026-11-03", status="retired"),
        "active": make_word("2026-11-04"),
    }
    assert select_candidates(state, budget=10) == ["active"]


def test_select_candidates_respects_budget() -> None:
    state = {f"kw{i}": make_word(f"2026-11-{i + 1:02d}") for i in range(5)}
    assert len(select_candidates(state, budget=2)) == 2


def test_dormancy_after_consecutive_low_observations() -> None:
    state = {"a": make_word("2026-11-01")}
    s1 = apply_dormancy(state, {"a": 0}, threshold=2, strikes_limit=3)
    assert s1["a"]["dormant_strikes"] == 1
    assert s1["a"]["status"] == STATUS_POOL
    s2 = apply_dormancy(s1, {"a": 1}, threshold=2, strikes_limit=3)
    s3 = apply_dormancy(s2, {"a": 0}, threshold=2, strikes_limit=3)
    assert s3["a"]["status"] == STATUS_DORMANT, "连续 3 次无量 SHALL 休眠"


def test_volume_observation_resets_strikes() -> None:
    state = {"a": {**make_word("2026-11-01"), "dormant_strikes": 2}}
    new_state = apply_dormancy(state, {"a": 5}, threshold=2, strikes_limit=3)
    assert new_state["a"]["dormant_strikes"] == 0
    assert new_state["a"]["status"] == STATUS_POOL


def test_dormancy_ignores_unobserved_and_foreign_words() -> None:
    state = {
        "a": make_word("2026-11-01"),
        "not_sampled": make_word("2026-11-02"),
        "watched": make_word("2026-11-03", status="watchlist"),
    }
    new_state = apply_dormancy(state, {"a": 0}, threshold=2, strikes_limit=3)
    assert "dormant_strikes" not in new_state["not_sampled"], "未观测词 SHALL 不受影响"
    assert "dormant_strikes" not in new_state["watched"]


def test_dormant_word_reactivated_by_trending() -> None:
    state = {
        "x": {
            **make_word("2026-10-01", status=STATUS_DORMANT),
            "dormant_strikes": 3,
        }
    }
    new_state, _ = ingest_trending(state, ["X"], DATE, capacity=3000)
    assert new_state["x"]["status"] == STATUS_POOL, "热搜复活 SHALL 恢复轮转"
    assert new_state["x"]["dormant_strikes"] == 0
    assert new_state["x"]["last_seen"] == DATE
