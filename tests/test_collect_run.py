"""TDD RED: 采集执行引擎——限速退避 / 熔断 / 健康日志 / 幂等（任务 4.2~4.4）。

spec 依据：daily-collection「渠道健康记录」「连续限流熔断」「限速与退避」「raw 快照不可变」。
FakeChannel + 注入 sleep，全程离线，零真实等待。
"""

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kradar.channels.base import ChannelError, ErrorStatus
from kradar.collect import plan_batches
from kradar.collect_runner import run_collect
from kradar.config import Config
from kradar.store import append_jsonl, read_jsonl, write_manifest

RUN_DATE = "2026-11-26"
ANCHOR = "weather"
OK_DAYS = [("2026-11-24", 10, False), ("2026-11-25", 12, False), ("2026-11-26", 9, True)]


class FakeChannel:
    """可编程渠道：fail_once（抛一次后成功）/ fail_always（持续抛）。"""

    name = "google_trends"
    available = True

    def __init__(
        self,
        respond: Callable[..., list[dict[str, Any]]] | None = None,
        fail_once: set[tuple[str, ...]] | None = None,
        fail_always: set[tuple[str, ...]] | None = None,
        fail_status: ErrorStatus = ErrorStatus.RATE_LIMITED,
    ) -> None:
        self._respond = respond or (lambda keywords, window, geo: [])
        self._fail_once = set(fail_once or ())
        self._fail_always = set(fail_always or ())
        self._fail_status = fail_status
        self.calls = 0
        self.batch_keywords: list[tuple[str, ...]] = []

    def fetch_batch(
        self, keywords: list[str], window: str, geo: str
    ) -> list[dict[str, Any]]:
        self.calls += 1
        key = tuple(keywords)
        self.batch_keywords.append(key)
        if key in self._fail_once:
            self._fail_once.discard(key)
            raise ChannelError(ErrorStatus.RATE_LIMITED, attempts=1, detail="HTTP 429")
        if key in self._fail_always:
            raise ChannelError(self._fail_status, attempts=1, detail="boom")
        return self._respond(keywords, window, geo)


def make_ok_respond(days: list[tuple[str, int, bool]]) -> Any:
    def respond(
        keywords: list[str], window: str, geo: str
    ) -> list[dict[str, Any]]:
        return [
            {"keyword": kw, "data_date": date, "value": value, "is_partial": partial}
            for kw in keywords
            for date, value, partial in days
        ]

    return respond


class SleepRecorder:
    def __init__(self) -> None:
        self.durations: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.durations.append(seconds)


def word_set(n: int) -> list[str]:
    return [f"kw{i:03d}" for i in range(n)]


def run(
    tmp_path: Path,
    ch: FakeChannel,
    cfg: Config | None = None,
    batches: Any = None,
    force: bool = False,
    sleeper: Callable[[float], None] = lambda _s: None,
) -> dict[str, Any]:
    cfg = cfg or Config()
    batches = batches or plan_batches(word_set(6), ANCHOR, RUN_DATE)
    return run_collect(tmp_path, batches, ch, cfg, RUN_DATE, sleeper=sleeper, force=force)


def stale_rows(batch_id: str) -> list[dict[str, Any]]:
    return [
        {
            "keyword": kw, "date": "2026-11-25", "value": 1, "batch_id": batch_id,
            "geo": "US", "source": "google_trends", "metric": "trends_index",
            "schema_version": 1, "window": "today 1-m", "anchor": ANCHOR,
            "collected_at": "2026-11-26T08:00:00+00:00",
        }
        for kw in ("kw000", "kw001", "kw002", "kw003")
    ]


def test_all_ok_completes_and_writes_raw_and_health(tmp_path: Path) -> None:
    manifest = run(tmp_path, FakeChannel(make_ok_respond(OK_DAYS)))
    assert manifest["status"] == "complete"
    assert manifest["batches_done"] == 2
    raw = read_jsonl(tmp_path / "raw" / "2026-11.jsonl")
    assert len(raw) == 8, "每词一行 T-1 快照 + 锚词行（2 批 × 各 1 锚行）"
    assert all(row["date"] == "2026-11-25" for row in raw)
    health = read_jsonl(tmp_path / "health" / "2026-11.jsonl")
    assert len(health) == 2
    assert all(h["status"] == "ok" for h in health)
    assert all("batch_id" in h and "attempts" in h for h in health)


