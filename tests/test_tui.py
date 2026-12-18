"""画面を疑似端末で動かし、キー操作だけで研究を最後まで進められることを確かめる。

    python tests/test_tui.py

Windows では pywinpty が要る: uv run --no-project --with pywinpty python tests/test_tui.py
"""
import os
import re
import shutil
import sys
import threading
import time
import unicodedata

from test_rail import ENV, LAUNCH, MEASURE, PASS, TMP, WIN, Project, goal, ok
import test_rail

UP, DOWN, RIGHT, LEFT = "\x1b[A", "\x1b[B", "\x1b[C", "\x1b[D"
ENTER, ESC, TAB = "\r", "\x1b", "\t"


class Screen:
    """必要な命令だけを解く、小さな端末。"""

    def __init__(self, rows, cols):
        self.rows, self.cols, self.r, self.c, self.rest = rows, cols, 0, 0, ""
        self.grid = [[" "] * cols for _ in range(rows)]

    def feed(self, text):
        text = self.rest + text
        self.rest = ""
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\x1b":
                m = re.compile(r"\x1b(?:\[([?>]?)([\d;]*)[ -/]*([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()].|[^\[\]()])").match(text, i)
                if not m:
                    self.rest = text[i:]
                    return
                i = m.end()
                if m[3] and not m[1]:
                    self.csi(m[3], [int(x or 0) for x in m[2].split(";")])
                elif m[1] and m[2] == "1049":
                    self.csi("J", [2])
                continue
            i += 1
            if ch == "\r":
                self.c = 0
            elif ch == "\n":
                self.line()
            elif ch == "\b":
                self.c = max(0, self.c - 1)
            elif ch >= " ":
                w = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
                if self.c + w > self.cols:
                    self.c = 0
                    self.line()
                self.grid[self.r][self.c:self.c + w] = [ch] + [""] * (w - 1)
                self.c += w

    def line(self):
        if self.r == self.rows - 1:
            self.grid = self.grid[1:] + [[" "] * self.cols]
        else:
            self.r += 1

    def csi(self, f, n):
        a = n[0]
        if f == "H":
            self.r, self.c = min(max(a, 1), self.rows) - 1, min(max((n + [1])[1], 1), self.cols) - 1
        elif f in "ABCD":
            d = max(a, 1)
            self.r = max(0, min(self.rows - 1, self.r + {"A": -d, "B": d}.get(f, 0)))
            self.c = max(0, min(self.cols - 1, self.c + {"C": d, "D": -d}.get(f, 0)))
        elif f == "K":
            self.grid[self.r][self.c:] = [" "] * (self.cols - self.c)
        elif f == "X":
            self.grid[self.r][self.c:self.c + max(a, 1)] = [" "] * min(max(a, 1), self.cols - self.c)
        elif f == "J":
            if a == 2:
                self.grid = [[" "] * self.cols for _ in range(self.rows)]
            else:
                self.csi("K", [0])
                for r in range(self.r + 1, self.rows):
                    self.grid[r] = [" "] * self.cols

    def text(self):
        return "\n".join("".join(x).rstrip() for x in self.grid)


