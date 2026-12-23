"""Manage this user's local Zotero intake schedule. Never accepts or copies API keys."""
import argparse
import fcntl
import json
import os
import time
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".cache" / "auto-review"
LABEL = "dev.paper-curation.zotero-auto-review"
DOMAIN = f"gui/{os.getuid()}"
SERVICE = f"{DOMAIN}/{LABEL}"
LOGIN = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
SESSION = WORK / f"{LABEL}.plist"


def job():
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-B", str(ROOT / "pipeline/auto_review.py"), "--run"],
        "RunAtLoad": True,
        "StartInterval": 180,
        "ProcessType": "Background",
        "EnvironmentVariables": {"PATH": os.pathsep.join([str(Path(sys.executable).parent),
                                    "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"])},
    }


def polling():
    if not WORK.is_dir():
        return False
    with (WORK / "poll.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def worker():
    # Use a terminal worker if a LaunchAgent cannot read this Documents folder.
    with (WORK / "poll.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        while not (WORK / "stop").exists() and not installed():
            run = subprocess.run(job()["ProgramArguments"], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            if run.returncode:
                (WORK / "scan-failed").touch()
            else:
                (WORK / "scan-failed").unlink(missing_ok=True)
            for _ in range(job()["StartInterval"]):
                if (WORK / "stop").exists():
                    return
                time.sleep(1)


def ensure():
    state = WORK / "state.json"
    if not state.is_file() or (WORK / "stop").exists():
        return
    if not json.loads(state.read_bytes()).get("review") or installed() or polling():
        return
    env = {k: v for k, v in os.environ.items() if k in {
        "HOME", "PATH", "TMPDIR", "LANG", "USER", "LOGNAME", "ZOTERO_DIR",
        "ZOTERO_SQLITE", "ZOTERO_STORAGE_DIR"}}
    subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "watch"],
                     env=env, cwd=ROOT, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        time.sleep(.1)
        if polling():
            return
    raise RuntimeError("worker did not start")


def installed():
    return subprocess.run(["/bin/launchctl", "print", SERVICE], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def install():
    if sys.version_info[:2] != (3, 12):
        raise ValueError("Use Python 3.12")
    if not (WORK / "state.json").is_file():
        raise ValueError("Initialize the Zotero baseline first")
    dest = LOGIN
    if dest.is_symlink() or (dest.exists() and plistlib.loads(dest.read_bytes()) != job()):
        raise ValueError("An unrelated or modified schedule already uses this name")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
        plistlib.dump(job(), stream)
    os.replace(stream.name, dest)
    if not installed():
        subprocess.run(["/bin/launchctl", "bootstrap", DOMAIN, str(dest)], check=True)
    if not installed():
        raise RuntimeError("launchd did not load the schedule")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "restart", "install", "stop", "status", "ensure", "watch"])
    args = parser.parse_args()
    if args.action == "watch":
        worker()
        return
    if args.action == "ensure":
        ensure()
        return
    if args.action in ("start", "restart", "install"):
        if args.action == "restart" and polling():
            # Let an in-flight review finish. Never signal an unrelated process.
            (WORK / "stop").touch()
            try:
                for _ in range(100):
                    if not polling():
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError("worker still processing a review")
            finally:
                (WORK / "stop").unlink(missing_ok=True)
        (WORK / "stop").unlink(missing_ok=True)
        if args.action == "install":
            install()
        elif args.action == "restart" and installed():
            subprocess.run(["/bin/launchctl", "kickstart", SERVICE], check=True)
        else:
            ensure()
    elif args.action == "stop":
        if WORK.is_dir():
            (WORK / "stop").touch()
        if installed():
            subprocess.run(["/bin/launchctl", "bootout", SERVICE], check=True)
        for path in (LOGIN, SESSION):
            if path.is_file() and not path.is_symlink() and plistlib.loads(path.read_bytes()) == job():
                path.unlink()
    print(f"LaunchAgent={installed()} login={LOGIN.is_file()} worker={polling()} scan_error={(WORK / 'scan-failed').exists()}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, RuntimeError) as error:
        print(f"Zotero schedule failed ({type(error).__name__}).", file=sys.stderr)
        raise SystemExit(1)
