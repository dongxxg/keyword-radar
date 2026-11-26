"""TDD RED: collect 纯函数部分——组批契约与 T-1 快照提取（任务 4.1）。

- 组批：每批 ≤4 候选 + 1 锚词，锚词必在批内（spec: 批次划分与锚词桥接）
- batch_id：{date}-{seq} 确定性生成
- T-1 提取：只取最后一个 is_partial=False 的完结日点（spec: 固定窗口快照语义）
"""

from kradar.collect import extract_t1, plan_batches, snapshot_row

ANCHOR = "weather"


def test_plan_batches_chunks_with_anchor_in_every_batch() -> None:
    words = [f"word{i}" for i in range(9)]  # 9 词 → 2 满批 + 1 尾批
    batches = plan_batches(words, ANCHOR, "2026-11-26")
    assert len(batches) == 3
    assert len(batches[0].keywords) == 5
    assert len(batches[1].keywords) == 5
    for seq, batch in enumerate(batches, start=1):
        assert batch.batch_id == f"2026-11-26-{seq:03d}"
        assert 2 <= len(batch.keywords) <= 5, "每批 ≤4 候选 + 1 锚词，尾批可少"
        assert batch.keywords[-1] == ANCHOR, "锚词 SHALL 出现在每一批末位"
        assert len(batch.keywords) == len(set(batch.keywords))


def test_plan_batches_partial_last_chunk() -> None:
    batches = plan_batches(["a", "b", "c"], ANCHOR, "2026-11-26")
    assert len(batches) == 1
    assert list(batches[0].keywords) == ["a", "b", "c", ANCHOR]


def test_plan_batches_empty_words() -> None:
    assert plan_batches([], ANCHOR, "2026-11-26") == []


def test_plan_batches_is_deterministic() -> None:
    words = ["zeta", "alpha", "mu", "beta", "kappa"]
    first = plan_batches(words, ANCHOR, "2026-11-26")
    second = plan_batches(list(reversed(words)), ANCHOR, "2026-11-26")
    # 输入顺序不同 → 排序后仍同分批（确定性）
    assert [b.keywords for b in first] == [b.keywords for b in second]


def _series(keyword: str, points: list[tuple[str, int, bool]]) -> list[dict]:
    return [
        {"keyword": keyword, "data_date": d, "value": v, "is_partial": p}
        for d, v, p in points
    ]


def test_extract_t1_returns_last_completed_day() -> None:
    rows = _series(
        "wordle",
        [("2026-11-24", 10, False), ("2026-11-25", 12, False), ("2026-11-26", 9, True)],
    )
    row = extract_t1(rows)
    assert row is not None
    assert row["date"] == "2026-11-25", "SHALL 取最后一个 is_partial=False 的完结日"
    assert row["value"] == 12


def test_extract_t1_all_partial_returns_none() -> None:
    rows = _series("wordle", [("2026-11-26", 9, True)])
    assert extract_t1(rows) is None
    assert extract_t1([]) is None


def test_snapshot_row_carries_audit_fields() -> None:
    series = _series("wordle", [("2026-11-25", 12, False)])
    meta = {
        "batch_id": "2026-11-26-001",
        "window": "today 1-m",
        "anchor": ANCHOR,
        "geo": "US",
        "collected_at": "2026-11-26T12:00:00+00:00",
        "schema_version": 1,
    }
    completed = extract_t1(series)
    assert completed is not None
    row = snapshot_row(meta, completed)
    assert row["keyword"] == "wordle"
    assert row["date"] == "2026-11-25"
    assert row["value"] == 12
    assert row["batch_id"] == "2026-11-26-001"
    assert row["source"] == "google_trends"
    assert row["metric"] == "trends_index"
    for field in ("window", "anchor", "geo", "collected_at", "schema_version"):
        assert field in row, f"审计字段 {field} SHALL 存在"