class Session:
    def __init__(self, project, env, rows=40, cols=90, cmd=None, cwd=None):
        self.screen, self.lock, self.alive = Screen(rows, cols), threading.Lock(), True
        cmd, cwd = cmd or [sys.executable, "rail/rail.py"], cwd or project.root
        env = {**env, "TERM": "xterm-256color"}
        if WIN:
            import winpty
            self.p = winpty.PtyProcess.spawn(cmd, cwd=str(cwd), env=env, dimensions=(rows, cols))
        else:
            import pty
            self.pid, self.fd = pty.fork()
            if self.pid == 0:
                os.chdir(cwd)
                os.execve(cmd[0], cmd, env)
            self.resize(rows, cols)
        threading.Thread(target=self.pump, daemon=True).start()

    def resize(self, rows, cols):
        with self.lock:
            old, self.screen = self.screen.grid, Screen(rows, cols)
            for new, was in zip(self.screen.grid, old):
                new[:] = (was + [" "] * cols)[:cols]
        if WIN:
            self.p.setwinsize(rows, cols)
        else:
            import fcntl
            import struct
            import termios
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def pump(self):
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                data = self.p.read(65536) if WIN else dec.decode(os.read(self.fd, 65536))
            except (OSError, EOFError):
                data = ""
            if not data and (not WIN or not self.p.isalive()):
                self.alive = False
                return
            with self.lock:
                self.screen.feed(data)

    def raw(self, text):
        self.p.write(text) if WIN else os.write(self.fd, text.encode())

    def text(self):
        with self.lock:
            return self.screen.text()

    def wait(self, want, gone=None, limit=30):
        """画面に want が出て（gone が消えて）落ち着くまで待つ。"""
        end = time.time() + limit
        while time.time() < end:
            t = self.text()
            if want in t.replace("\n", "") and not (gone and gone in t):
                time.sleep(0.15)
                if self.text() == t:
                    return True
            time.sleep(0.03)
        raise AssertionError(f"「{want}」が出ません。今の画面:\n{self.text()}")

    def press(self, *keys):
        for k in keys:
            self.raw(k)
            time.sleep(0.12)

    def go(self, label):
        """矢印だけで、label の項目まで動いて Enter を押す。"""
        for _ in range(40):
            if any(x.strip().startswith("> ") and label in x for x in self.text().split("\n")):
                self.press(ENTER)
                return
            self.press(DOWN)
        raise AssertionError(f"「{label}」を選べません。今の画面:\n{self.text()}")

    def closed(self, limit=10):
        end = time.time() + limit
        while self.alive and time.time() < end:
            time.sleep(0.05)
        return not self.alive


def env_with_ai(name, home, code):
    """claude という名前の偽物の AI を、PATH の先頭に置く。"""
    bin_ = TMP / f"{name}-bin"
    bin_.mkdir()
    (bin_ / "ai.py").write_text(code, "utf-8")
    if WIN:
        (bin_ / "claude.cmd").write_text(f'@"{sys.executable}" "{bin_ / "ai.py"}" %*\n')
    else:
        (bin_ / "claude").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{bin_ / "ai.py"}" "$@"\n')
        (bin_ / "claude").chmod(0o755)
    (TMP / home).mkdir(exist_ok=True)
    return {**ENV, "HOME": str(TMP / home), "USERPROFILE": str(TMP / home), "PATH": f"{bin_}{os.pathsep}{ENV['PATH']}"}


AI = '''
import pathlib, subprocess, sys
root = pathlib.Path.cwd()
said = sys.argv[-1] if "-p" not in sys.argv else sys.stdin.buffer.read().decode()
with open("said.txt", "a", encoding="utf-8") as f: f.write(said + "\\n=====\\n")
def rail(*a): subprocess.run([sys.executable, "rail/rail.py", *a], stdin=subprocess.DEVNULL, capture_output=True)
if "準備" in said:
    (root / "rail/checks/g1.py").write_text(%r)
elif "-p" in sys.argv:
    (root / "lab").mkdir(exist_ok=True)
    (root / "lab/a.py").write_text("print(4)")
else:
    print("AI-IS-TALKING", flush=True)
    input()
    rail("ask", "G1", "声の大きさも見ますか")
''' % (MEASURE % "a")


