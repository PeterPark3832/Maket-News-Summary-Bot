"""처음 설정(setup), 상태 점검(check), 새 버전으로 바꾸기(update)."""
from __future__ import annotations

import getpass
import logging
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import timedelta

from . import brain, days, message, net, news, quotes, settings as conf, telegram
from .settings import ENV_FILE, ROOT
from .store import Store

log = logging.getLogger("marketbot")

KEY_FILE = os.path.expanduser("~/.ssh/market_bot_repo")
_OURS = 'cd "%s" ' % ROOT  # 자동 실행 목록에서 이 봇의 줄을 알아보는 표시


def sh(*args, stdin=None, timeout=120, cwd=None, env=None, errors="replace"):
    """(성공 여부, 출력). 명령이 없거나 오래 걸리면 실패로 친다."""
    try:
        r = subprocess.run(args, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                           cwd=cwd, env=env, encoding="utf-8", errors=errors)
        return r.returncode == 0, r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__


# ── 점검 ─────────────────────────────────────────────────


def check(cfg):
    """설정과 접속 상태를 하나씩 확인해 보여준다. 메시지는 보내지 않는다."""
    bad = []

    def report(name, good, text):
        if not good:
            bad.append(name)
        print("[%s] %s: %s" % ("정상" if good else "문제", name, cfg.hide(text)))

    def attempt(name, func):
        try:
            report(name, True, func())
        except Exception as e:  # 점검은 하나가 실패해도 끝까지 한다
            report(name, False, "%s %s" % (e, getattr(e, "why", "")))

    today = days.now().date()
    report("파이썬", sys.version_info >= (3, 8), sys.version.split()[0])
    report("설정", not cfg.missing(), "비어 있음: " + ", ".join(cfg.missing()) if cfg.missing() else "모두 있음")

    def bot():
        name = telegram.call(cfg.token, "getMe", tries=2)["username"]
        chat = telegram.call(cfg.token, "getChat", {"chat_id": cfg.chat}, tries=2)
        return "@%s, 받는 곳은 %s" % (name, "개인 대화" if chat.get("type") == "private" else "그룹방")

    def indexes():
        k, s = quotes.index("코스피", today), quotes.index("S&P500", today)
        return "코스피 %s, S&P500 %s" % (days.short(days.parse(k.days[-1])), days.short(days.parse(s.days[-1])))

    def stocks():
        kr, us = quotes.kr_stocks({}), quotes.us_stocks()
        got = len(quotes.with_bars("domestic/item", kr[:10], today)) + len(quotes.with_bars("foreign/item", us[:10], today))
        if len(kr) < 100 or len(us) < 80 or got < 16:
            raise net.NetError("국내 %d개, 미국 %d개, 시세 %d/20" % (len(kr), len(us), got))
        return "국내 %d개, 미국 %d개" % (len(kr), len(us))

    def feeds():
        rows = [(f[0], f) for slot in news.FEEDS.values() for f in slot]
        got = net.many(lambda x: len(news.read(x[1])), rows)
        dead = sorted({n for (n, _), c in zip(rows, got) if not c})
        if dead:
            raise net.NetError("%d곳 중 안 되는 곳: %s" % (len(rows), ", ".join(dead)))
        return "%d곳 모두 접속됨" % len(rows)

    def ai():
        now = days.now()
        items = [news.Item("코스피 1.20%% 하락 마감, 외국인 %d천억 순매도" % n, "반도체 대형주가 내리며 지수를 끌어내렸다.", "점검용", "", now)
                 for n in (3, 4, 5)]
        data, model = brain.ask(cfg, brain.make_prompt("close", ["코스피 5,000.00 (-1.20%)"], items))
        return "%s, 문장 %d개 받음" % (model, len(data["points"]))

    attempt("텔레그램", bot)
    attempt("지수 시세", indexes)
    attempt("종목 시세", stocks)
    attempt("뉴스", feeds)
    attempt("AI 요약", ai)
    if not bad:
        print("\n모두 정상입니다.")
    elif set(bad) <= {"뉴스", "AI 요약"}:
        print("\n글은 보낼 수 있지만 요약이 빠질 수 있습니다: " + ", ".join(bad))
    else:
        print("\n고쳐야 보낼 수 있습니다: " + ", ".join(bad))
    return 0 if set(bad) <= {"뉴스", "AI 요약"} else 1


# ── 새 버전으로 바꾸기 ────────────────────────────────────


