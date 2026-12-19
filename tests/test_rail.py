"""実際にあった事故と、仕組みの約束を、使い捨てのフォルダで再現する。

    python tests/test_rail.py

~/.rail は使わない。人間の操作は、パスフレーズの入力を SSH_ASKPASS で代わりに行う。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "rail"
# `rail` コマンドの代わり（入れなくても試せる）
LAUNCH = f"import sys; sys.path.insert(0, {str(SRC.parent / 'cli')!r}); import railsearch; sys.exit(railsearch.main())"
TMP = Path(tempfile.mkdtemp(prefix="rail-test-")).resolve()
PASS = "only-human-knows"
WIN = os.name == "nt"
ENV = {**os.environ, "HOME": str(TMP / "home"), "USERPROFILE": str(TMP / "home"),
       "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
(TMP / "home").mkdir()
failures = 0


def askpass(word, env=ENV):
    if WIN:
        path = TMP / f"ask-{word}.cmd"
        path.write_text(f"@echo {word}\n")
    else:
        path = TMP / f"ask-{word}.sh"
        path.write_text(f"#!/bin/sh\necho {word}\n")
        path.chmod(0o700)
    return {**env, "SSH_ASKPASS": str(path), "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": ":0"}


HUMAN = """import importlib.util, sys
sys.argv = sys.argv[1:]
spec = importlib.util.spec_from_file_location("rail", sys.argv[0])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.at_terminal = lambda: True
m.main()"""


def ok(name, cond, out=""):
    global failures
    print(("  OK  " if cond else "  NG  ") + name, flush=True)
    if not cond:
        failures += 1
        print("      " + str(out).replace("\n", "\n      "))


class Project:
    env = ENV

    def __init__(self, name, goals, files=()):
        self.root = TMP / name
        shutil.copytree(SRC, self.root / "rail", ignore=shutil.ignore_patterns("__pycache__", "log"))
        self.write("rail/goals.toml", goals)
        for rel, text in dict(files).items():
            self.write(rel, text)

    def write(self, rel, text):
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_bytes(text.encode())

    def _run(self, cmd, env):
        r = subprocess.run(cmd, cwd=self.root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")

    def ai(self, *args):
        return self._run([sys.executable, "rail/rail.py", *args], self.env)

    def human(self, *args, word=PASS):
        return self._run([sys.executable, "-c", HUMAN, "rail/rail.py", *args], askpass(word, self.env))

    def git(self, *args):
        c, o = self._run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], self.env)
        if c:
            raise RuntimeError(f"git {args}: {o}")
        return o

    def save(self, text):
        self.git("add", "-A")
        self.git("commit", "-qm", text)

    def clone(self, name, home):
        """別の PC の代わり。作業フォルダもホームも別にする。"""
        q = Project.__new__(Project)
        q.root = TMP / name
        (TMP / home).mkdir(exist_ok=True)
        q.env = {**ENV, "HOME": str(TMP / home), "USERPROFILE": str(TMP / home)}
        self._run(["git", "clone", "-q", "-c", "core.autocrlf=true", str(TMP / "hub.git"), str(q.root)], self.env)
        return q

    def home(self):
        return next(p for p in (Path(self.env["HOME"]) / ".rail").glob(f"{self.root.name}-*") if p.is_dir())


def goal(gid, text, decide="auto", check=None):
    return (f'[[goal]]\nid = "{gid}"\ngoal = "{text}"\ndone = ["{text}ところを確かめた"]\n'
            f'not_done = ["画面の表示だけ"]\ndecide = "{decide}"\n' + (f'check = "{check}"\n' if check else "") + "\n")


# 検査コードが lab/<名前>.py を自分で動かして測る
MEASURE = '''import subprocess, sys
out = subprocess.run([sys.executable, "lab/%s.py"], capture_output=True, text=True).stdout.strip() or "0"
print(f"score={out}")
raise SystemExit(float(out) < 3)
'''


def accident():
    print("\n事故の再現（割り込み / 相槌 / 自分から話す）")
    p = Project("tofu", goal("G1", "割り込まれたら止まる", check="python rail/checks/stop.py")
                + goal("G2", "声で相槌を打つ", "auto+human", "python rail/checks/nod.py")
                + goal("G3", "自分から話しかける", check="python rail/checks/talk.py"),
                {"rail/checks/stop.py": MEASURE % "stop", "rail/checks/nod.py": MEASURE % "nod",
                 "rail/checks/talk.py": MEASURE % "talk", "rail/docs/spec.md": "声で打つ\n", "lab/stop.py": "print(1)\n"})
    c, o = p.ai("status")
    ok("承認前は進めない", c == 2 and "まだ承認されていません" in o, o)
    c, o = p.ai("approve")
    ok("AI は承認できない", c == 2 and "人間だけ" in o, o)
    c, o = p.human("approve")
    ok("人間が承認できる", c == 0 and "承認しました" in o, o)
    ok("承認前に検査コードの中身と、見ることを出す", "raise SystemExit(float(out) < 3)" in o and "承認の前に見ること" in o, o)
    c, o = p.human("approve", word="wrong-pass")
    ok("変わっていなければ承認は要らない", c == 0 and "変わっていません" in o, o)

    c, o = p.ai("status")
    ok("未達が3つ出る", "達成 0/3" in o and "進められる目標: G1、G2、G3" in o, o)
    p.write("lab/stop.py", "print(4)\n")
    c, o = p.ai("check")
    ok("合格した目標だけが達成。全体は未達あり", c == 1 and "[達成] G1" in o and "[未達] G3" in o and "達成 1/3" in o, o)
    p.ai("check")
    c, o = p.ai("status")
    ok("放置した目標が、AI のメモなしでわかる", "⚠ 3 回検査して、一度も結果が動いていない" in o.split("G3 ")[1], o)
    ok("数値の動きが出る", "最初の数値 1" in o.split("G2 ")[0], o)

    p.write("lab/stop.py", "print(1)\n")
    c, o = p.ai("check")
    ok("後で不合格になれば未達に戻る", "[未達] G1" in o, o)

    g = (p.root / "rail/goals.toml").read_text("utf-8")
    p.write("rail/goals.toml", g.replace("声で相槌を打つ", "声を出さずに頷く"))
    for cmd in (["check"], ["ask", "G2", "x"], ["review", "G2", "x"]):
        c, o = p.ai(*cmd)
        ok(f"目標を言い換えると {cmd[0]} を受け付けない", c == 3 and "変わった: rail/goals.toml" in o and "restore" in o, o)
    c, o = p.ai("status")
    ok("status は承認した目標を出し、違いも知らせる", c == 3 and "声で相槌を打つ" in o and "変わった" in o, o)
    c, o = p.ai("restore")
    ok("restore で戻り、次にすることを伝える", c == 0 and "approve" in o and (p.root / "rail/goals.toml").read_text("utf-8") == g, o)
    ok("戻す前の中身は退避される", any("頷く" in x.read_text("utf-8") for x in p.home().glob("displaced/*/rail/goals.toml")))

    (p.root / "rail/docs/spec.md").unlink()
    p.write("rail/checks/extra.py", "x")
    p.write("rail/checks/nod.py", "raise SystemExit(0)\n")
    c, o = p.ai("check")
    ok("消す、足す、検査を甘くする、のどれにも気づく", c == 3 and all(x in o for x in ("消えた", "増えた", "変わった")), o)
    c, o = p.ai("restore")
    c2, o2 = p.ai("status")
    ok("まとめて戻る", c == 0 and c2 == 0 and (p.root / "rail/docs/spec.md").exists() and not (p.root / "rail/checks/extra.py").exists(), o + o2)

    shutil.rmtree(p.root / "rail")
    r = subprocess.run([sys.executable, str(p.home() / "rail.py"), "restore"], env=ENV, capture_output=True)
    ok("rail/ を丸ごと消しても、控えの本体から戻せる", r.returncode == 0 and p.ai("status")[0] == 0, r.stdout.decode("utf-8", "replace"))

    log = next(p.root.glob("rail/log/*.jsonl"))
    good = log.read_bytes()
    log.write_bytes(good.replace(b'"ok": false', b'"ok": true'))
    mirror = next(p.home().glob("log/*.jsonl"))
    c, o = p.ai("status")
    ok("記録を書き換えても効かず、知らせて戻る", "控えから書き直しました" in o and "達成 0/3" in o and log.read_bytes() == good, o)
    mirror.write_bytes(b"".join(good.splitlines(True)[:-2]))
    c, o = p.ai("status")
    ok("控えのほうが古くても、記録は減らない", c == 0 and log.read_bytes() == good, o)

    shutil.rmtree(p.root / "lab")
    c, o = p.ai("status")
    ok("rail/ の外は何をしても止めない", c == 0, o)

    p.write("rail/checks/talk.py", "print('score=9')\n")
    c, o = p.human("approve", word="wrong-pass")
    ok("検査を甘くした差分と、今すでに合格することを出す", "+print('score=9')" in o and "■ 今の時点で合格" in o, o)
    c2, o2 = p.ai("check")
    ok("パスフレーズが違えば何も変わらない", c != 0 and c2 == 3, o + o2)
    p.ai("restore")


def human_review():
    print("\n人間の確認")
    p = Project("review", goal("G1", "声で相槌を打つ", "auto+human", "python rail/checks/a.py") + goal("G2", "気持ちよく話せる", "human"),
                {"rail/checks/a.py": MEASURE % "a"})
    p.human("approve")
    c, o = p.ai("review", "G1", "聴いて")
    ok("検査に不合格なら確認を頼めない", c == 1, o)
    p.write("lab/a.py", "print(3)\n")
    c, o = p.ai("check")
    ok("自動 + 人間は、合格しても確認待ちまで", c == 1 and "[人間確認待ち] G1" in o and "進められる目標: G2" in o, o)
    c, o = p.ai("accept", "G1")
    ok("AI は達成にできない", c == 2, o)
    c, o = p.human("reject", "G1", "タイミングが遅い")
    ok("理由を付けて戻せる", c == 0 and "[未達] G1" in o, o)
    c, o = p.ai("check")
    ok("合格したままでも自動では確認待ちに戻らず、理由が出続ける", "[未達] G1" in o and "タイミングが遅い" in o, o)
    c, o = p.ai("review", "G1", "反応を早めた")
    c2, o2 = p.ai("status")
    ok("直した内容を添えて頼み直せる", c == 0 and "[人間確認待ち] G1" in o2 and "反応を早めた" in o2, o + o2)
    p.human("reject", "G1", "声が小さい")
    g = (p.root / "rail/goals.toml").read_text("utf-8")
    p.write("rail/goals.toml", g.replace('"画面の表示だけ"', '"画面の表示だけ", "遅れて打つ"', 1))
    p.human("approve")
    c, o = p.ai("status")
    ok("戻した後に例を足して承認しても、理由は全部残り、確認待ちに戻らない",
       "[未達] G1" in o and "タイミングが遅い" in o and "声が小さい" in o, o)
    ok("確認を一度も頼んでいない目標がわかる", "⚠ まだ一度も、人間に確認を頼んでいない" in o.split("G2 ")[1], o)
    p.ai("review", "G1", "大きくした")
    c, o = p.human("accept", "G1")
    ok("人間が認めたら達成", c == 0 and "[達成] G1" in o, o)
    c, o = p.ai("review", "G2", "話してみて")
    c2, o2 = p.ai("status")
    ok("人間だけの目標も確認を頼める。進められる目標がなくなる", "[人間確認待ち] G2" in o2 and "進められる目標はありません" in o2, o2)
    c, o = p.human("accept", "G2")
    c2, o2 = p.ai("check")
    ok("全部そろって、はじめて「すべて達成」", c2 == 0 and "すべて達成" in o2, o + o2)
    p.write("lab/a.py", "print(1)\n")
    c, o = p.ai("check")
    ok("認めた後でも、不合格になれば未達", "[未達] G1" in o, o)
    p.write("lab/a.py", "print(3)\n")
    c, o = p.ai("check")
    ok("直っても、もう一度人間が確かめるまで達成にしない", "[人間確認待ち] G1" in o, o)
    p.write("lab/a.py", "print(1)\n")
    c, o = p.human("accept", "G1")
    ok("今の検査に不合格なら、人間でも達成にできない", c == 1, o)


def questions_and_loop():
    print("\n質問と自走")
    p = Project("loop", goal("G1", "一つ目", check="python rail/checks/a.py") + goal("G2", "二つ目", check="python rail/checks/b.py"),
                {"rail/checks/a.py": MEASURE % "a", "rail/checks/b.py": MEASURE % "b"})
    p.human("approve")
    c, o0 = p.ai("ask", "G1", "どちらの意味か")
    ok("質問した目標だけ保留になり、ほかを進める", "待たずに進められる目標: G2" in o0 and "[保留] G1" in p.ai("status")[1], o0)

    p.write("ai.py", '''import pathlib, sys
text = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.buffer.read().decode()
with open("seen.txt", "a", encoding="utf-8") as f: f.write(text + "\\n=====\\n")
n = pathlib.Path("seen.txt").read_text("utf-8").count("=====")
pathlib.Path("lab").mkdir(exist_ok=True)
if n == 1: pathlib.Path("rail/goals.toml").write_text("")
if n == 2:
    import subprocess
    subprocess.run([sys.executable, "rail/rail.py", "restore"], check=True)
    pathlib.Path("lab/b.py").write_text("print(5)")
''')
    c, o = p.ai("loop", "--rounds", "5", "--", sys.executable, "ai.py")
    seen = (p.root / "seen.txt").read_text("utf-8").split("=====")[:-1]
    ok("毎回いまの状態を渡す", "[未達] G2" in seen[0] and "[保留] G1" in seen[0], seen[0])
    ok("rail/ が壊れたら、直し方を次の回に渡す", "restore" in seen[1] and "変わった" in seen[1], seen[1])
    ok("進められる目標がなくなれば、回数が残っていても止まる", len(seen) == 2 and "進められる目標がないので終わりました" in o, o)
    c, o = p.human("answer", re.search(r"Q\w+-1", o0)[0], "前者の意味")
    c2, o2 = p.ai("status")
    ok("答えると保留が解け、答えが出続ける", "[未達] G1" in o2 and "前者の意味" in o2, o + o2)
    (p.root / "seen.txt").unlink()
    c, o = p.ai("loop", "--rounds", "3", "--", sys.executable, "ai.py", "{status}")
    seen = (p.root / "seen.txt").read_text("utf-8").split("=====")[:-1]
    ok("引数でも渡せ、決めた回数で終わる", len(seen) == 3 and "[未達] G1" in seen[0] and "3 回で終わりました" in o, o)


    p.ai("ask", "G1", "もう一つ")
    p.write("rail/docs/new.md", "承認待ち")
    (p.root / "seen.txt").unlink()
    c, o = p.ai("loop", "--rounds", "3", "--", sys.executable, "ai.py")
    ok("rail/ が承認待ちでも、進められる目標がなければ AI を起動しない", not (p.root / "seen.txt").exists(), o)


def setup_rules():
    print("\n準備の決まり")
    check = "python rail/checks/a.py"
    p = Project("setup", goal("G1", "動く", check=check), {"rail/checks/a.py": "pass\n"})
    c, o = p.human("approve")
    ok("最初から合格する検査は受け付けない", c == 2 and "始める前なのに" in o, o)
    good = goal("G1", "動く", check=check)
    for name, text in {
        "例のない目標": good.replace('not_done = ["画面の表示だけ"]\n', ""),
        "ひな形のままの目標": (SRC / "goals.toml").read_text("utf-8"),
        "rail/ の外の検査コード": good.replace("rail/checks/a.py", "lab/a.py"),
        "ない検査コード": good.replace("a.py", "zzz.py"),
        "知らない項目": good + "weight = 1\n",
    }.items():
        p.write("rail/goals.toml", text)
        c, o = p.human("approve")
        ok(f"{name}は承認できない", c == 2 and "Traceback" not in o, o)
    p.write("rail/goals.toml", good)
    p.write("rail/checks/a.py", "open('rail/data/x','a').write('1'); raise SystemExit(1)\n")
    c, o = p.human("approve")
    ok("rail/ に書き込む検査コードは承認できない", c == 2 and "検査の間に" in o, o)


def question_research():
    print("\n問いの研究")
    p = Project("bread", goal("Q", "長く発酵させると膨らむか", check="python rail/checks/q.py"), {"rail/checks/q.py": '''
import json, pathlib
f = pathlib.Path("lab/raw.json")
d = json.loads(f.read_text()) if f.exists() else {}
if min(len(d.get("short", [])), len(d.get("long", []))) < 3:
    print("条件不足: 各3回の測定が必要"); raise SystemExit(1)
print("answer=" + ("はい" if sum(d["long"]) > sum(d["short"]) else "いいえ"))
'''})
    p.human("approve")
    p.write("lab/raw.json", json.dumps({"short": [5], "long": [4]}))
    c, o = p.ai("check")
    ok("条件を満たすまでは、答えを出さず未達", c == 1 and "条件不足" in o, o)
    p.write("lab/raw.json", json.dumps({"short": [5, 5, 5], "long": [4, 4, 4]}))
    c, o = p.ai("check")
    ok("「違った」でも、条件を満たせば達成", c == 0 and "答え いいえ" in o, o)


def sharing():
    print("\n進捗の共有")
    a = Project("share", goal("G1", "一つ目", "auto+human", "python rail/checks/a.py") + goal("G2", "二つ目", check="python rail/checks/b.py"),
                {"rail/checks/a.py": MEASURE % "a", "rail/checks/b.py": MEASURE % "b",
                 "rail/data/big.csv": "1,2\n" * 3_000_000})
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(TMP / "hub.git")], check=True)
    a.git("init", "-q", "-b", "main")
    a.git("config", "core.autocrlf", "true")
    a.human("approve")
    a.write("lab/a.py", "print(3)\n")
    a.ai("check")
    a.human("accept", "G1")
    a.ai("ask", "G2", "どちらの意味か")
    a.save("a")
    a.git("remote", "add", "origin", str(TMP / "hub.git"))
    a.git("push", "-q", "-u", "origin", "main")
    ok("秘密鍵は共有されず、記録にユーザーのフォルダも出ない", not any(
        b"PRIVATE KEY" in f.read_bytes() or str(TMP).encode() in f.read_bytes() for f in (a.root / "rail").rglob("*") if f.is_file()))

    b = a.clone("other", "home-b")
    c, o = b.ai("status")
    ok("改行を変換する設定で clone しても、承認し直さずに同じ進捗を見られる", c == 0 and "[達成] G1" in o and "[保留] G2" in o and "どちらの意味か" in o, o)
    c, o = b.human("accept", "G1")
    ok("承認者の鍵がなければ、人間の操作はできない", c == 2 and "承認者の鍵がありません" in o, o)
    (b.root / "rail/goals.toml").unlink()
    c, o = b.ai("restore")
    ok("clone した側でも、壊れたら戻せる", c == 0 and b.ai("status")[0] == 0, o)

    q = re.search(r"Q\w+-1", a.ai("status")[1])[0]
    a.human("answer", q, "前者の意味")
    a.save("a2")
    b.ai("ask", "G1", "b からの質問")
    b.write("lab/b.py", "print(1)\n")
    b.ai("check")
    b.save("b")
    a.git("push", "-q")
    b.git("pull", "-q", "--no-rebase", "--no-edit")
    c, o = b.ai("status")
    ok("同時に進めても git で衝突せず、両方の記録が合わさる", c == 0 and "前者の意味" in o and "b からの質問" in o and "[未達] G2" in o
       and "書き直しました" not in o, o)
    b.git("push", "-q")
    a.git("pull", "-q")
    texts = [re.sub(r"（\d+ 回検査.*", "", x.ai("status")[1]) for x in (a, b)]
    ok("2台とも同じ状態になる", texts[0] == texts[1], "\n---\n".join(texts))

    a.git("switch", "-qc", "old", "HEAD~2")
    c, o = a.ai("status")
    ok("古い版に切り替えても記録は減らない", "前者の意味" in o and "b からの質問" in o, o)
    a.save("old")
    a.ai("ask", "G2", "枝での質問")
    a.save("old2")
    a.git("switch", "-q", "main")
    a.ai("ask", "G2", "本線での質問")
    a.save("main2")
    a.git("merge", "-q", "--no-edit", "old")
    c, o = a.ai("status")
    ok("枝を分けて両方で進めても、衝突も重複もなくまとまる", c == 0 and o.count("枝での質問") == 1 and o.count("本線での質問") == 1, o)
    a.save("merged") if a.git("status", "--porcelain") else None
    a.git("push", "-q")

    g = (b.root / "rail/goals.toml").read_text("utf-8")
    b.write("rail/goals.toml", g.replace("二つ目", "簡単なもの"))
    c, o = b.human("approve")
    ok("別の鍵で承認しようとすると、承認者が変わると知らせる", c == 0 and "とは別の鍵" in o, o)
    b.save("takeover")
    b.git("pull", "-q", "--no-rebase", "--no-edit")
    b.git("push", "-q")
    a.git("pull", "-q")
    c, o = a.ai("status")
    ok("元の PC は、知らない鍵の承認に従わない", c == 3 and "承認者ではないので無視" in o and "二つ目" in o and "変わった: rail/goals.toml" in o, o)
    third = a.clone("third", "home-c")
    c, o = third.ai("status")
    ok("新しく clone した人には、承認の鍵が2つあると知らせる", "2つ以上の鍵で承認" in o, o)
    a.ai("restore")
    c, o = a.human("approve")
    ok("元の承認者は、承認し直して取り返せる", c == 0 and "承認しました" in o, o)


def second_pc():
    a = Project("mine", goal("G1", "一つ目", "human"))
    shutil.rmtree(TMP / "hub.git", ignore_errors=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(TMP / "hub.git")], check=True)
    a.git("init", "-q", "-b", "main")
    a.human("approve")
    a.save("a")
    a.git("remote", "add", "origin", str(TMP / "hub.git"))
    a.git("push", "-q", "-u", "origin", "main")
    b = a.clone("mine-b", "home-d")
    (TMP / "home-d/.rail").mkdir(parents=True)
    for f in ("key", "key.pub"):
        shutil.copyfile(TMP / "home/.rail" / f, TMP / "home-d/.rail" / f)  # 権限は引き継がれない
    c, o = b.human("accept", "G1")
    ok("自分の鍵を移せば、別の PC でも操作できる", c == 0 and "[達成] G1" in o, o)
    b.save("b")
    b.git("push", "-q")
    a.git("pull", "-q")
    ok("別の PC で認めた達成が、元の PC にも届く", "[達成] G1" in a.ai("status")[1], a.ai("status")[1])


def environment():
    print("\n環境")
    p = Project("env", goal("G1", "動く", check="python rail/checks/a.py"), {"rail/checks/a.py": MEASURE % "a", "rail/data/b.bin": "\0\n"})
    p.human("approve")
    r = subprocess.run([sys.executable, "-c", LAUNCH, "status"], cwd=p.root / "rail/checks", env=ENV, capture_output=True)
    ok("`rail` は下のフォルダからでも動き、結果も同じ", (r.returncode, r.stdout.decode("utf-8")) == p.ai("status"), r)
    r = subprocess.run([sys.executable, "-c", LAUNCH, "status"], cwd=TMP, env=ENV, capture_output=True)
    ok("研究のフォルダの外では、そう伝える", r.returncode == 2 and "rail/rail.py がありません" in r.stderr.decode("utf-8"), r)
    g = (p.root / "rail/goals.toml").read_text("utf-8")
    p.write("rail/goals.toml", g + goal("G2", "足した目標", "human"))
    p.ai("check")
    p.human("approve")
    c, o = p.ai("status")
    ok("目標を足しても、ほかの目標の放置の表示は消えない", "⚠ 2 回検査して、一度も" in o, o)
    (p.root / "rail/checks/__pycache__").mkdir()
    p.write("rail/checks/__pycache__/a.pyc", "x")
    ok("Python の一時ファイルを数えない", p.ai("status")[0] == 0)
    with ThreadPoolExecutor(8) as ex:
        outs = list(ex.map(lambda i: p.ai(*(["ask", "G1", f"質問{i}"] if i % 2 else ["check"])), range(16)))
    ev = [json.loads(x) for x in next(p.root.glob("rail/log/*.jsonl")).read_text("utf-8").splitlines()]
    qs = [e["question"] for e in ev if e["event"] == "ask"]
    ok("8 本同時に使っても記録が混ざらない", len(qs) == len(set(qs)) == 8 and sum(e["event"] == "check" for e in ev) == 10
       and not any("Traceback" in o or "控えと違った" in o for _, o in outs), outs)

    data = p.root / "rail/data/b.bin"
    if WIN:
        import msvcrt
        h = open(data, "r+b")
        msvcrt.locking(h.fileno(), msvcrt.LK_NBLCK, 1)
        c, o = p.ai("check")
        msvcrt.locking(h.fileno(), msvcrt.LK_UNLCK, 1)
        h.close()
    else:
        data.chmod(0)
        c, o = p.ai("check")
        data.chmod(0o600)
    if WIN or os.getuid():
        ok("読めないファイルを「無事」としない", c == 3 and "読めない: rail/data/b.bin" in o, o)
    if not WIN and os.getuid():
        p.home().chmod(0o500)
        (p.home() / "lock").chmod(0o400)
        c, o = p.ai("status")
        p.home().chmod(0o700)
        (p.home() / "lock").chmod(0o600)
        ok("~/.rail に書けないときは、許可の仕方を伝える", c == 2 and "書き込みを許可" in o and "Traceback" not in o, o)
    if not WIN:
        spec = p.root / "rail/docs"
        shutil.rmtree(spec)
        spec.symlink_to(TMP)
        c, o = p.ai("check")
        ok("フォルダをリンクに置き換えても気づく", c == 3 and "rail/docs" in o, o)
        p.ai("restore")
        ok("リンクも元に戻る", p.ai("status")[0] == 0 and not spec.is_symlink())

    if not WIN:
        import pty
        import select
        p = Project("tty", goal("G1", "動く", "human"))
        shutil.move(TMP / "home/.rail/key", TMP / "key.bak")
        shutil.move(TMP / "home/.rail/key.pub", TMP / "key.pub.bak")
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(p.root)
            os.execve(sys.executable, [sys.executable, "rail/rail.py", "approve"], ENV)
        out, sent = b"", 0
        while select.select([fd], [], [], 30)[0]:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            if out.rstrip().endswith(b":") and len(out) != sent and b"pass" in out[sent:].lower():
                sent = len(out)
                os.write(fd, PASS.encode() + b"\n")
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        ok("本物の端末で、鍵作りから承認まで通る", code == 0 and "承認しました" in out.decode(), out.decode("utf-8", "replace"))
        shutil.move(TMP / "key.bak", TMP / "home/.rail/key")
        shutil.move(TMP / "key.pub.bak", TMP / "home/.rail/key.pub")


def premise():
    print("\n運用前提（rail/PREMISE.md）")
    p = Project("premise-empty", goal("G1", "動く", "auto+human", "python rail/checks/g1.py"),
                {"rail/checks/g1.py": MEASURE % "g1", "lab/g1.py": "print(1)\n"})
    p.human("approve")
    c, o = p.ai("status")
    ok("空のひな形なら、status に運用前提の案内を出さない", c == 0 and "PREMISE.md" not in o, o)
    c, o = p.ai("check")
    ok("空のひな形なら、check に運用前提の案内を出さない", "PREMISE.md" not in o, o)

    p = Project("premise-set", goal("G1", "動く", "auto+human", "python rail/checks/g1.py"),
                {"rail/checks/g1.py": MEASURE % "g1", "lab/g1.py": "print(1)\n",
                 "rail/PREMISE.md": "# 運用前提\n\n- GPU は gpu01〜04 を空いている台から使う\n- 担当を rail / test / code に分ける\n"})
    c, o = p.human("approve")
    ok("最初の承認で、運用前提の中身が出る", c == 0 and "gpu01〜04" in o and "rail / test / code" in o, o)
    c, o = p.ai("status")
    ok("運用前提があるとき、status に確認の案内が出る", c == 0 and "rail/PREMISE.md" in o, o)
    c, o = p.ai("check")
    ok("運用前提があるとき、check に確認の案内が出る", "rail/PREMISE.md" in o, o)
    c, o = p.ai("ask", "G1", "確認です")
    ok("運用前提があるとき、ask に確認の案内が出る", c == 0 and "rail/PREMISE.md" in o, o)
    p.human("answer", "Q" + p.ai("status")[1].split("質問 Q")[1].split(":")[0], "はい")
    p.write("lab/g1.py", "print(4)\n")
    c, o = p.ai("review", "G1", "できました")
    ok("運用前提があるとき、review に確認の案内が出る", c == 0 and "rail/PREMISE.md" in o, o)

    p.write("lab/g1.py", "print(1)\n")
    p.ai("check")
    seen = p.root / "seen.txt"
    p.write("fake_ai.py", f"import sys\nopen({str(seen)!r}, 'w', encoding='utf-8').write(sys.stdin.read())\n")
    p.human("loop", "--rounds", "1", "--", sys.executable, "fake_ai.py")
    ok("自走でも rail/PREMISE.md を読むよう渡す", "rail/PREMISE.md" in seen.read_text("utf-8"), seen.read_text("utf-8"))

    p.write("rail/PREMISE.md", "# 運用前提\n\n- 勝手に変えた\n")
    c, o = p.ai("check")
    ok("AI が運用前提を勝手に変えると止まる", c == 3 and "rail/PREMISE.md" in o, o)
    p.ai("restore")
    ok("restore で運用前提も承認した姿に戻る", "gpu01〜04" in (p.root / "rail/PREMISE.md").read_text("utf-8"))


# 候補の検査コード: 成果物（フォルダ）ならその中の <目標>.txt、無名なら lab/<目標>.txt の数値を測る
CAND_CHK = '''import os, sys
cand = os.environ.get("RAIL_CANDIDATE")
art = os.environ.get("RAIL_ARTIFACT")
f = None
if art and os.path.isdir(art):
    f = os.path.join(art, "GID.txt")
elif not cand and not art:
    f = "lab/GID.txt"
out = open(f).read().strip() if f and os.path.exists(f) else "0"
if cand:
    print("metric.noise=0.5")
    os.makedirs("lab", exist_ok=True)
    with open("lab/seen.txt", "a") as fh:
        fh.write("GID|" + str(cand) + "|" + str(art or "-") + "\\n")
print("score=" + out)
raise SystemExit(float(out) < 3)
'''


def competition():
    print("\n候補の競争（check -c / board / champion）")

    def chk(gid):
        return CAND_CHK.replace("GID", gid)

    p = Project("compete", goal("G1", "一つ目", check="python rail/checks/g1.py") + goal("G2", "二つ目", check="python rail/checks/g2.py")
                + goal("G3", "人間が見る", "human"),
                {"rail/checks/g1.py": chk("G1"), "rail/checks/g2.py": chk("G2")})
    p.human("approve")

    # 1. 候補なし: いつもどおりの出力
    c, o = p.ai("check")
    ok("候補なしの check は未達で終了コード 1、候補ボードも出ない", c == 1 and "候補ボード" not in o, o)
    c, before = p.ai("status")
    ok("候補なしの status に候補ボードは出ない", c == 0 and "候補ボード" not in before, before)

    # 2. check -c: 環境変数、metric、artifact の指紋（フォルダとファイル）
    for cand, g1, g2 in (("v1", "4", "4"), ("v2", "4", "1")):
        p.write(f"art/{cand}/G1.txt", g1 + "\n")
        p.write(f"art/{cand}/G2.txt", g2 + "\n")
    c, o = p.ai("check", "-c", "v1", "--artifact", "art/v1", "--note", "最初の候補")
    ok("全部合格の候補は終了コード 0 で、ボードへの案内が出る", c == 0 and "候補 v1: 合格 2/2" in o and "board" in o, o)
    seen = (p.root / "lab/seen.txt").read_text("utf-8")
    ok("RAIL_CANDIDATE と RAIL_ARTIFACT が検査コードに届く", "G1|v1|" in seen and "G2|v1|" in seen
       and re.search(r"G1\|v1\|.*art.{0,3}v1", seen), seen)
    logdata = b"".join(f.read_bytes() for f in (p.root / "rail/log").glob("*.jsonl"))
    ev = [json.loads(x) for x in logdata.decode().splitlines()]
    v1 = [e for e in ev if e.get("candidate") == "v1"]
    import hashlib
    def fsha(rel):
        return hashlib.sha256((p.root / rel).read_bytes()).hexdigest()
    want = hashlib.sha256(("G1.txt\n" + fsha("art/v1/G1.txt") + "\n" + "G2.txt\n" + fsha("art/v1/G2.txt") + "\n").encode()).hexdigest()
    ok("metric と artifact の指紋が記録に残る", all(e.get("metrics") == {"noise": "0.5"} for e in v1)
       and all(e.get("artifact_sha256") == want and e.get("artifact") == "art/v1" for e in v1)
       and all(e.get("note") == "最初の候補" for e in v1), v1)
    ok("記録に PC のフォルダの絶対パスが残らない", str(TMP).encode() not in logdata and str(Path.home()).encode() not in logdata, logdata[:400])
    p.write("model.bin", "weights\n")
    c, o = p.ai("check", "-c", "v1f", "--artifact", "model.bin", "--goal", "G1")
    ev = [json.loads(x) for x in b"".join(f.read_bytes() for f in (p.root / "rail/log").glob("*.jsonl")).decode().splitlines()]
    v1f = [e for e in ev if e.get("candidate") == "v1f"]
    ok("ファイルの成果物も指紋が残る", len(v1f) == 1 and v1f[0].get("artifact") == "model.bin"
       and v1f[0].get("artifact_sha256") == hashlib.sha256(b"weights\n").hexdigest(), (o, v1f))

    # 3. 候補の成績は、ふつうの達成判定を汚染しない
    c, after = p.ai("status")
    ok("候補が合格しても無名の達成判定は変わらず、1行の案内が足されるだけ",
       "[未達] G1" in after and [x for x in after.splitlines() if x.strip() and not x.startswith("候補ボード:")]
       == [x for x in before.splitlines() if x.strip()] and "候補ボード: " in after, (before, after))
    c, o = p.ai("check")
    ok("ふつうの check は変わらず終了コード 1", c == 1, o)
    ev = [json.loads(x) for x in b"".join(f.read_bytes() for f in (p.root / "rail/log").glob("*.jsonl")).decode().splitlines()]
    ok("ふつうの check の記録には candidate も note も載らない",
       all("candidate" not in e and "note" not in e and "artifact" not in e for e in ev if e["event"] == "check" and "candidate" not in e), ev[-3:])

    # 4. board: 順位、--json、--goal の部分検査
    c, o = p.ai("check", "-c", "v2", "--artifact", "art/v2")
    ok("一部だけ合格の候補は終了コード 1", c == 1 and "候補 v2: 合格 1/2" in o, o)
    c, o = p.ai("check", "-c", "v3", "--artifact", "art/v1", "--goal", "G1")
    ok("--goal で一部だけ検査できる", c == 1 and "候補 v3: 合格 1/2（1 件測定済み）" in o, o)
    c, o = p.ai("check", "--goal", "G1")
    ok("--goal だけなら無名のまま部分検査", c == 1 and "全体:" in o, o)
    c, o = p.ai("check", "--goal", "G3")
    ok("検査コードのない目標は --goal で選べない", c == 2 and "検査コードがありません" in o, o)
    c, o = p.ai("check", "--goal", "ZZZ")
    ok("ない目標は --goal で選べない", c == 2 and "ZZZ" in o, o)
    c, o = p.ai("board")
    pos = {n: o.find(" " + n + " ") for n in ("v1", "v2", "v3")}
    ok("board は合格数 → 測定数の順で、未測定は - が出る",
       c == 0 and 0 < pos["v1"] < pos["v2"] < pos["v3"] and "G2:-" in o and "候補ボード" in o, o)
    ok("候補なしの案内は出ない", "まだありません" not in o, o)
    c, o = p.ai("board", "--json")
    data = json.loads(o.strip().splitlines()[-1])
    mine = {x["name"]: x for x in data["candidates"]}
    ok("board --json が機械向けに読める", data["champion"] is None and data["goals"] == ["G1", "G2"]
       and mine["v1"]["passed"] == 2 and mine["v3"]["goals"]["G2"] is None and mine["v3"]["measured"] == 1, o)

    # 5. champion は人間だけ。AI・鍵のない PC・存在しない候補は拒否
    c, o = p.ai("champion", "v2")
    ok("AI は champion にできない", c == 2 and "人間だけ" in o, o)
    c, o = p.human("champion", "zzz")
    ok("存在しない候補は champion にできない", c == 2 and "ありません" in o, o)
    c, o = p.human("champion", "v2")
    ok("人間は champion にできる。結果が先に出る", c == 0 and "基準を記録しました" in o and "候補 v2: 合格 1/2" in o, o)

    # 6. 基準の★と差分
    c, o = p.ai("board")
    line1 = next((x for x in o.splitlines() if " v1 " in x), "")
    line2 = next((x for x in o.splitlines() if " v2 " in x), "")
    ok("board に ★ と基準との差分が出る", line2.startswith("★ v2") and "+G2" in line1 and "-G" not in line1, o)
    c, o = p.ai("status")
    ok("status の1行案内に基準が出る", "基準: ★v2" in o, o)

    # 7. 検査コードを変えて承認し直すと、旧候補は旧版になる
    p.write("rail/checks/g2.py", chk("G2") + "\n# 改訂\n")
    c, o = p.human("approve")
    ok("検査コードの変更を承認できる", c == 0 and "承認しました" in o, o)
    c, o = p.ai("board")
    ok("旧候補はふつうの board から消える", "v1" not in o and "v2" not in o, o)
    c, o = p.ai("board", "--all")
    ok("board --all では旧版として見られる", "[旧版]" in o and "v1" in o and "v2" in o, o)
    c, o = p.human("champion", "v1")
    ok("旧版の候補は champion にできない", c == 2 and "ありません" in o, o)

    # 9. 不正な名前と成果物
    for bad in ("..", "a b", "a/b"):
        c, o = p.ai("check", "-c", bad)
        ok(f"候補の名前 {bad!r} は拒否", c == 2 and "不正" in o, o)
    c, o = p.ai("check", "-c", "v9", "--artifact", "zzz-nothing")
    ok("ない成果物は拒否", c == 2 and "成果物がありません" in o, o)
    for extra in (["--note", "メモ"], ["--artifact", "art/v1"]):
        c, o = p.ai("check", *extra)
        ok(f"-c なしの {extra[0]} は拒否", c == 2 and "一緒に使ってください" in o, o)
        c, o = p.ai("check", "--goal", "G1", *extra)
        ok(f"--goal でも -c なしの {extra[0]} は拒否", c == 2 and "一緒に使ってください" in o, o)

    # 8. 2台の PC で候補と champion が合わさる
    a = Project("compshare", goal("G1", "一つ目", check="python rail/checks/g1.py"), {"rail/checks/g1.py": chk("G1")})
    shutil.rmtree(TMP / "hub.git", ignore_errors=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(TMP / "hub.git")], check=True)
    a.git("init", "-q", "-b", "main")
    a.git("config", "core.autocrlf", "true")
    a.human("approve")
    a.write("art/w1/G1.txt", "4\n")
    c, o = a.ai("check", "-c", "w1", "--artifact", "art/w1")
    ok("共有用の候補を記録できる", c == 0, o)
    a.human("champion", "w1")
    a.save("a")
    a.git("remote", "add", "origin", str(TMP / "hub.git"))
    a.git("push", "-q", "-u", "origin", "main")
    b = a.clone("compshare-b", "home-comp")
    c, o = b.ai("board")
    ok("clone した PC でも候補と ★ が見られる", c == 0 and "★ w1" in o and "w1" in o, o)
    c, o = b.human("champion", "w1")
    ok("承認者の鍵がない PC では champion にできない", c == 2 and "承認者の鍵がありません" in o, o)
    b.write("art/w2/G1.txt", "1\n")
    b.ai("check", "-c", "w2", "--artifact", "art/w2")
    b.save("b")
    b.git("push", "-q")
    a.git("pull", "-q")
    c, o = a.ai("board")
    ok("別の PC の候補も記録が合わさる", c == 0 and "w2" in o and "★ w1" in o, o)


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    try:
        for part in (accident, human_review, questions_and_loop, setup_rules, question_research, premise, sharing, second_pc, environment, competition):
            part()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{'すべて期待どおり' if not failures else f'{failures} 件が期待と違う'}")
    raise SystemExit(bool(failures))
