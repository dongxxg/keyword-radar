"""TDD RED: 聚合——日榜 / 月榜 / 锚护栏 / 重算确定性（任务 6.1~6.3、6.5）。

spec 依据：demand-aggregation 全部需求。
确定性硬前提（重算字节一致）：排序稳定、浮点 round(…, 6)、日期升序遍历。
"""

from pathlib import Path

from kradar.aggregate import aggregate_daily, aggregate_month
from kradar.cli import main
from kradar.store import append_jsonl


def make_rows(entries: list[tuple[str, str, int, str]]) -> list[dict]:
    """(keyword, date, value, batch_id) → raw 行；锚值由 anchor_rows 提供。"""
    return [
        {
            "keyword": kw, "date": d, "value": v, "batch_id": bid,
            "geo": "US", "source": "google_trends", "metric": "trends_index",
            "schema_version": 1, "window": "today 1-m", "anchor": "weather",
            "collected_at": "2026-11-26T12:00:00+00:00",
        }
        for kw, d, v, bid in entries
    ]


def anchor_rows(anchor_by_batch: dict[str, int], date: str) -> list[dict]:
    return [
        {
            "keyword": "weather", "date": date, "value": v, "batch_id": bid,
            "geo": "US", "source": "google_trends", "metric": "trends_index",
            "schema_version": 1, "window": "today 1-m", "anchor": "weather",
            "collected_at": "2026-11-26T12:00:00+00:00",
        }
        for bid, v in anchor_by_batch.items()
    ]


# ---------- 日榜（6.1 + 6.3） ----------

def test_daily_ranking_and_present_flag() -> None:
    rows = make_rows([
        ("alpha", "2026-11-25", 30, "b1"),
        ("beta", "2026-11-25", 5, "b1"),
        ("gamma", "2026-11-25", 1, "b1"),
    ]) + anchor_rows({"b1": 40}, "2026-11-25")
    result = aggregate_daily(
        rows, anchor="weather", anchor_floor=10, volume_threshold=2,
        data_date="2026-11-25",
    )
    by_kw = {row["keyword"]: row for row in result["rows"]}
    assert by_kw["alpha"]["rank"] == 1
    assert by_kw["beta"]["rank"] == 2
    assert by_kw["gamma"]["rank"] == 3
    assert by_kw["alpha"]["present"] is True
    assert by_kw["gamma"]["present"] is False, "指数 1 < 2 SHALL 标记无量"
    assert by_kw["beta"]["ratio_to_anchor"] == 0.125  # 5 / 40
    assert result["header"][0] == "keyword"


def test_daily_excludes_low_anchor_batch_and_wrong_date() -> None:
    rows = make_rows([
        ("alpha", "2026-11-25", 30, "bad_batch"),   # 锚值 5 < 10
        ("alpha", "2026-11-25", 8, "b1"),           # 同日另一批有效，取最大
        ("alpha", "2026-11-24", 99, "b2"),          # 非目标日
    ]) + anchor_rows({"bad_batch": 5, "b1": 40, "b2": 40}, "2026-11-25")
    result = aggregate_daily(
        rows, anchor="weather", anchor_floor=10, volume_threshold=2,
        data_date="2026-11-25",
    )
    assert [row["keyword"] for row in result["rows"]] == ["alpha"]
    assert result["rows"][0]["index"] == 8
    assert result["rows"][0]["ratio_to_anchor"] == 0.2  # 8 / 40


def test_daily_degraded_marks_missing_batches() -> None:
    rows = make_rows([("alpha", "2026-11-25", 30, "b1")]) + anchor_rows({"b1": 40}, "2026-11-25")
    result = aggregate_daily(
        rows, anchor="weather", anchor_floor=10, volume_threshold=2,
        data_date="2026-11-25", failed_batch_ids={"b9", "b8"},
    )
    row = result["rows"][0]
    assert row["degraded"] is True
    assert row["missing_batches"] == "b8|b9", "缺失批列表 SHALL 排序拼接"


# ---------- 月榜（6.2） ----------

def test_monthly_stats_and_trend_directions() -> None:
    entries = [
        # rising: 10 → 13（锚 10 → ratio 1.0 → 1.3，> ×1.2）
        ("up", "2026-11-01", 10, "b1"), ("up", "2026-11-02", 13, "b2"),
        # declining: 10 → 7（0.7 < ×0.8）
        ("down", "2026-11-01", 10, "b1"), ("down", "2026-11-02", 7, "b2"),
        # flat: 10 → 10
        ("flat", "2026-11-01", 10, "b1"), ("flat", "2026-11-02", 10, "b2"),
    ]
    rows = make_rows(entries) + anchor_rows({"b1": 10, "b2": 10}, "2026-11-01")
    result = aggregate_month(
        rows, anchor="weather", anchor_floor=10, volume_threshold=2, month="2026-11"
    )
    by_kw = {row["keyword"]: row for row in result["rows"]}
    assert by_kw["up"]["trend_direction"] == "rising"
    assert by_kw["down"]["trend_direction"] == "declining"
    assert by_kw["flat"]["trend_direction"] == "flat"
    for kw in ("up", "down", "flat"):
        assert by_kw[kw]["observed_days"] == 2
        assert by_kw[kw]["days_present"] == 2  # 全部 ≥ 2
        assert by_kw[kw]["presence_rate"] == 1.0