def update(cfg):
    """GitHub에 새 버전이 있으면 따로 받아 시험하고, 통과할 때만 바꾼다."""
    from .app import Lock

    new = _fetch()
    ok, old = sh("git", "-C", ROOT, "rev-parse", "HEAD")
    store = Store(cfg.state_dir)
    if not new or not ok or new == old or store.get("bad_version") == new:
        return 0
    failed = _try_version(new)
    with Lock(cfg, wait=True):  # 글을 보내는 중이면 끝날 때까지 기다린다
        store = Store(cfg.state_dir)
        if not failed:
            done, out = sh("git", "-C", ROOT, "reset", "--hard", "--quiet", new)
            if not done:
                log.error("새 버전으로 바꾸지 못함: %s", out)
                return 1
            log.info("새 버전으로 바꿈: %s -> %s", old[:7], new[:7])
            return 0
        log.error("새 버전 %s 시험 실패, 예전 버전 유지\n%s", new[:7], failed[-2000:])
        store.put(new, "bad_version")
        store.save()
    try:
        telegram.send(cfg, "새 버전(%s)이 시험을 통과하지 못해 예전 버전으로 계속 돌립니다." % new[:7], quiet=True)
    except telegram.SendError as e:
        log.error("알림을 보내지 못함: %s", e)
    return 1


