"""TDD RED: 控制状态文件 IO 与 watch add/list（任务 5.4）。

candidates.jsonl / watchlist.json 是"控制状态 + 审阅工件"（design.md D9）；
由 CLI 确定性重写，git diff 可见晋升动作。
"""

from pathlib import Path

from kradar.cli import main
from kradar.states import (
    load_blocklist,
    load_pool_state,
    load_watchlist,
    save_pool_state,
    save_watchlist,
)


def test_pool_state_roundtrip(tmp_path: Path) -> None:
    state = {
        "wordle": {
            "first_seen": "2026-11-01",
            "last_seen": "2026-11-26",
            "sources": ["trending", "related:wordle"],
            "status": "pool",
        },
        "pokémon tcg": {
            "first_seen": "2026-11-02",
            "last_seen": "2026-11-25",
            "sources": ["trending"],
            "status": "dormant",
            "dormant_strikes": 3,
        },
    }
    save_pool_state(tmp_path, state)
    assert load_pool_state(tmp_path) == state, "非 ASCII 关键词 SHALL 完整往返"


def test_watchlist_roundtrip(tmp_path: Path) -> None:
    watch = {
        "words": {"good word": {"promoted_on": "2026-11-20"}},
        "queue": [{"keyword": "queued", "qualified_date": "2026-11-25"}],
    }
    save_watchlist(tmp_path, watch)
    assert load_watchlist(tmp_path) == watch


def test_load_empty_defaults(tmp_path: Path) -> None:
    assert load_pool_state(tmp_path) == {}
    assert load_watchlist(tmp_path) == {"words": {}, "queue": []}


def test_load_blocklist_normalizes(tmp_path: Path) -> None:
    path = tmp_path / "blocklist.txt"
    path.write_text("# comment\nNetflix\n  taylor swift  \n\n", encoding="utf-8")
    assert load_blocklist(path) == frozenset({"netflix", "taylor swift"})


def test_cli_watch_add_then_list(tmp_path: Path) -> None:
    code_add = main(
        ["watch", "add", "Wordle Game", "--date", "2026-11-26", "--data-dir", str(tmp_path)],
    )
    assert code_add == 0
    state = load_pool_state(tmp_path)
    assert state["wordle game"]["status"] == "watchlist"
    watch = load_watchlist(tmp_path)
    assert watch["words"]["wordle game"] == {"promoted_on": "2026-11-26"}

    # 幂等：重复 add 不报错、不重复
    assert main(["watch", "add", "wordle game", "--date", "2026-11-27",
                 "--data-dir", str(tmp_path)]) == 0
    assert list(load_watchlist(tmp_path)["words"]) == ["wordle game"]


def test_cli_watch_add_rejects_blocklist(tmp_path: Path) -> None:
    (tmp_path / "blocklist.txt").write_text("netflix\n", encoding="utf-8")
    code = main([
        "watch", "add", "Netflix", "--date", "2026-11-26",
        "--data-dir", str(tmp_path), "--blocklist", str(tmp_path / "blocklist.txt"),
    ])
    assert code == 1, "blocklist 词 SHALL 拒绝并返回非零"
    assert "netflix" not in load_pool_state(tmp_path)


def test_cli_watch_list_filters_by_status(tmp_path: Path) -> None:
    save_pool_state(tmp_path, {
        "a": {"first_seen": "d", "last_seen": "d", "sources": [], "status": "pool"},
        "b": {"first_seen": "d", "last_seen": "d", "sources": [], "status": "watchlist"},
        "c": {"first_seen": "d", "last_seen": "d", "sources": [], "status": "dormant"},
    })
    code = main(["watch", "list", "--status", "watchlist", "--data-dir", str(tmp_path)])
    assert code == 0