def whole_research():
    print("\nキー操作と AI への指示だけで、研究を終わらせる")
    p = Project("tui", (test_rail.SRC / "goals.toml").read_text("utf-8"))
    env = env_with_ai("tui", "home-tui", AI)
    p.env = env
    s = Session(p, env)
    s.wait("準備中")
    s.go("自分で目標を書く")
    s.wait("新しい目標")
    s.press("声で相槌を打っq", LEFT, "\x7f", "つ", "\x1b[3~", ENTER)
    s.wait("G1 を書く")
    ok("日本語を打って、矢印と Backspace と Delete で直せる", "目標: 声で相槌を打つ" in s.text(), s.text())
    s.press(ENTER)
    s.wait("これなら達成")
    s.press("声で「うん」と言う", ENTER)
    s.wait("例を足す")
    s.go("戻る")
    s.wait("G1 を書く")
    s.go("これは違う")
    s.wait("似ているけれど")
    s.press("\x1b[200~画面の\r\n表示だけ\x1b[201~", ENTER)
    s.wait("例を足す")
    s.press(ESC)
    s.wait("G1 を書く")
    s.go("決め方")
    s.wait("検査コードに合格したら")
    s.go("自動 + 人間")
    s.wait("G1 を書く")
    s.go("保存する")
    s.wait("目標を書く", gone="保存する")
    toml = (p.root / "rail/goals.toml").read_text("utf-8")
    ok("目標がファイルに書かれる。貼り付けの改行で決定にならない", 'goal = "声で相槌を打つ"' in toml and '"画面の' in toml and "表示だけ" in toml
       and 'decide = "auto+human"' in toml and "（ここに" not in toml, toml)
    s.go("戻る")
    s.wait("今 1 個")

    s.go("運用前提を書く")
    s.wait("運用前提")
    s.press("GPU は空いている台を使う", ENTER)
    s.wait("前提を足す")
    ok("画面から運用前提を書ける", "- GPU は空いている台を使う" in (p.root / "rail/PREMISE.md").read_text("utf-8"))
    s.go("戻る")
    s.wait("今 1 件")

    s.go("AI と目標や検査コードを詰める")
    s.wait("AI への指示（準備）")
    s.press("短めに", ENTER)
    s.wait("使う AI")
    s.press(ENTER)
    end = time.time() + 15
    while not (p.root / "rail/checks/g1.py").exists() and time.time() < end:
        time.sleep(0.1)
    s.wait("準備中")
    said = (p.root / "said.txt").read_text("utf-8")
    ok("準備の頼み方と、自分の指示が AI に届く", "言い換えないで" in said and "rail/PREMISE.md" in said and "人間からの指示: 短めに" in said, said)

    s.go("計画を全部見る")
    s.wait("検査コードとデータ")
    ok("計画の画面に、目標と運用前提と検査コードのファイルが並ぶ", "rail/PREMISE.md" in s.text() and "rail/checks/g1.py" in s.text(), s.text())
    s.go("G1 声で相槌を打つ")
    s.wait("これなら達成")
    ok("目標の全文に、検査コードの中身まで出る", "検査コード" in s.text(), s.text())
    s.press(ESC)
    s.wait("検査コードとデータ")
    s.press(ESC)
    s.wait("準備中")

    s.go("中身を見て承認する")
    s.wait("AI に教えないパスフレーズ")
    s.wait("passphrase")
    s.press(PASS + ENTER)
    s.wait("again")
    s.press(PASS + ENTER)
    s.wait("署名する")
    s.press("\x1b[F")
    s.wait("答えを出す条件")
    ok("署名の前に、中身と見ることが出る。最初は「やめる」にいる", "[ やめる ]" in s.text(), s.text())
    s.press(ENTER)
    s.wait("やめました")
    ok("やめれば何も変わらない", p.ai("status")[0] == 2)
    s.press(ENTER)
    s.wait("準備中")
    s.go("中身を見て承認する")
    s.wait("署名する")
    s.press("\x1b[F", RIGHT, ENTER)
    s.wait("passphrase")
    s.press("wrong" + ENTER)
    s.wait("パスフレーズが違います")
    ok("パスフレーズを間違えたら、もう一度打たせてくれる", "あと 2 回" in s.text(), s.text())
    s.press("wrong" + ENTER)
    s.wait("あと 1 回")
    s.press("wrong" + ENTER)
    s.wait("署名されなかった")
    ok("間違え続ければ、画面に戻って理由が出る", True)
    s.press(ENTER)
    s.wait("準備中")
    s.go("中身を見て承認する")
    s.wait("署名する")
    s.press("\x1b[F", RIGHT, ENTER)
    s.wait("passphrase")
    s.press("wrong" + ENTER)
    s.wait("パスフレーズが違います")
    s.press(PASS + ENTER)
    s.wait("承認しました")
    s.press(ENTER)
    s.wait("達成 0/1")
    ok("承認まで画面だけで終わる", p.ai("status")[0] == 0, p.ai("status")[1])

    s.go("AI に指示して")
    s.wait("AI への指示")
    s.press(ENTER)
    s.wait("進め方")
    s.press(ENTER)
    s.wait("使う AI")
    s.press(ENTER)
    s.wait("AI-IS-TALKING")
    s.press("ok" + ENTER)
    s.wait("質問に答える")
    ok("AI を閉じると画面に戻り、AI の質問が「あなたの番」に出る", "あなたの番" in s.text() and "声の大きさも見ますか" in s.text(), s.text())
    s.go("質問に答える")
    s.wait("の質問に答える")
    s.press("見ない", ESC)
    s.wait("達成 0/1")
    s.go("質問に答える")
    s.wait("> 見ない")
    ok("途中でやめても、打った文は残る", True)
    s.press(ENTER)
    s.wait("署名する")
    s.press(RIGHT, ENTER)
    s.wait("passphrase")
    s.press(PASS + ENTER)
    s.wait("回答を残しました")
    s.press(ENTER)
    s.wait("達成 0/1")
    ok("答えると保留が解ける", "[未達] G1" in s.text(), s.text())

    s.go("AI に指示して")
    s.wait("AI への指示")
    s.press("4 を目指して", ENTER)
    s.wait("進め方")
    s.press(DOWN, ENTER)
    s.wait("自走の回数")
    s.press("\x15", "3", ENTER)
    s.wait("使う AI")
    ok("自走では、許可の範囲がわかるコマンドを見せる", "--permission-mode auto" in s.text(), s.text())
    s.press(ENTER)
    s.wait("Enter で画面に戻ります")
    said = (p.root / "said.txt").read_text("utf-8").split("=====")[2:-1]
    ok("自走でも指示が届き、進められる目標がなくなれば止まる", len(said) == 1 and "人間からの指示: 4 を目指して" in said[0] and "今の状態" in said[0], said)
    s.press(ENTER)
    s.wait("確かめる: G1")
    s.go("確かめる: G1")
    s.wait("達成と認める")
    s.go("採点基準・検査コードを見る")
    s.wait("G1 全文")
    ok("目標の画面から、採点基準と検査コードを直接見られる", "rail/checks/g1.py" in s.text(), s.text())
    s.press(ESC)
    s.wait("達成と認める")
    s.go("この目標だけ今すぐ検査する")
    s.wait("検査の出力")
    ok("目標単体の検査で、合格しても生出力が出る", "score=4" in s.text(), s.text())
    s.press(ENTER)
    s.wait("達成と認める")
    s.go("理由を付けて未達に戻す")
    s.wait("未達に戻す理由")
    s.press("声が小さい", ENTER)
    s.wait("署名する")
    s.press(RIGHT, ENTER)
    s.wait("passphrase")
    s.press(PASS + ENTER)
    s.wait("[未達] G1")
    s.press(ENTER)
    s.wait("あなたが戻した理由")
    ok("理由を付けて戻せる", "声が小さい" in s.text(), s.text())
    p.ai("review", "G1", "大きくした")
    s.wait("大きくした")
    ok("ほかの端末で AI が進めると、開いたままの画面に出る", "[人間確認待ち] G1" in s.text(), s.text())
    s.go("達成と認める")
    s.wait("署名する")
    s.press(RIGHT, ENTER)
    s.wait("passphrase")
    s.press(PASS + ENTER)
    s.wait("[達成] G1")
    s.press(ENTER)
    s.wait("> 理由を付けて" if "> 理由" in s.text() else "この目標について")
    s.press(ESC)
    s.wait("達成 1/1")
    ok("全部キー操作で、達成まで終わる", "すべて達成" in p.ai("status")[1], s.text())

    p.write("rail/goals.toml", (p.root / "rail/goals.toml").read_text("utf-8") + goal("G2", "自分から話しかける", "human"))
    s.wait("rail/ の変更")
    ok("AI が目標を足すと、どの目標かが出る", "G2 を足した" in s.text(), s.text())
    p.write("rail/docs/x.md", "a")
    s.go("rail/ の変更")
    s.wait("rail/docs/x.md")
    s.wait("違いを見て")
    s.go("承認した姿に戻す")
    s.wait("件、承認した姿に戻しました")
    s.press(ENTER)
    s.wait("達成 1/1", gone="rail/ の変更")
    ok("rail/ の変更も、画面から戻せる", not (p.root / "rail/docs/x.md").exists() and "G2" not in (p.root / "rail/goals.toml").read_text("utf-8"))
    s.press("q")
    ok("q で終わる", s.closed(), s.text())