def _fetch():
    """GitHub의 최신 버전 번호. 비공개 저장소면 서버 전용 키로 받는다."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    ok, out = sh("git", "-C", ROOT, "fetch", "--quiet", "origin", "main", env=env)
    if not ok and os.path.exists(KEY_FILE):
        ok, url = sh("git", "-C", ROOT, "config", "--get", "remote.origin.url")
        name = re.search(r"github\.com[:/](.+?)(?:\.git)?/?$", url)
        if ok and name:
            env["GIT_SSH_COMMAND"] = "ssh -i '%s' -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new" % KEY_FILE
            ok, out = sh("git", "-C", ROOT, "fetch", "--quiet", "git@github.com:%s.git" % name.group(1), "main", env=env)
    if not ok:
        log.warning("새 버전을 확인하지 못함: %s", " ".join(out.split())[-300:])
        return ""
    ok, new = sh("git", "-C", ROOT, "rev-parse", "FETCH_HEAD")
    return new if ok else ""


def _try_version(commit):
    """새 버전을 임시 폴더에 풀어 시험한다. 통과하면 빈 글, 실패하면 이유"""
    with tempfile.TemporaryDirectory() as folder:
        pack, code = os.path.join(folder, "new.tar"), os.path.join(folder, "code")
        ok, out = sh("git", "-C", ROOT, "archive", "--output", pack, commit)
        if not ok:
            return out or "압축을 만들지 못함"
        with tarfile.open(pack) as tar:
            tar.extractall(code)
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL")}
        ok, out = sh(sys.executable, "-m", "unittest", timeout=300, cwd=code, env=env)
        return "" if ok else out or "시험이 실패함"


# ── 처음 설정 ─────────────────────────────────────────────


def yes(question):
    return input(question + " [Y/n] ").strip().lower() in ("", "y", "yes", "ㅛ", "네", "예")


def setup():
    """키를 넣고, 옛 봇을 끄고, 자동 실행을 등록한다. 여러 번 실행해도 괜찮다."""
    print("시황 봇을 설정합니다. 중간에 멈추려면 Ctrl+C 를 누르세요.\n")
    for tool in ("git", "crontab"):
        if not shutil.which(tool):
            print("%s 이(가) 없습니다. 먼저 설치해 주세요: apt install %s" % (tool, "cron" if tool == "crontab" else tool))
            return 1
    env = conf.read_env(ENV_FILE)
    try:
        table = _crontab()
        old = old_lines(table)
        env = _keys(env, old)
        env = _chat(env)
        _write_env(env)
        print("\n설정을 저장했습니다: %s\n" % ENV_FILE)
        cfg = conf.load()
        if check(cfg):
            print("\n문제를 고친 뒤 python3 market_bot.py setup 을 다시 실행해 주세요. 자동 실행은 아직 등록하지 않았습니다.")
            return 1
        _schedule(cfg, table, old)
        _other_places()
        _repo_key()
        _first_message(cfg)
    except (KeyboardInterrupt, EOFError):
        print("\n멈췄습니다. 다시 하려면 python3 market_bot.py setup 을 실행하세요.")
        return 1
    except telegram.SendError as e:
        print("\n%s\n토큰을 확인한 뒤 python3 market_bot.py setup 을 다시 실행하세요." % conf.Settings(env).hide(e))
        return 1
    return 0


def _keys(env, old):
    """비어 있는 키를 옛 봇의 .env 에서 가져오거나 직접 입력받는다."""
    need = [("GEMINI_API_KEY", "Gemini API 키"), ("TELEGRAM_TOKEN", "텔레그램 봇 토큰")]
    if any(not env.get(k) for k, _ in need):
        for path in _old_env_files(old):
            found = conf.read_env(path)
            if found.get("TELEGRAM_TOKEN") and yes("옛 봇 설정을 찾았습니다: %s\n여기 있는 키를 그대로 쓸까요?" % path):
                for k in ("GEMINI_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
                    if found.get(k) and not env.get(k):
                        env[k] = found[k]
                break
    for k, label in need:
        while not env.get(k):
            env[k] = getpass.getpass("%s를 붙여넣고 Enter (화면에는 보이지 않습니다): " % label).strip()
    return env


def _old_env_files(old):
    """옛 봇이 있을 만한 곳의 .env 를 찾는다. 자동 실행 줄에 적힌 폴더를 먼저 본다."""
    folders = []
    for line in old:
        folders += [os.path.dirname(p) for p in re.findall(r"/[^\s;&|<>\"']*market[^\s;&|<>\"']*\.py", line, re.I)]
        folders += re.findall(r"\bcd\s+[\"']?(/[^\s;&|\"']+)", line)
    for top in sorted({os.path.expanduser("~"), "/root", "/home", "/opt", "/srv"}):
        for here, inside, files in os.walk(top):
            inside[:] = [d for d in inside if not d.startswith(".") and d not in ("node_modules", "venv", "site-packages")]
            if here.count("/") - top.count("/") >= 4:
                inside[:] = []
            if any(re.match(r"market_?bot.*\.py$", f, re.I) for f in files):
                folders.append(here)
    out = []
    for folder in folders:
        for path in (os.path.join(folder, ".env"), os.path.join(os.path.dirname(folder), ".env")):
            if path not in out and os.path.abspath(path) != ENV_FILE and os.path.isfile(path) and os.access(path, os.R_OK):
                out.append(path)
    return out


def _chat(env):
    """받을 곳을 개인 대화로 정한다. 그룹 번호(-로 시작)면 개인 대화를 새로 연결한다."""
    if re.match(r"^\d+$", env.get("TELEGRAM_CHAT_ID", "")):
        return env
    token = env["TELEGRAM_TOKEN"]
    bot = telegram.call(token, "getMe", tries=2)["username"]
    code = str(random.SystemRandom().randint(1000, 9999))
    print("\n시황을 받을 개인 대화를 연결합니다.")
    print("1. 휴대폰 텔레그램에서 https://t.me/%s 를 열고 '시작'을 누르세요." % bot)
    print("2. 그 대화에 숫자 %s 를 보내세요. 3분 동안 기다립니다." % code)
    found = _wait_for(token, code)
    if not found:
        print("숫자를 받지 못했습니다. 다른 프로그램이 이 봇의 메시지를 먼저 받고 있을 수 있습니다.")
        while not re.match(r"^\d{5,}$", found):
            found = input("개인 대화 번호를 직접 넣어 주세요 (PC의 Market_bot 폴더 .env 에 있는 TELEGRAM_CHAT_ID 숫자): ").strip()
    print("연결했습니다.")
    env["TELEGRAM_CHAT_ID"] = found
    env.pop("TELEGRAM_TOPIC_ID", None)
    return env


def _wait_for(token, code, seconds=180):
    """봇에게 code 를 보낸 개인 대화의 번호. 시간 안에 오지 않으면 빈 글"""
    end, offset = time.time() + seconds, None
    while time.time() < end:
        payload = {"timeout": 20, "allowed_updates": ["message"]}
        if offset:
            payload["offset"] = offset
        try:
            updates = telegram.call(token, "getUpdates", payload, timeout=40, limit=60, tries=1)
        except telegram.SendError as e:
            if e.status == 409:
                return ""  # 같은 봇을 다른 프로그램이 쓰고 있다
            time.sleep(3)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            m = u.get("message") or {}
            if (m.get("chat") or {}).get("type") == "private" and (m.get("text") or "").strip() == code:
                return str(m["chat"]["id"])
    return ""


def _write_env(env):
    """이 봇이 쓰는 항목만 저장한다. 다른 계정이 읽지 못하게 권한을 좁힌다."""
    tmp = ENV_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        for k in conf.NAMES:
            if env.get(k):
                f.write("%s=%s\n" % (k, env[k]))
    os.replace(tmp, ENV_FILE)


# ── 자동 실행 (crontab) ───────────────────────────────────


def _crontab():
    """지금 등록된 자동 실행 목록. 읽지 못했으면 멈춘다. 빈 목록으로 알고 덮어쓰면 다른 작업까지 사라진다."""
    ok, out = sh("crontab", "-l", errors="surrogateescape")
    if not ok and "no crontab for" not in out:
        raise SystemExit("자동 실행 목록(crontab)을 읽지 못해 멈췄습니다: %s" % out)
    return out if ok else ""


def old_lines(table):
    """옛 시황 봇을 실행하는 줄 (우리 폴더와 꺼 둔 줄은 빼고)"""
    return [line for line in table.splitlines()
            if re.search(r"market[_-]?bot", line, re.I) and not line.lstrip().startswith("#") and _OURS not in line]


def new_table(table, stop, python):
    """자동 실행 목록: stop 에 든 줄은 주석으로 꺼 두고, 이 봇의 두 줄을 새로 넣는다. 나머지는 그대로 둔다."""
    lines = []
    for line in table.splitlines():
        if line in stop:
            lines.append("# 새 시황 봇을 설치하면서 끔: " + line)
        elif _OURS not in line:
            lines.append(line)
    run = _OURS + '&& "%s" market_bot.py %%s >/dev/null 2>>cron.log' % python
    lines.append("*/10 * * * * " + run % "tick")
    lines.append("23 * * * * " + run % "update")
    return "\n".join(lines) + "\n"


def _schedule(cfg, table, old):
    stop = []
    for line in old:
        print("\n옛 봇이 이렇게 자동 실행되고 있습니다:\n  %s" % cfg.hide(line))
        if yes("이 줄을 끌까요? (지우지 않고 꺼 두기만 합니다)"):
            stop.append(line)
    new = new_table(table, stop, sys.executable)
    if new.strip() == table.strip():
        print("\n자동 실행은 이미 등록되어 있습니다.")
        return
    os.makedirs(cfg.state_dir, exist_ok=True)
    backup = os.path.join(cfg.state_dir, "crontab-%s.txt" % days.now().strftime("%Y%m%d-%H%M%S"))
    with open(backup, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(table + "\n")
    ok, out = sh("crontab", "-", stdin=new, errors="surrogateescape")
    if not ok:
        raise SystemExit("자동 실행을 등록하지 못했습니다: %s" % out)
    print("\n자동 실행을 등록했습니다. 예전 목록은 %s 에 남겨 두었습니다." % backup)


def _other_places():
    """우리가 손대지 않는 곳에 옛 봇이 있으면 알려만 준다."""
    found = []
    for folder in ("/etc/cron.d", "/var/spool/cron/crontabs", "/etc/systemd/system"):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if folder.endswith("crontabs") and name == getpass.getuser():
                continue
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    if old_lines(f.read()):
                        found.append(path)
            except OSError:
                continue
    if found:
        print("\n옛 봇으로 보이는 설정이 여기에도 있습니다. 두 번씩 온다면 확인해 주세요:")
        for path in found:
            print("  " + path)


def _repo_key():
    """저장소를 비공개로 바꿔도 새 버전을 받을 수 있게 읽기 전용 키를 만들어 둔다."""
    if not shutil.which("ssh-keygen"):
        return
    if not os.path.exists(KEY_FILE):
        os.makedirs(os.path.dirname(KEY_FILE), mode=0o700, exist_ok=True)
        ok, out = sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "market-bot-server", "-f", KEY_FILE)
        if not ok:
            print("\n저장소용 키를 만들지 못했습니다: %s" % out)
            return
    with open(KEY_FILE + ".pub", encoding="utf-8") as f:
        print("\n저장소를 비공개로 바꿀 때 등록할 공개키입니다. 이 한 줄은 남에게 보여도 괜찮습니다:\n%s" % f.read().strip())


def _first_message(cfg):
    from .app import main
    now = days.now()
    slot = "close" if now.hour * 60 + now.minute >= 15 * 60 + 40 or now.hour < 7 else "morning"
    if yes("\n지금 바로 한 통 보내 볼까요?"):
        main(["send", slot])
    print("\n설정이 끝났습니다. 다음 글은 %s에 갑니다." % next_time(cfg, days.now()))


def next_time(cfg, moment):
    """다음에 글을 보낼 시각: '12/29(화) 08:00'"""
    from .app import start_of
    for ahead in range(10):
        day = (moment + timedelta(days=ahead)).date()
        for slot in ("morning", "close"):
            if day.weekday() >= 5 or (slot == "close" and not days.krx_open(day)):
                continue
            if slot == "morning" and not days.nyse_open(day - timedelta(days=3 if day.weekday() == 0 else 1)):
                continue
            start = start_of(slot, cfg, day)
            if ahead or start > moment.hour * 60 + moment.minute:
                return "%s %02d:%02d" % (days.short(day), start // 60, start % 60)
    return "다음 평일"
