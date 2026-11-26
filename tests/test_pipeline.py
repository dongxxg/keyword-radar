"""TDD RED: run 三连流水线编排（任务 7.1）。

collect → 入池 → 休眠 → 晋升 → 聚合。网络边界全部注入，离线测试。
"""

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from kradar.channels.base import ErrorStatus
from kradar.config import Config
from kradar.pipeline import run_pipeline
from kradar.states import load_pool_state, load_watchlist, save_pool_state
from kradar.store import append_jsonl

RUN_DATE = "2026-11-26"
DATA_DATE = (date.fromisoformat(RUN_DATE) - timedelta(days=1)).isoformat()  # 2026-11-25
ANCHOR = "weather"


def fake_channel_rows(keywords: list[str], value: int) -> list[dict[str, Any]]:
    """整窗序列：T-1 完结日 + 当日 partial。锚词固定 50（过锚值护栏）。"""
    rows = []
    for kw in keywords:
        actual = 50 if kw == ANCHOR else value
        rows.append({"keyword": kw, "data_date": DATA_DATE, "value": actual, "is_partial": False})
        rows.append({"keyword": kw, "data_date": RUN_DATE, "value": max(0, actual - 1), "is_partial": True})
    return rows


class FakeChannel:
    name = "google_trends"
    available = True

    def __init__(self, value: int = 6, fail_status: ErrorStatus | None = None) -> None:
        self.value = value
        self._fail_status = fail_status
        self.calls = 0

    def fetch_batch(
        self, keywords: list[str], window: str, geo: str
    ) -> list[dict[str, Any]]:
        self.calls += 1
        if self._fail_status is not None:
            from kradar.channels.base import ChannelError

            raise ChannelError(self._fail_status, attempts=1, detail="boom")
        return fake_channel_rows(keywords, self.value)


def seed_volume_days(tmp_path: Path, keyword: str, days: int, value: int = 6) -> None:
    """预置 raw：keyword 在 DATA_DATE 之前的 N 个有量日（有效锚批）。"""
    rows = []
    for i in range(days):
        d = (date.fromisoformat(DATA_DATE) - timedelta(days=days - i)).isoformat()
        rows.append(
            {"keyword": keyword, "date": d, "value": value, "batch_id": f"seed-{i:03d}",
             "geo": "US", "source": "google_trends", "metric": "trends_index",
             "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR,
             "collected_at": "t"}
        )
        rows.append(
            {"keyword": ANCHOR, "date": d, "value": 50, "batch_id": f"seed-{i:03d}",
             "geo": "US", "source": "google_trends", "metric": "trends_index",
             "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR,
             "collected_at": "t"}
        )
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", rows)


def pool_word(status: str = "pool") -> dict:
    return {"first_seen": "2026-10-01", "last_seen": "2026-10-01", "sources": ["trending"], "status": status}


def test_pipeline_end_to_end_promotes_and_writes_outputs(tmp_path: Path) -> None:
    seed_volume_days(tmp_path, "rising", days=4)  # 今天是第 5 个有量日
    save_pool_state(tmp_path, {"rising": pool_word()})
    trending_entries = ["Fresh Trend"]

    summary = run_pipeline(
        tmp_path, RUN_DATE,
        channel=FakeChannel(value=6),
        config=Config(),
        trending_fetcher=lambda: trending_entries,
    )
    assert summary["manifest"]["status"] == "complete"

    state = load_pool_state(tmp_path)
    assert "fresh trend" in state, "热搜词 SHALL 入池"
    assert state["rising"]["status"] == "watchlist", "第 5 个有量日 SHALL 晋升"
    watch = load_watchlist(tmp_path)
    assert "rising" in watch["words"]

    daily_csv = tmp_path / "daily" / f"daily-{DATA_DATE}.csv"
    monthly_csv = tmp_path / "monthly" / "ranking-2026-11.csv"
    assert daily_csv.exists() and monthly_csv.exists()
    text = daily_csv.read_text(encoding="utf-8")
    assert "rising" in text, "日榜 SHALL 含当日采集词"


def test_pipeline_applies_dormancy_to_sampled_words(tmp_path: Path) -> None:
    save_pool_state(tmp_path, {"coldish": pool_word()})
    run_pipeline(tmp_path, RUN_DATE, channel=FakeChannel(value=0), config=Config())
    state = load_pool_state(tmp_path)
    assert state["coldish"]["dormant_strikes"] == 1, "当日无量 SHALL 记 1 次休眠计数"


