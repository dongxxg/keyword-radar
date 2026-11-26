"""同步 keyword-radar 到独立 GitHub 仓库（dongxxg/keyword-radar，master 分支）。

约定：本地工作区是代码与数据的权威副本。
- 远端 GHA 产生的 raw 行按 (batch_id, keyword, date) 并集合并回本地（防双边采集互覆）
- 其余文件一律以本地为准（镜像覆盖 + 删除多余）
- 合并过 raw 的月份自动 recompute 重建派生文件

用法：cd keyword-radar && .venv/Scripts/python sync_remote.py "提交说明"
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REMOTE = "git@github.com:dongxxg/keyword-radar.git"
BRANCH = "master"
IGNORE = shutil.ignore_patterns(
    ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".coverage", "*.egg-info"
)


def run(cmd: list[str], cwd: Path | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, check=True)


def line_key(line: str) -> tuple[str, str, str] | None:
    """raw 行去重键：(batch_id, keyword, date)。坏行返回 None。"""
    try:
        row = json.loads(line)
        return (str(row["batch_id"]), str(row["keyword"]), str(row["date"]))
    except Exception:  # noqa: BLE001 —— 容忍半行损坏
        return None


def merge_remote_raw(cache: Path, src: Path) -> set[str]:
    """远端独有 raw 行并入本地；返回发生合并的月份集合。"""
    merged: set[str] = set()
    remote_raw_dir = cache / "data" / "raw"
    if not remote_raw_dir.exists():
        return merged
    for remote_file in sorted(remote_raw_dir.glob("*.jsonl")):
        local_file = src / "data" / "raw" / remote_file.name
        local_lines: set[tuple[str, str, str]] = set()
        if local_file.exists():
            for line in local_file.read_text(encoding="utf-8").splitlines():
                key = line_key(line)
                if key:
                    local_lines.add(key)
        remote_only: list[str] = []
        for line in remote_file.read_text(encoding="utf-8").splitlines():
            key = line_key(line)
            if key and key not in local_lines:
                remote_only.append(line)
        if remote_only:
            local_file.parent.mkdir(parents=True, exist_ok=True)
            with local_file.open("a", encoding="utf-8", newline="\n") as fh:
                for line in remote_only:
                    fh.write(line + "\n")
            merged.add(remote_file.stem)
            print(f"merged {len(remote_only)} remote-only row(s) into {remote_file.name}")
    return merged


def mirror_delete(cache: Path, src: Path) -> None:
    """删除缓存仓库中本地已不存在的文件（.git 除外）。"""
    for path in sorted(cache.rglob("*"), reverse=True):
        if ".git" in path.parts:
            continue
        rel = path.relative_to(cache)
        if path.is_file() and not (src / rel).exists():
            path.unlink()
        elif path.is_dir() and not any(path.iterdir()):
            path.rmdir()


def main() -> int:
    message = sys.argv[1] if len(sys.argv) > 1 else "sync: update from workspace"
    src = Path.cwd()
    if (src / "kradar").exists() and (src / "sync_remote.py").exists():
        pass  # 确认在 keyword-radar 根目录
    else:
        print("请在 keyword-radar 目录下运行", file=sys.stderr)
        return 1
    cache = src.parent / ".remote-sync" / "keyword-radar"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if not (cache / ".git").exists():
        run(["git", "clone", "--depth", "1", "--branch", BRANCH, REMOTE, str(cache)])
    run(["git", "fetch", "origin", BRANCH], cwd=cache)
    run(["git", "reset", "--hard", f"origin/{BRANCH}"], cwd=cache)

    merged_months = merge_remote_raw(cache, src)

    shutil.copytree(src, cache, dirs_exist_ok=True, ignore=IGNORE)
    mirror_delete(cache, src)

    for month in sorted(merged_months):
        run([sys.executable, "-m", "kradar", "recompute", "--month", month], cwd=src)

    run(["git", "add", "-A"], cwd=cache)
    staged = subprocess.run(
        ["git", "diff", "--cached", "--quiet"], cwd=cache, check=False
    ).returncode
    if staged == 0:
        print("无变更，跳过提交")
        return 0
    run(["git", "commit", "-m", message], cwd=cache)
    run(["git", "push", "origin", BRANCH], cwd=cache)
    print(f"pushed to {REMOTE.split('/')[-1]}:{BRANCH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
