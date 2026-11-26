"""TDD RED: 验证轮修复——C1/H1/H2/M1/M2/M3/M4/M5/M6 + Tester 高价值缺口。

每个测试对应评审发现：
- 健康日志 latency_ms（M3/Tester#1）
- 批间抖动：首批前不 sleep、后续 ∈ [15,30]（Tester#5）
- plan_batches 过滤与锚词重复的候选（L2）
- 跨月滚动窗口：pipeline 拼接上月 raw（Tester#2）
- dormancy 观测过锚值护栏（M6）
- unavailable 渠道：不写 manifest（M4）
- related 复活 dormant 词（Tester#4）
- 池容量不含 retired（M5）
- RetryError 映射（M2）
"""

import dataclasses
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import requests

from kradar.channels.base import ChannelError, ErrorStatus
from kradar.channels.google import PytrendsChannel
from kradar.collect import plan_batches
from kradar.collect_runner import run_collect
from kradar.config import Config
from kradar.pipeline import run_pipeline
from kradar.states import load_pool_state, save_pool_state
from kradar.store import append_jsonl, read_jsonl, read_manifest, write_manifest

RUN_DATE = "2026-11-26"
DATA_DATE = "2026-11-25"
ANCHOR = "weather"


def word(n: int) -> list[str]:
    return [f"kw{i:03d}" for i in range(n)]


# ---------- M3: 健康日志 latency_ms ----------

def test_health_records_latency_ms(tmp_path: Path) -> None:
    from tests.test_collect_run import FakeChannel, make_ok_respond

    batches = plan_batches(word(1), ANCHOR, RUN_DATE)
    ch = FakeChannel(make_ok_respond([(DATA_DATE, 6, False)]))
    run_collect(tmp_path, batches, ch, Config(), RUN_DATE, sleeper=lambda _s: None)
    health = read_jsonl(tmp_path / "health" / "2026-11.jsonl")
    assert isinstance(health[0].get("latency_ms"), int), "健康日志 SHALL 含 latency_ms（spec SHALL）"


# ---------- Tester#5: 批间抖动 ----------

def test_jitter_sleeps_between_batches_not_before_first(tmp_path: Path) -> None:
    from tests.test_collect_run import FakeChannel, make_ok_respond

    cfg = dataclasses.replace(Config(), batch_min_delay_s=15, batch_max_delay_s=30)
    batches = plan_batches(word(8), ANCHOR, RUN_DATE)  # 2 批
    ch = FakeChannel(make_ok_respond([(DATA_DATE, 6, False)]))
    sleeps: list[float] = []
    run_collect(tmp_path, batches, ch, cfg, RUN_DATE, sleeper=sleeps.append)
    assert len(sleeps) == 1, "2 批 SHALL 恰好 1 次批间等待（首批前不等待）"

    # 续采场景：批 1 已完成 → 本轮只执行批 2，首执行批前不等待
    write_manifest(tmp_path, {"date": RUN_DATE, "status": "partial",
                              "done_batches": [batches[0].batch_id]})
    sleeps.clear()
    run_collect(tmp_path, batches, ch, cfg, RUN_DATE, sleeper=sleeps.append)
    assert sleeps == [], "续采唯一执行批 SHALL 不产生批间等待"


def test_jitter_within_configured_range(tmp_path: Path) -> None:
    from tests.test_collect_run import FakeChannel, make_ok_respond

    cfg = dataclasses.replace(Config(), batch_min_delay_s=15, batch_max_delay_s=30)
    batches = plan_batches(word(8), ANCHOR, RUN_DATE)
    ch = FakeChannel(make_ok_respond([(DATA_DATE, 6, False)]))
    sleeps: list[float] = []

    def track(seconds: float) -> None:
        sleeps.append(seconds)

    # 预置批 1 完成 → 运行只执行批 2 前的间隔……不行，单批无间隔。
    # 直接采 3 批验证批间抖动范围
    batches = plan_batches(word(13), ANCHOR, RUN_DATE)  # 4 批
    write_manifest(tmp_path, {"date": RUN_DATE, "status": "partial", "done_batches": []})
    run_collect(tmp_path, batches, ch, cfg, RUN_DATE, sleeper=track)
    assert len(sleeps) == 3, "4 批 SHALL 产生 3 次批间等待"
    for seconds in sleeps:
        assert 15 <= seconds < 30, "抖动 SHALL 落在 [15, 30)"


# ---------- L2: 候选词与锚词重复 ----------

def test_plan_batches_drops_candidates_equal_to_anchor() -> None:
    batches = plan_batches(["weather", "solitaire"], ANCHOR, RUN_DATE)
    all_kws = [kw for batch in batches for kw in batch.keywords]
    assert all_kws.count(ANCHOR) == len(batches), "锚词 SHALL 只以锚身份出现，不重复为候选"


# ---------- M4: unavailable 渠道不写 manifest ----------

def test_pipeline_unavailable_channel_writes_no_manifest(tmp_path: Path) -> None:
    save_pool_state(tmp_path, {"kw000": {
        "first_seen": "2026-10-01", "last_seen": "2026-10-01",
        "sources": ["trending"], "status": "pool"}})
    from tests.test_collect_run import FakeChannel

    ch = FakeChannel()
    ch.available = False
    run_pipeline(tmp_path, RUN_DATE, channel=ch, config=Config())
    assert read_manifest(tmp_path, RUN_DATE) is None, "stub 渠道 SHALL NOT 产出伪造 complete manifest"


# ---------- Tester#2: 跨月滚动窗口 ----------