def test_monthly_ranking_persistence_first_score_second() -> None:
    entries = [
        # steady: 有量 4 天，ratio 低
        ("steady", "2026-11-01", 3, "b1"), ("steady", "2026-11-02", 3, "b2"),
        ("steady", "2026-11-03", 3, "b3"), ("steady", "2026-11-04", 3, "b4"),
        # spiky: 只有 2 天有量但单日爆高
        ("spiky", "2026-11-01", 1, "b1"), ("spiky", "2026-11-02", 90, "b2"),
        ("spiky", "2026-11-03", 1, "b3"), ("spiky", "2026-11-04", 1, "b4"),
        # steady2: 有量 4 天，ratio 更高
        ("strong", "2026-11-01", 6, "b1"), ("strong", "2026-11-02", 6, "b2"),
        ("strong", "2026-11-03", 6, "b3"), ("strong", "2026-11-04", 6, "b4"),
    ]
    rows = make_rows(entries) + anchor_rows(
        {f"b{i}": 50 for i in range(1, 5)}, "2026-11-01"
    )
    result = aggregate_month(
        rows, anchor="weather", anchor_floor=10, volume_threshold=2, month="2026-11"
    )
    keywords = [row["keyword"] for row in result["rows"]]
    assert keywords[0] == "strong", "同有量天数下 SHALL 按 persistence_score 排序"
    assert keywords[-1] == "spiky", "尖峰词 SHALL 因有量天数少而垫底"
    assert result["rows"][0]["rank"] == 1
    # score 是第二排序键：只在同 days_present 组内单调
    by_present: dict[int, list[float]] = {}
    for row in result["rows"]:
        by_present.setdefault(row["days_present"], []).append(row["persistence_score"])
    for group_scores in by_present.values():
        assert group_scores == sorted(group_scores, reverse=True), "同组内 score SHALL 单调递减"


def test_monthly_excludes_anchor_and_partial_month() -> None:
    rows = make_rows([
        ("weather", "2026-11-01", 99, "b1"),  # 锚词自身 SHALL 不进榜
        ("alpha", "2026-12-01", 30, "bX"),    # 跨月行 SHALL 不计入 11 月
        ("alpha", "2026-11-01", 30, "b1"),
    ]) + anchor_rows({"b1": 40}, "2026-11-01")
    result = aggregate_month(
        rows, anchor="weather", anchor_floor=10, volume_threshold=2, month="2026-11"
    )
    keywords = [row["keyword"] for row in result["rows"]]
    assert keywords == ["alpha"]


# ---------- 重算确定性 + CLI（6.4 / 6.5） ----------

def test_aggregate_is_deterministic_byte_identical(tmp_path: Path) -> None:
    entries = [
        ("alpha", "2026-11-25", 30, "b1"), ("beta", "2026-11-25", 5, "b1"),
        ("alpha", "2026-11-26", 28, "b2"), ("beta", "2026-11-26", 6, "b2"),
    ]
    rows = make_rows(entries) + anchor_rows({"b1": 40, "b2": 42}, "2026-11-25")
    r1 = aggregate_month(rows, anchor="weather", anchor_floor=10, volume_threshold=2, month="2026-11")
    r2 = aggregate_month(rows, anchor="weather", anchor_floor=10, volume_threshold=2, month="2026-11")
    assert [dict(x) for x in r1["rows"]] == [dict(x) for x in r2["rows"]]


def test_cli_recompute_rebuilds_derived_files(tmp_path: Path) -> None:
    rows = make_rows([
        ("alpha", "2026-11-25", 30, "b1"), ("beta", "2026-11-25", 5, "b1"),
        ("alpha", "2026-11-26", 28, "b2"), ("beta", "2026-11-26", 6, "b2"),
    ]) + anchor_rows({"b1": 40, "b2": 42}, "2026-11-25")
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", rows)
    code = main(["recompute", "--month", "2026-11", "--data-dir", str(tmp_path)])
    assert code == 0
    monthly_path = tmp_path / "monthly" / "ranking-2026-11.csv"
    assert monthly_path.exists()
    assert (tmp_path / "daily" / "daily-2026-11-25.csv").exists()
    assert (tmp_path / "daily" / "daily-2026-11-26.csv").exists()
    text = monthly_path.read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("keyword,days_present")
    # 幂等：重跑产出一致
    before = monthly_path.read_bytes()
    main(["recompute", "--month", "2026-11", "--data-dir", str(tmp_path)])
    assert monthly_path.read_bytes() == before


def test_recompute_marks_degraded_from_manifest(tmp_path: Path) -> None:
    rows = make_rows([("alpha", "2026-11-25", 30, "b1")]) + anchor_rows({"b1": 40}, "2026-11-25")
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", rows)
    from kradar.store import write_manifest

    write_manifest(tmp_path, {
        "date": "2026-11-26",
        "status": "partial",
        "batches_planned": 3,
        "batches_done": 1,
        "done_batches": ["2026-11-26-001"],
    })
    main(["recompute", "--month", "2026-11", "--data-dir", str(tmp_path)])
    text = (tmp_path / "daily" / "daily-2026-11-25.csv").read_text(encoding="utf-8")
    assert "True" in text, "manifest 显示有失败批 → daily SHALL 标 degraded"
    assert "2026-11-26-002|2026-11-26-003" in text
