"""One per-user login item for the Zotero watcher and loopback KG."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import plistlib
import re
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import auto_review_service as reviews

LABEL = "dev.paper-curation.login"
DOMAIN = f"gui/{os.getuid()}"
SERVICE = f"{DOMAIN}/{LABEL}"
LOGIN = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
COMMAND = ROOT / "scripts/login_services.command"
REPORT = ROOT / ".cache" / "login-services.json"


def job():
    # This project and the papers live in Documents. Use the same Terminal
    # application as a manual start. No secrets, shell expressions or browser.
    return {"Label": LABEL, "RunAtLoad": True, "LimitLoadToSessionType": "Aqua",
            "ProgramArguments": ["/usr/bin/open", "-g", "-b", "com.apple.Terminal", str(COMMAND)]}


def launch(*args):
    subprocess.run(["/bin/launchctl", *args], check=True, timeout=20)


def loaded():
    result = subprocess.run(["/bin/launchctl", "print", SERVICE], capture_output=True,
                            text=True, timeout=10)
    if result.returncode:
        return False
    if not any(line.strip() == f"path = {LOGIN}" for line in result.stdout.splitlines()):
        raise ValueError("등록된 작업의 경로가 다릅니다.")
    return True


def owned():
    if LOGIN.is_symlink():
        raise ValueError("자동 시작 경로가 심볼릭 링크입니다.")
    if not LOGIN.exists():
        return False
    if not LOGIN.is_file() or LOGIN.stat().st_uid != os.getuid() or plistlib.loads(LOGIN.read_bytes()) != job():
        raise ValueError("같은 이름의 다른 자동 시작 항목이 있어 그대로 둡니다.")
    return True


def install():
    if not os.access(COMMAND, os.X_OK):
        raise ValueError("로그인 실행 파일을 찾지 못했거나 실행 권한이 없습니다.")
    existing = owned()
    if loaded():
        if not existing:
            raise ValueError("등록 경로의 설정 파일이 없습니다.")
        launch("kickstart", SERVICE)
        return
    if not existing:
        LOGIN.parent.mkdir(parents=True, exist_ok=True)
        # Never replace an unrelated file, even if another installer races us.
        with tempfile.NamedTemporaryFile(dir=LOGIN.parent) as stream:
            plistlib.dump(job(), stream)
            stream.flush()
            os.link(stream.name, LOGIN)
    try:
        launch("bootstrap", DOMAIN, str(LOGIN))
    except (OSError, subprocess.SubprocessError):
        if not existing and not loaded() and owned():
            LOGIN.unlink()
        raise


def uninstall():
    if owned():
        if loaded():
            launch("bootout", SERVICE)
        if owned():
            LOGIN.unlink()


def start_review():
    state = reviews.WORK / "state.json"
    if not state.is_file() or (reviews.WORK / "stop").exists():
        return "disabled"
    config = json.loads(state.read_bytes())
    if config.get("paused"):
        return "paused"
    if not config.get("review"):
        return "disabled"
    reviews.ensure()
    return "running" if reviews.polling() or reviews.installed() else "failed"


def probe():
    result = subprocess.run([sys.executable, "-B", str(ROOT / "kg/serve.py"), "--port", "8888", "--probe"],
                            cwd=ROOT, capture_output=True, timeout=15)
    return {0: "running", 3: "legacy", 4: "occupied", 5: "stopped"}.get(result.returncode, "failed")


def start_kg():
    status = probe()
    if status != "stopped":
        return status
    subprocess.run([sys.executable, "-B", str(ROOT / "kg/build_knowledge_graph.py"), "--refresh"],
                   cwd=ROOT, stdout=subprocess.DEVNULL, check=True, timeout=1800)
    status = probe()
    if status != "stopped":
        return status
    env = os.environ.copy()
    cross = ROOT / "docs/_cross"
    if all((cross / filename).is_file() for filename in (
            "_search_index.offline.json", "_search_index_offline_emb.bin")):
        env.setdefault("KG_LOCAL_EMBED", "1")
    process = subprocess.Popen([sys.executable, "-B", str(ROOT / "kg/serve.py"), "--port", "8888"],
                               cwd=ROOT, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        time.sleep(.4)
        status = probe()
        if status != "stopped":
            return status
        if process.poll() is not None:
            break
    return "failed"


def _inspect(*args):
    output = subprocess.run(args, capture_output=True, text=True, check=True, timeout=10).stdout
    return unicodedata.normalize("NFC", output)


def _idle_kg_pid():
    # Include *all* TCP sockets on the port. A LISTEN-only query would hide
    # a chat stream or another active request on the same process.
    fields = _inspect("/usr/sbin/lsof", "-nP", "-iTCP:8888", "-FpfunT", "-Ts").splitlines()
    pids = [field[1:] for field in fields if field.startswith("p")]
    if len(pids) != 1 or sum(field.startswith("f") for field in fields) != 1:
        raise ValueError("KG 연결이 사용 중이거나 서버를 특정할 수 없습니다. 잠시 후 다시 시도하세요.")
    uid = str(os.getuid())
    if (not pids[0].isdigit() or int(pids[0]) <= 1 or "u" + uid not in fields
            or "n127.0.0.1:8888" not in fields or "TST=LISTEN" not in fields):
        raise ValueError("현재 사용자의 로컬 KG 서버를 확인할 수 없습니다.")
    pid = pids[0]
    command = _inspect("/bin/ps", "-ww", "-p", pid, "-o", "uid=", "-o", "command=").strip()
    root = unicodedata.normalize("NFC", str(ROOT))
    match = re.fullmatch(
        rf"{uid}\s+(?:/\S*/)?[Pp]ython(?:3(?:\.12)?)? (?:-B )?"
        rf"({re.escape(root)}/kg/serve\.py|(?:\./)?kg/serve\.py)(?: --port 8888)?", command)
    if not match:
        raise ValueError("이 저장소의 KG 실행 명령과 일치하지 않습니다.")
    if not match[1].startswith("/"):
        cwd = _inspect("/usr/sbin/lsof", "-a", "-p", pid, "-d", "cwd", "-Fpn").splitlines()
        if "p" + pid not in cwd or [line for line in cwd if line.startswith("n")] != ["n" + root]:
            raise ValueError("KG 실행 디렉터리가 이 저장소와 일치하지 않습니다.")
    return int(pid)


def restart_kg():
    """Explicit manual action. Login never signals an existing listener."""
    status = probe()
    if status == "stopped":
        return start_kg()
    if status != "running":
        return status
    pid = _idle_kg_pid()
    if probe() != "running" or _idle_kg_pid() != pid:
        raise ValueError("확인 중 KG 서버가 바뀌어 재시작을 중단했습니다.")
    os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        time.sleep(.2)
        if probe() == "stopped":
            return start_kg()
    raise RuntimeError("KG 서버 종료를 확인하지 못했습니다. 강제로 종료하지 않았습니다.")


def start_services():
    result = {}
    for name, operation in (("review", start_review), ("kg", start_kg)):
        try:
            result[name] = operation()
        except Exception as error:
            print(f"{name} 시작 실패 ({type(error).__name__})", file=sys.stderr)
            result[name] = "failed"
    return result


def save_report(result):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=REPORT.parent, mode="w", delete=False) as stream:
        json.dump({"time": datetime.now().astimezone().isoformat(), **result}, stream)
    os.replace(stream.name, REPORT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "uninstall", "status", "start", "restart-kg"])
    action = parser.parse_args().action
    if action == "restart-kg":
        status = restart_kg()
        print(f"KG={status}")
        return 0 if status == "running" else 1
    if action == "start":
        result = start_services()
        save_report(result)
    elif action == "uninstall":
        uninstall()
        print("로그인 자동 시작 등록을 해제했습니다. 실행 중인 프로세스는 유지합니다.")
        return 0
    elif action == "install":
        stamp = time.time_ns()
        install()
        if not owned() or not loaded():
            raise RuntimeError("Mac 로그인 항목을 확인하지 못했습니다.")
        print("로그인 자동 시작 등록 완료. 첫 실행을 확인합니다.", flush=True)
        for _ in range(80):
            if REPORT.is_file() and REPORT.stat().st_mtime_ns >= stamp:
                result = json.loads(REPORT.read_bytes())
                break
            time.sleep(.25)
        else:
            print("등록은 완료됐습니다. 첫 실행 결과는 status 명령으로 다시 확인하세요.")
            return 2
    else:
        print(f"login={owned()} loaded={loaded()}")
        result = {"review": "running" if reviews.polling() or reviews.installed() else "stopped",
                  "kg": probe()}
    print(f"Zotero={result['review']} KG={result['kg']}")
    return 0 if result["review"] == result["kg"] == "running" else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        print(f"자동 시작 설정을 확인하세요 ({type(exc).__name__}) {exc}", file=sys.stderr)
        raise SystemExit(1)
