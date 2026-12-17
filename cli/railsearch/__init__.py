"""`rail` コマンド。今いるフォルダから上へ rail/rail.py を探して動かす。

本体は研究ごとの rail/rail.py で、ここは探して渡すだけ。`rail` は `python rail/rail.py` と同じ。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path


def find(start):
    for d in (start, *start.parents):
        if (d / "rail" / "rail.py").is_file():
            return d / "rail" / "rail.py"
    return None


def python():
    """`python rail/rail.py` と打ったときと同じ Python。検査コードもこれで動くので、研究の環境（venv など）が使われる。"""
    for name in ("python", "python3") if os.name == "nt" else ("python3", "python"):
        exe = shutil.which(name)
        try:
            if exe and subprocess.run([exe, "-c", "import sys; sys.exit(sys.version_info < (3, 11))"], timeout=20,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                return exe
        except (OSError, subprocess.TimeoutExpired):
            pass
    return sys.executable


def main():
    try:
        script = find(Path.cwd())
    except OSError:
        script = None
    if script is None:
        print("ここにも上のフォルダにも rail/rail.py がありません。研究のフォルダで動かしてください。\n"
              "新しく始めるなら https://github.com/yub4-arema/railsearch をテンプレートにしてリポジトリを作ります。", file=sys.stderr)
        return 2
    cmd = [python(), str(script), *sys.argv[1:]]
    if os.name != "nt":
        os.execv(cmd[0], cmd)
    p = subprocess.Popen(cmd)
    while True:
        try:
            return p.wait()
        except KeyboardInterrupt:
            pass  # Ctrl+C は rail.py が受け取る
