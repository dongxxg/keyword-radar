"""Google Trends 渠道实现（任务 3.2）：pytrends → 统一序列行。

spike 实测（spike_1_batch）df 形状：index=DatetimeIndex（tz=0 配置）、
columns=查询词+isPartial、值为批内归一化指数、末行为当日 partial。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd
import requests

from .base import ChannelError, ErrorStatus


class PytrendsChannel:
    name = "google_trends"
    available = True

    def __init__(
        self,
        trend_req_factory: Callable[[], Any] | None = None,
        hl: str = "en-US",
        window: str = "today 1-m",
        geo: str = "US",
    ) -> None:
        self._related_window = window
        self._related_geo = geo
        if trend_req_factory is None:
            from pytrends.request import TrendReq

            def _factory() -> Any:
                return TrendReq(hl=hl, tz=0, timeout=(10, 30))

            self._trend_req_factory: Callable[[], Any] = _factory
        else:
            self._trend_req_factory = trend_req_factory

    def fetch_batch(
        self, keywords: list[str], window: str, geo: str
    ) -> list[dict[str, Any]]:
        try:
            pytrends = self._trend_req_factory()
            pytrends.build_payload(list(keywords), timeframe=window, geo=geo)
            frame = pytrends.interest_over_time()
        except requests.exceptions.Timeout as exc:
            raise ChannelError(ErrorStatus.TIMEOUT, attempts=1, detail=str(exc)) from exc
        except requests.exceptions.ConnectionError as exc:
            raise ChannelError(ErrorStatus.TIMEOUT, attempts=1, detail=str(exc)) from exc
        except requests.exceptions.HTTPError as exc:
            status = ErrorStatus.ERROR
            if exc.response is not None and exc.response.status_code == 429:
                status = ErrorStatus.RATE_LIMITED
            raise ChannelError(status, attempts=1, detail=str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            # RetryError / 其他 requests 异常兜底（评审 M2：不得炸穿整日运行）
            raise ChannelError(ErrorStatus.ERROR, attempts=1, detail=str(exc)) from exc

        if frame is None or frame.empty:
            raise ChannelError(ErrorStatus.ERROR, attempts=1, detail="empty trends response")

        rows: list[dict[str, Any]] = []
        for keyword in keywords:
            if keyword not in frame.columns:
                continue
            for timestamp, value in frame[keyword].items():
                if pd.isna(value):
                    continue  # 低量采样空洞
                partial = True
                if "isPartial" in frame.columns:
                    partial = bool(frame["isPartial"].loc[timestamp])
                rows.append(
                    {
                        "keyword": keyword,
                        "data_date": self._date_str(timestamp),
                        "value": int(value),
                        "is_partial": partial,
                    }
                )
        return rows

    @staticmethod
    def _date_str(timestamp: Any) -> str:
        if hasattr(timestamp, "date"):
            return timestamp.date().isoformat()
        return str(timestamp)[:10]

    def fetch_related(self, seed_keywords: list[str]) -> dict[str, dict[str, list[str]]]:
        """related queries（任务 5.6）：逐种子词调用，返回 {seed: {top|rising: [query]}}。

        spike 实测：top 为相对值 0~100，rising 为增长百分比（Breakout 为大数）；
        池子入池只用 query 字符串。trending_searches 端点已死（404），
        本方法是池子冷启动的唯一自动扩展通道。
        """
        out: dict[str, dict[str, list[str]]] = {}
        pytrends = self._trend_req_factory()
        for seed in seed_keywords:
            try:
                pytrends.build_payload([seed], timeframe=self._related_window, geo=self._related_geo)
                result = pytrends.related_queries()
            except requests.exceptions.Timeout as exc:
                raise ChannelError(ErrorStatus.TIMEOUT, attempts=1, detail=str(exc)) from exc
            except requests.exceptions.ConnectionError as exc:
                raise ChannelError(ErrorStatus.TIMEOUT, attempts=1, detail=str(exc)) from exc
            except requests.exceptions.HTTPError as exc:
                status = ErrorStatus.RATE_LIMITED if (
                    exc.response is not None and exc.response.status_code == 429
                ) else ErrorStatus.ERROR
                raise ChannelError(status, attempts=1, detail=str(exc)) from exc
            except Exception as exc:
                raise ChannelError(ErrorStatus.ERROR, attempts=1, detail=str(exc)) from exc
            word_result = result.get(seed, {})
            out[seed] = {
                str(kind): [str(q) for q in frame["query"].tolist()]
                if frame is not None
                else []
                for kind, frame in word_result.items()
            }
        return out