def keys():
    print("\nキーの決まり")
    p = Project("keys", goal("G1", "一つ目", "human") + goal("G2", "二つ目", "human"))
    p.env = ENV
    p.human("approve")
    s = Session(p, ENV)

    def at():
        s.wait("railsearch")
        return next(x.strip() for x in s.text().split("\n") if x.strip().startswith("> "))

    ok("最初は一番上にいる", "G1" in at(), s.text())
    s.press(DOWN)
    ok("下", "G2" in at())
    s.press(UP, UP)
    ok("上。端から反対側へ回る", "終了" in at(), at())
    s.press(TAB)
    ok("Tab は下と同じ", "G1" in at())
    s.press("\x1b[Z")
    ok("Shift+Tab は上と同じ", "終了" in at())
    s.press("\x1b[H")
    ok("Home", "G1" in at())
    s.press("\x1b[F")
    ok("End", "終了" in at())
    s.press("\x1b[H")
    for name, seq in {"矢印（別の形）": "\x1bOB", "Ctrl+矢印": "\x1b[1;5B"}.items():
        s.press("\x1b[H", seq)
        ok(f"{name}でも動く", "G2" in at(), at())
    s.press("\x1b[H", "\x1b", "\x1b[H")
    s.raw("\x1b")
    time.sleep(0.01)
    s.raw("[B")
    time.sleep(0.2)
    ok("矢印の信号が途中で切れて届いても、Esc に化けない", "G2" in at(), at())
    s.press("\x1b[H", "\x1b[15~", "\x1b[[A", "\x1bx", "\x01x", "\x1b[200~qqq\x1b[201~", "\x1a", "z", "あ")
    ok("決まりにないキー（F5、Alt+x、貼り付け、Ctrl+Z、文字）は何もしない", "G1" in at() and s.alive, at())
    s.press(ESC, LEFT)
    ok("最初の画面の Esc と ← では終わらない", "G1" in at() and s.alive)
    s.press("?")
    s.wait("一覧の画面")
    s.press(ESC)
    s.wait("目標")
    s.press(RIGHT)
    s.wait("達成と認める")
    ok("→ で開く", "G1" in s.text())
    s.press(LEFT)
    ok("← で戻る", "G1" in at())
    s.press(ENTER)
    s.wait("達成と認める")
    s.press("q")
    ok("奥の画面の q は、終了ではなく戻る", "G1" in at() and s.alive)
    s.press(ENTER)
    s.wait("達成と認める")
    s.go("理由を付けて")
    s.wait("未達に戻す理由")
    s.press("q?")
    s.wait("> q?")
    ok("文を打つ画面では、q や ? も文字になる", True)
    s.press("\x15", ENTER)
    s.wait("空にはできません")
    s.press("\x03")
    s.wait("達成と認める", gone="空には")
    ok("文を打つ画面の Ctrl+C は、取り消すだけ", s.alive)
    for rows, cols in ((24, 80), (30, 140), (8, 30), (40, 90)):
        s.resize(rows, cols)
        time.sleep(1.5)
        wide = max(sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in x) for x in s.text().split("\n"))
        ok(f"{cols}x{rows} に変えても崩れない", "達成と認める" in s.text() and wide <= cols, s.text())
    s.press("\x03")
    ok("Ctrl+C でどこからでも終わる", s.closed(), s.text())

    c, o = p.ai()
    ok("AI が引数なしで動かしても、画面は開かず使い方が出る", c == 2 and "usage" in o, o)

    print("\n動いている間のキー")
    p = Project("slow", goal("G1", "遅い", check="python rail/checks/a.py"), {"rail/checks/a.py": "import time, os\ntime.sleep(3 if os.path.exists('slow') else 0)\nraise SystemExit(1)\n"})
    p.env = ENV
    p.human("approve")
    p.write("slow", "")
    s = Session(p, ENV)
    s.wait("達成 0/1")
    s.go("今すぐ検査する")
    s.wait("動いています")
    s.press("\x03")
    s.wait("中断しました")
    ok("検査を Ctrl+C で止めて、画面に戻れる", s.alive)
    s.press(ENTER)
    s.wait("達成 0/1")
    s.go("今すぐ検査する")
    s.wait("動いています")
    s.press("q", "q", DOWN, ENTER)
    s.wait("進められる目標: G1")
    time.sleep(0.5)
    ok("動いている間に打ったキーで、後の画面が動かない", s.alive and "戻る ]" in s.text(), s.text())
    s.press(ENTER)
    s.wait("達成 0/1")
    s.press("q")
    ok("終わる", s.closed())

    s = Session(p, ENV, cmd=[sys.executable, "-c", LAUNCH], cwd=p.root / "rail/docs")
    s.wait("達成 0/1")
    s.press("\x03")
    ok("`rail` でも画面が開き、Ctrl+C で終わる", s.closed(), s.text())

    if not WIN:
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(p.root)
            os.execve("/bin/sh", ["sh", "-c", f'stty -a; "{sys.executable}" rail/rail.py; echo CODE=$?; stty -a; echo FINISHED'], {**ENV, "TERM": "xterm"})
        out = b""
        while b"FINISHED\r" not in out:
            if "達成 0/1".encode() in out and b"CODE" not in out and b"|sent|" not in out:
                os.write(fd, b"\x03")
                out += b"|sent|"
            try:
                out += os.read(fd, 65536)
            except OSError:
                break
        before, after = out.split(b"\x1b[?1049h")[0].replace(b"\x1b]11;?\x1b\\", b""), out.split(b"CODE=0")[-1].split(b"FINISHED")[0]
        ok("終わった後、端末の設定が元どおり", before.split() == after.split() and b"\x1b[?1049l" in out, (before, after))


