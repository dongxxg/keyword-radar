"""TDD RED: PytrendsChannel（任务 3.2）——df → rows 转换与异常映射。

离线测试：注入假 TrendReq 工厂；df 形状来自 spike_1_batch 实测
（index=datetime64、columns=关键词+isPartial）。
"""

from datetime import datetime

import pandas as pd
import pytest
import requests

from kradar.channels.base import ChannelError, ErrorStatus
from kradar.channels.google import PytrendsChannel


class FakeTrendReq:
    def __init__(self, df: pd.DataFrame | None, exc: Exception | None = None) -> None:
        self._df = df
        self._exc = exc
        self.payload: list[str] | None = None

    def build_payload(self, keywords: list[str], timeframe: str, geo: str) -> None:
        self.payload = list(keywords)

    def interest_over_time(self) -> pd.DataFrame:
        if self._exc is not None:
            raise self._exc
        assert self._df is not None
        return self._df


def sample_df() -> pd.DataFrame:
    idx = pd.DatetimeIndex(
        [datetime(2026, 11, 24), datetime(2026, 11, 25), datetime(2026, 11, 26)]
    )
    return pd.DataFrame(
        {
            "wordle": [10, 12, 9],
            "weather": [40, 45, 38],
            "isPartial": [False, False, True],
        },
        index=idx,
    )


def make_channel(df: pd.DataFrame | None, exc: Exception | None = None) -> PytrendsChannel:
    return PytrendsChannel(trend_req_factory=lambda: FakeTrendReq(df, exc))


def test_fetch_batch_converts_frame_to_series_rows() -> None:
    rows = make_channel(sample_df()).fetch_batch(
        ["wordle", "weather"], "today 1-m", "US"
    )
    assert len(rows) == 6  # 2 词 × 3 天
    first = rows[0]
    assert first == {
        "keyword": "wordle",
        "data_date": "2026-11-24",
        "value": 10,
        "is_partial": False,
    }
    assert isinstance(first["value"], int)


def test_fetch_batch_skips_nan_values() -> None:
    df = sample_df()
    df.loc[df.index[0], "wordle"] = float("nan")
    rows = make_channel(df).fetch_batch(["wordle"], "today 1-m", "US")
    dates = [row["data_date"] for row in rows]
    assert "2026-11-24" not in dates, "NaN SHALL 跳过（低量采样空洞）"


def test_empty_response_raises_channel_error() -> None:
    with pytest.raises(ChannelError) as excinfo:
        make_channel(pd.DataFrame()).fetch_batch(["x"], "today 1-m", "US")
    assert excinfo.value.status is ErrorStatus.ERROR


def test_timeout_maps_to_timeout_status() -> None:
    exc = requests.exceptions.Timeout("timed out")
    with pytest.raises(ChannelError) as excinfo:
        make_channel(None, exc).fetch_batch(["x"], "today 1-m", "US")
    assert excinfo.value.status is ErrorStatus.TIMEOUT


def test_http_429_maps_to_rate_limited() -> None:
    response = requests.Response()
    response.status_code = 429
    exc = requests.exceptions.HTTPError("429", response=response)
    with pytest.raises(ChannelError) as excinfo:
        make_channel(None, exc).fetch_batch(["x"], "today 1-m", "US")
    assert excinfo.value.status is ErrorStatus.RATE_LIMITED


def test_other_http_error_maps_to_error() -> None:
    response = requests.Response()
    response.status_code = 500
    exc = requests.exceptions.HTTPError("500", response=response)
    with pytest.raises(ChannelError) as excinfo:
        make_channel(None, exc).fetch_batch(["x"], "today 1-m", "US")
    assert excinfo.value.status is ErrorStatus.ERROR


def test_channel_is_available_and_named() -> None:
    ch = make_channel(sample_df())
    assert ch.name == "google_trends"
    assert ch.available is True


def test_payload_receives_keywords_and_window() -> None:
    fake = FakeTrendReq(sample_df())
    ch = PytrendsChannel(trend_req_factory=lambda: fake)
    ch.fetch_batch(["wordle", "weather"], "today 1-m", "US")
    assert fake.payload == ["wordle", "weather"]