def test_promotion_window_sees_previous_month(tmp_path: Path) -> None:
    """12-01 运行时，11 月下旬的有量日 SHALL 可见（跨月窗口不截断）。"""
    run_date = "2026-12-01"
    data_date = "2026-11-30"
    # 11 月 raw：4 个有量日（11-26 ~ 11-29，锚 50）
    rows = []
    for i, d in enumerate(["2026-11-26", "2026-11-27", "2026-11-28", "2026-11-29"]):
        rows.append({"keyword": "rising", "date": d, "value": 6, "batch_id": f"s{i}",
                     "geo": "US", "source": "google_trends", "metric": "trends_index",
                     "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR,
                     "collected_at": "t"})
        rows.append({"keyword": ANCHOR, "date": d, "value": 50, "batch_id": f"s{i}",
                     "geo": "US", "source": "google_trends", "metric": "trends_index",
                     "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR,
                     "collected_at": "t"})
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", rows)
    save_pool_state(tmp_path, {"rising": {
        "first_seen": "2026-11-01", "last_seen": "2026-11-20",
        "sources": ["trending"], "status": "pool"}})

    from tests.test_collect_run import FakeChannel

    def respond(keywords: list[str], window: str, geo: str) -> list[dict[str, Any]]:
        return fake_rows(keywords, data_date, 6)

    run_pipeline(tmp_path, run_date, channel=FakeChannel(respond), config=Config())
    state = load_pool_state(tmp_path)
    assert state["rising"]["status"] == "watchlist", \
        "11 月 4 个有量日 + 11-30 当日 = 5 天 SHALL 跨月晋升"


def fake_rows(keywords: list[str], data_date: str, value: int) -> list[dict[str, Any]]:
    rows = []
    for kw in keywords:
        actual = 50 if kw == ANCHOR else value
        rows.append({"keyword": kw, "data_date": data_date, "value": actual, "is_partial": False})
    return rows


# ---------- M6: dormancy 观测过锚护栏 ----------

def test_dormancy_ignores_low_anchor_batches(tmp_path: Path) -> None:
    save_pool_state(tmp_path, {"kw000": {
        "first_seen": "2026-10-01", "last_seen": "2026-10-01",
        "sources": ["trending"], "status": "pool"}})
    from tests.test_collect_run import FakeChannel

    # 渠道返回锚值 5（< 10）→ 整批无效 → kw000 的 0 值 SHALL NOT 计休眠
    def respond(keywords: list[str], window: str, geo: str) -> list[dict[str, Any]]:
        return fake_rows(keywords, DATA_DATE, 0)  # 全部值 0，锚也 0……需要锚 5

    def respond_low_anchor(keywords: list[str], window: str, geo: str) -> list[dict[str, Any]]:
        rows = []
        for kw in keywords:
            actual = 5 if kw == ANCHOR else 0
            rows.append({"keyword": kw, "data_date": DATA_DATE, "value": actual, "is_partial": False})
        return rows

    run_pipeline(tmp_path, RUN_DATE, channel=FakeChannel(respond_low_anchor), config=Config())
    state = load_pool_state(tmp_path)
    assert state["kw000"].get("dormant_strikes", 0) == 0, \
        "低锚批 SHALL NOT 参与休眠计数（与 promote/aggregate 同口径）"
    del respond


# ---------- Tester#4: related 复活 dormant 词 ----------

def test_related_reactivates_dormant_word(tmp_path: Path) -> None:
    from kradar.pool import STATUS_POOL, ingest_related

    state = {"wordle hints": {
        "first_seen": "2026-10-01", "last_seen": "2026-10-01",
        "sources": ["trending"], "status": "dormant", "dormant_strikes": 3}}
    new_state, _ = ingest_related(state, "wordle", ["wordle hints"], "2026-11-26", capacity=3000)
    assert new_state["wordle hints"]["status"] == STATUS_POOL, \
        "spec：热搜榜**或 related queries** 复活 SHALL 均生效"
    assert new_state["wordle hints"]["dormant_strikes"] == 0


# ---------- M5: 容量不含 retired ----------

def test_capacity_excludes_retired_words(tmp_path: Path) -> None:
    from kradar.pool import ingest_trending

    state = {
        f"dead{i}": {"first_seen": "2026-01-01", "last_seen": "2026-01-01",
                     "sources": [], "status": "retired"}
        for i in range(5)
    }
    new_state, result = ingest_trending(state, ["alive"], "2026-11-26", capacity=5)
    assert "alive" in new_state, "retired 词 SHALL NOT 占用池容量"
    assert result.added == ["alive"]


# ---------- M2: RetryError 映射 ----------

def test_retry_error_maps_to_error_status() -> None:
    try:
        raise requests.exceptions.RetryError("too many retries")
    except requests.exceptions.RetryError:
        pass
    df_fixture = _one_word_frame()
    ch = PytrendsChannel(trend_req_factory=lambda: _FailingTrendReq(
        requests.exceptions.RetryError("too many retries")))
    with pytest.raises(ChannelError) as excinfo:
        ch.fetch_batch(["kw"], "today 1-m", "US")
    assert excinfo.value.status is ErrorStatus.ERROR
    del df_fixture


class _FailingTrendReq:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def build_payload(self, keywords: list[str], timeframe: str, geo: str) -> None:
        pass

    def interest_over_time(self) -> Any:
        raise self._exc


def _one_word_frame() -> Any:
    import pandas as pd

    return pd.DataFrame({"kw": [1], "isPartial": [False]},
                        index=pd.DatetimeIndex([date.fromisoformat(DATA_DATE)]))