def test_rate_limited_batch_retries_with_backoff(tmp_path: Path) -> None:
    cfg = dataclasses.replace(Config(), max_retries=3, backoff_base_s=30)
    batches = plan_batches(["kw000"], ANCHOR, RUN_DATE)
    key = tuple(batches[0].keywords)
    ch = FakeChannel(make_ok_respond([("2026-11-25", 5, False)]), fail_once={key})
    sleeper = SleepRecorder()
    manifest = run(tmp_path, ch, cfg, batches, sleeper=sleeper)
    assert manifest["status"] == "complete"
    assert len(sleeper.durations) >= 1, "限流后 SHALL 退避等待"
    assert sleeper.durations[0] >= cfg.backoff_base_s, "退避 SHALL 指数增长且不低于基数"
    health = read_jsonl(tmp_path / "health" / "2026-11.jsonl")
    assert health[0]["status"] == "ok"
    assert health[0]["attempts"] == 2
    raw = read_jsonl(tmp_path / "raw" / "2026-11.jsonl")
    assert len(raw) == 2, "候选词行 + 锚词行"
    assert next(r for r in raw if r["keyword"] == "kw000")["value"] == 5


def test_exhausted_retries_marks_batch_failed(tmp_path: Path) -> None:
    cfg = dataclasses.replace(Config(), max_retries=2)
    batches = plan_batches(word_set(6), ANCHOR, RUN_DATE)
    ch = FakeChannel(
        fail_always={tuple(b.keywords) for b in batches}, fail_status=ErrorStatus.ERROR
    )
    manifest = run(tmp_path, ch, cfg, batches)
    assert manifest["status"] == "partial"
    assert manifest["batches_done"] == 0
    assert read_jsonl(tmp_path / "raw" / "2026-11.jsonl") == [], "失败批 SHALL 零数据行"
    health = read_jsonl(tmp_path / "health" / "2026-11.jsonl")
    assert len(health) == len(batches)
    assert all(h["status"] == "error" for h in health)


def test_circuit_breaker_skips_remaining(tmp_path: Path) -> None:
    cfg = dataclasses.replace(Config(), circuit_breaker_k=4, max_retries=1)
    batches = plan_batches(word_set(17), ANCHOR, RUN_DATE)  # 5 批
    assert len(batches) == 5
    ch = FakeChannel(fail_always={tuple(b.keywords) for b in batches})
    manifest = run(tmp_path, ch, cfg, batches)
    assert manifest["status"] == "partial"
    assert ch.calls == 4, "前 4 批连续限流 → 熔断，第 5 批 SHALL 不发起"
    assert len(read_jsonl(tmp_path / "health" / "2026-11.jsonl")) == 4


def test_complete_manifest_skips_rerun(tmp_path: Path) -> None:
    batches = plan_batches(["kw000"], ANCHOR, RUN_DATE)
    write_manifest(
        tmp_path,
        {"date": RUN_DATE, "status": "complete", "done_batches": [batches[0].batch_id]},
    )
    ch = FakeChannel(make_ok_respond([("2026-11-25", 5, False)]))
    manifest = run(tmp_path, ch, batches=batches)
    assert ch.calls == 0, "manifest complete → 重跑 SHALL 跳过"
    assert manifest["status"] == "complete"


def test_partial_manifest_resumes_remaining(tmp_path: Path) -> None:
    batches = plan_batches(word_set(8), ANCHOR, RUN_DATE)  # 2 批
    done_id = batches[0].batch_id
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", stale_rows(done_id))
    write_manifest(
        tmp_path, {"date": RUN_DATE, "status": "partial", "done_batches": [done_id]}
    )
    ch = FakeChannel(make_ok_respond([("2026-11-25", 7, False)]))
    manifest = run(tmp_path, ch, batches=batches)
    assert manifest["status"] == "complete"
    assert ch.calls == 1, "SHALL 只补采未完成批"
    assert ch.batch_keywords[0] == batches[1].keywords
    raw = read_jsonl(tmp_path / "raw" / "2026-11.jsonl")
    assert len(raw) == 9, "4 旧行保留 + 补采批 4 词行 + 1 锚行（append-only）"


def test_force_repurges_and_recollects(tmp_path: Path) -> None:
    batches = plan_batches(word_set(8), ANCHOR, RUN_DATE)
    append_jsonl(tmp_path / "raw" / "2026-11.jsonl", stale_rows(batches[0].batch_id))
    write_manifest(
        tmp_path,
        {
            "date": RUN_DATE,
            "status": "complete",
            "done_batches": [b.batch_id for b in batches],
        },
    )
    ch = FakeChannel(make_ok_respond([("2026-11-25", 9, False)]))
    manifest = run(tmp_path, ch, batches=batches, force=True)
    assert ch.calls == 2, "--force SHALL 忽略 complete 重采全部批"
    raw = read_jsonl(tmp_path / "raw" / "2026-11.jsonl")
    assert len(raw) == 10, "旧今日行清除后重写（2 批 × 4 词 + 2 锚行），无重复"
    assert all(row["value"] == 9 for row in raw)
    assert manifest["status"] == "complete"
