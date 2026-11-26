"""TDD RED: store 读写契约——显式 utf-8、LF 行尾、无 BOM、manifest（任务 2.3）。"""

from pathlib import Path

from kradar.store import (
    append_jsonl,
    read_jsonl,
    read_manifest,
    write_csv,
    write_manifest,
)


def test_jsonl_roundtrip_with_non_ascii(tmp_path: Path) -> None:
    path = tmp_path / "2026-11.jsonl"
    rows = [{"keyword": "pokémon", "value": 12}, {"keyword": "café game", "value": 3}]
    append_jsonl(path, rows)
    append_jsonl(path, [{"keyword": "third", "value": 1}])
    assert read_jsonl(path) == rows + [{"keyword": "third", "value": 1}]
    raw = path.read_bytes()
    assert b"\r\n" not in raw, "JSONL SHALL 使用 LF 行尾（字节级重算一致性前提）"
    assert "pokémon".encode() in raw, "SHALL 是真 utf-8，不是 GBK"


def test_read_jsonl_missing_file_returns_empty(tmp_path: Path) -> None:
    assert read_jsonl(tmp_path / "nope.jsonl") == []


def test_manifest_roundtrip(tmp_path: Path) -> None:
    manifest = {
        "date": "2026-11-26",
        "status": "partial",
        "batches_planned": 300,
        "batches_done": 297,
        "anchor": "weather",
        "schema_version": 1,
        "config_hash": "x" * 64,
    }
    write_manifest(tmp_path, manifest)
    assert read_manifest(tmp_path, "2026-11-26") == manifest
    assert read_manifest(tmp_path, "2026-11-25") is None


def test_manifest_overwrite_same_date(tmp_path: Path) -> None:
    write_manifest(tmp_path, {"date": "2026-11-26", "status": "partial"})
    write_manifest(tmp_path, {"date": "2026-11-26", "status": "complete"})
    assert read_manifest(tmp_path, "2026-11-26")["status"] == "complete"


def test_csv_utf8_no_bom_lf(tmp_path: Path) -> None:
    path = tmp_path / "ranking.csv"
    header = ["keyword", "ratio"]
    rows = [{"keyword": "pokémon", "ratio": 1.5}, {"keyword": "a,b", "ratio": 0.0}]
    write_csv(path, header, rows)
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "CSV SHALL 不写 BOM（git diff 与重算一致性）"
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert text.splitlines()[0] == "keyword,ratio"
    assert '"a,b",0.0' in text
