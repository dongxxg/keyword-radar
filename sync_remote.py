"""keyword-radar 就地发布：本目录自身就是 GitHub 仓库（dongxxg/keyword-radar）。

流程：pull --rebase 拉平远端（GHA 会提交数据）→ add → commit → push。
raw 行级冲突极罕见（两边按批次追加不同日期）；真出现冲突时：
git rebase --abort 后手动核对 data/raw/*.jsonl 再重跑。

用法：cd keyword-radar && .venv/Scripts/python sync_remote.py "提交说明"
"""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    message = sys.argv[1] if len(sys.argv) > 1 else "sync: update"
    try:
        subprocess.run(
            ["git", "pull", "--rebase", "origin", "master"], check=True
        )
    except subprocess.CalledProcessError:
        print(
            "pull --rebase 失败（多为 raw 文件冲突）。"
            "处理：git rebase --abort → 手动核对 data/raw/*.jsonl → 重跑本脚本",
            file=sys.stderr,
        )
        return 1
    subprocess.run(["git", "add", "-A"], check=True)
    staged = subprocess.run(
        ["git", "diff", "--cached", "--quiet"], check=False
    ).returncode
    if staged != 0:
        subprocess.run(["git", "commit", "-m", message], check=True)
    subprocess.run(["git", "push", "origin", "master"], check=True)
    print("已发布到 github.com/dongxxg/keyword-radar master")
    return 0


if __name__ == "__main__":
    sys.exit(main())