def test_pipeline_unavailable_channel_records_unsupported(tmp_path: Path) -> None:
    ch = FakeChannel()
    ch.available = False
    run_pipeline(tmp_path, RUN_DATE, channel=ch, config=Config())
    health = (tmp_path / "health" / "2026-11.jsonl").read_text(encoding="utf-8")
    assert "unsupported" in health
    assert not (tmp_path / "raw" / "2026-11.jsonl").exists() or "coldish" not in (
        tmp_path / "raw" / "2026-11.jsonl").read_text(encoding="utf-8")


def test_related_queries_runs_weekly_not_daily(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def related_fetcher(seeds: list[str]) -> dict[str, dict[str, list[str]]]:
        """形状与真实 fetch_related 一致（E2E 曾因 fixture 形状错位漏检）。"""
        calls.append(list(seeds))
        return {"wordle game": {"top": ["wordle hint", "wordle game"], "rising": ["prate"]}}

    run_pipeline(tmp_path, RUN_DATE, channel=FakeChannel(), config=Config(),
                 related_fetcher=related_fetcher)
    assert len(calls) == 1, "meta 缺失 → 首次运行 SHALL 触发周扫"
    state = load_pool_state(tmp_path)
    assert "wordle hint" in state, "query 词 SHALL 入池"
    assert "top" not in state and "rising" not in state, "dict keys SHALL NOT 被当成词入池"
    assert state["wordle hint"]["sources"] == ["related:wordle game"]

    next_day = (date.fromisoformat(RUN_DATE) + timedelta(days=1)).isoformat()
    run_pipeline(tmp_path, next_day, channel=FakeChannel(), config=Config(),
                 related_fetcher=related_fetcher)
    assert len(calls) == 1, "间隔不足 related_interval_days SHALL 跳过周扫"


def test_related_failure_visible_and_does_not_consume_weekly_slot(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def failing_fetcher(seeds: list[str]) -> dict[str, dict[str, list[str]]]:
        calls.append(list(seeds))
        raise RuntimeError("network dead")

    run_pipeline(tmp_path, RUN_DATE, channel=FakeChannel(), config=Config(),
                 related_fetcher=failing_fetcher)
    assert len(calls) == 1
    health = (tmp_path / "health" / "2026-11.jsonl").read_text(encoding="utf-8")
    assert "related_failed" in health, "related 失败 SHALL 进健康日志（不可静默）"
    import json
    meta_path = tmp_path / "pool" / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    assert "last_related_run" not in meta, "失败 SHALL NOT 消耗周扫名额"

    # 次日重试：修复后成功
    def ok_fetcher(seeds: list[str]) -> dict[str, dict[str, list[str]]]:
        return {"chess": {"top": ["chess puzzle"], "rising": []}}

    next_day = (date.fromisoformat(RUN_DATE) + timedelta(days=1)).isoformat()
    run_pipeline(tmp_path, next_day, channel=FakeChannel(), config=Config(),
                 related_fetcher=ok_fetcher)
    assert "chess puzzle" in load_pool_state(tmp_path), "次日 SHALL 重试周扫"


def test_pipeline_partial_manifest_writes_degraded_daily(tmp_path: Path) -> None:
    save_pool_state(tmp_path, {"someword": pool_word()})
    # 当日有一条历史有效行（来自早前批次），使日榜有数据行可标 degraded
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", [
        {"keyword": "someword", "date": DATA_DATE, "value": 5, "batch_id": "seed-old",
         "geo": "US", "source": "google_trends", "metric": "trends_index",
         "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR, "collected_at": "t"},
        {"keyword": ANCHOR, "date": DATA_DATE, "value": 50, "batch_id": "seed-old",
         "geo": "US", "source": "google_trends", "metric": "trends_index",
         "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR, "collected_at": "t"},
    ])
    ch = FakeChannel(fail_status=ErrorStatus.ERROR)
    summary = run_pipeline(tmp_path, RUN_DATE, channel=ch, config=Config())
    assert summary["manifest"]["status"] == "partial"
    daily_csv = tmp_path / "daily" / f"daily-{DATA_DATE}.csv"
    assert daily_csv.exists()
    assert "True" in daily_csv.read_text(encoding="utf-8"), "失败批 → degraded 标记"