def theme():
    print("\n配色")
    sys.path.insert(0, str(test_rail.ROOT / "rail")) if hasattr(test_rail, "ROOT") else sys.path.insert(0, "rail")
    import tui
    old = os.environ.get("RAIL_THEME")
    try:
        os.environ["RAIL_THEME"] = "light"
        ok("白い端末と指定すれば、白い端末用の配色になる", tui.is_light_background())
        tui.set_theme(True)
        sel, norm = tui.paint("x", "btn_sel"), tui.paint("x", "ink")
        ok("白い端末では、選んだボタンは暗い面に明るい文字、ふつうの文字は濃い", "48;5;235" in sel and "38;5;232" in norm, (sel, norm))
        os.environ["RAIL_THEME"] = "dark"
        ok("黒い端末と指定すれば、そちらになる", not tui.is_light_background())
        os.environ.pop("RAIL_THEME")
        os.environ["COLORFGBG"] = "0;15"
        ok("RAIL_THEME がなければ COLORFGBG で決める", tui.is_light_background())
    finally:
        tui.set_theme(False)
        os.environ.pop("COLORFGBG", None)
        if old is not None:
            os.environ["RAIL_THEME"] = old


if __name__ == "__main__":
    for f in (sys.stdout, sys.stderr):
        f.reconfigure(encoding="utf-8")
    try:
        theme()
        whole_research()
        keys()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{'すべて期待どおり' if not test_rail.failures else f'{test_rail.failures} 件が期待と違う'}")
    raise SystemExit(bool(test_rail.failures))
