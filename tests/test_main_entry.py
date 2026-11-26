"""python -m kradar 入口冒烟测试。"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_python_m_kradar_help_exits_zero() -> None:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-m", "kradar", "--help"],
        cwd=ROOT,
        capture_output=True,  # 字节模式，避免 pytest 子进程 text 模式的怪异行为
        env=env,
        check=False,  # 返回码由下方断言检查（要区分非零时的输出内容）
    )
    assert result.returncode == 0
    out = (result.stdout or b"").decode("utf-8", errors="replace")
    assert "usage:" in out
    for command in ("run", "watch", "recompute"):
        assert command in out, f"子命令 {command} SHALL 出现在帮助里"
