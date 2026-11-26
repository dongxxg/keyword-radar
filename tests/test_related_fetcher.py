"""TDD RED: related queries 抓取（任务 5.6）——每种子词一次调用，返回 query 列表。"""

import pandas as pd
import pytest
import requests

from kradar.channels.base import ChannelError, ErrorStatus
from kradar.channels.google import PytrendsChannel


class FakeRelatedTrendReq:
    def __init__(self, result: dict, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc
        self.payloads: list[list[str]] = []

    def build_payload(self, keywords: list[str], timeframe: str, geo: str) -> None:
        self.payloads.append(list(keywords))

    def related_queries(self) -> dict:
        if self._exc is not None:
            raise self._exc
        return self._result


def make_result() -> dict:
    return {
        "wordle": {
            "top": pd.DataFrame({"query": ["wordle hint", "wordle game"], "value": [65, 26]}),
            "rising": pd.DataFrame({"query": ["prate"], "value": [39050]}),
        }
    }


def test_fetch_related_returns_query_lists_per_seed() -> None:
    fake = FakeRelatedTrendReq(make_result())
    ch = PytrendsChannel(trend_req_factory=lambda: fake, window="today 1-m", geo="US")
    out = ch.fetch_related(["wordle"])
    assert out == {"wordle": {"top": ["wordle hint", "wordle game"], "rising": ["prate"]}}


def test_fetch_related_builds_payload_one_seed_at_a_time() -> None:
    fake = FakeRelatedTrendReq(make_result())
    ch = PytrendsChannel(trend_req_factory=lambda: fake, window="today 1-m", geo="GB")
    ch.fetch_related(["wordle"])
    assert fake.payloads == [["wordle"]], "related queries SHALL 逐种子词调用"


def test_fetch_related_none_frames_become_empty_lists() -> None:
    fake = FakeRelatedTrendReq({"cold": {"top": None, "rising": None}})
    ch = PytrendsChannel(trend_req_factory=lambda: fake)
    out = ch.fetch_related(["cold"])
    assert out == {"cold": {"top": [], "rising": []}}


def test_fetch_related_missing_seed_yields_empty() -> None:
    fake = FakeRelatedTrendReq({})
    ch = PytrendsChannel(trend_req_factory=lambda: fake)
    assert ch.fetch_related(["ghost"]) == {"ghost": {}}


def test_fetch_related_wraps_errors_as_channel_error() -> None:
    fake = FakeRelatedTrendReq({}, exc=requests.exceptions.ConnectionError("dead"))
    ch = PytrendsChannel(trend_req_factory=lambda: fake)
    with pytest.raises(ChannelError) as excinfo:
        ch.fetch_related(["wordle"])
    assert excinfo.value.status is ErrorStatus.TIMEOUT
