# Spike 1.1/1.2 (v2): 双窗口粒度对比 + 保存真实响应 fixture
# 运行: .venv/Scripts/python spike/spike_1_batch.py
# 只调查，不进入生产代码。fixture 供 Channel 层离线测试使用。
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from pytrends.request import TrendReq

SPIKE_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = SPIKE_DIR / "fixtures"
BATCH = ["wordle", "python", "recipe", "minecraft", "weather"]  # 末位锚词
GEO = "US"
WINDOWS = ["now 7-d", "today 1-m"]


def granularity(df: pd.DataFrame) -> str:
    deltas = pd.Series(df.index).diff().dropna()
    return str(deltas.mode().iloc[0])


def dump_window(pt: TrendReq, window: str) -> None:
    pt.build_payload(BATCH, timeframe=window, geo=GEO)
    df = pt.interest_over_time()
    slug = window.replace(" ", "_")
    df.to_json(FIXTURE_DIR / f"iot_{slug}.json", orient="index", indent=2)
    print(f"=== window={window} rows={len(df)} granularity(majority)={granularity(df)} ===")
    print("last 3 rows:")
    print(df.tail(3).to_string())
    if "isPartial" in df.columns:
        print("isPartial tail:", df["isPartial"].tail(3).to_dict())


def main() -> int:
    FIXTURE_DIR.mkdir(exist_ok=True)
    pt = TrendReq(hl="en-US", tz=0, timeout=(10, 30))
    for window in WINDOWS:
        try:
            dump_window(pt, window)
        except Exception as exc:  # noqa: BLE001 - spike 阶段记录一切异常
            print(f"window={window} FAILED: {type(exc).__name__}: {exc}")

    # 热搜榜 fixture（任务 5.1 依赖）
    try:
        tri = pt.trending_searches(pn="united_states")
        tri.to_json(FIXTURE_DIR / "trending_us.json", orient="records")
        print(f"=== trending_searches(us) rows={len(tri)} ===")
        print(tri.head(25).to_string())
    except Exception as exc:  # noqa: BLE001
        print(f"trending_searches FAILED: {type(exc).__name__}: {exc}")

    # related queries fixture（任务 5.1 依赖）
    try:
        pt.build_payload(["wordle"], timeframe="today 1-m", geo=GEO)
        rq = pt.related_queries()
        wordle = rq.get("wordle", {})
        out: dict[str, object] = {}
        for kind in ("top", "rising"):
            sub = wordle.get(kind)
            if sub is not None:
                out[str(kind)] = sub.to_dict(orient="records")
                print(f"=== related_queries[wordle][{kind}] rows={len(sub)} ===")
                print(sub.head(10).to_string())
            else:
                print(f"=== related_queries[wordle][{kind}] = None ===")
        (FIXTURE_DIR / "rq_wordle.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"related_queries FAILED: {type(exc).__name__}: {exc}")

    print("ran_at_utc:", datetime.now(UTC).isoformat())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
