"""数据平面存储层：JSONL / CSV / manifest 读写。

约定（design.md D5）：全部显式 ``encoding='utf-8'`` + LF 行尾、CSV 无 BOM——
这是"重算字节一致"（demand-aggregation spec）的硬前提。
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

MANIFEST_DIR = "manifest"


def append_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    """追加 JSONL。行唯一性/幂等由调用方（collect 层）guard。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    """整体重写 JSONL（仅用于当日 force 重整；历史日期不可触碰）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def write_manifest(data_dir: Path, manifest: Mapping[str, Any]) -> None:
    """按 manifest['date'] 落盘 data/manifest/YYYY-MM-DD.json；同日重写为覆盖。"""
    manifest_dir = data_dir / MANIFEST_DIR
    manifest_dir.mkdir(parents=True, exist_ok=True)
    path = manifest_dir / f"{manifest['date']}.json"
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def read_manifest(data_dir: Path, date: str) -> dict[str, Any] | None:
    path = data_dir / MANIFEST_DIR / f"{date}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path: Path, header: list[str], rows: Iterable[Mapping[str, Any]]) -> None:
    """写 CSV：utf-8 无 BOM、LF 行尾、QUOTE_MINIMAL。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.writer(fh, lineterminator="\n")  # csv.excel 方言默认 \r\n，显式覆盖
        writer.writerow(header)
        for row in rows:
            writer.writerow([row.get(col, "") for col in header])
