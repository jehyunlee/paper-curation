"""Launch the installed AI4S peer CLI and expose only public progress and counts."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

ROUTE = "/api/kg/peer"
STEPS = {"local_papers", "connect", "waiting", "reviews", "export", "merge", "database", "files", "finish"}


def _project(role):
    override = os.environ.get("AI4S_ROOT")
    documents = Path.home() / "Documents"
    laptop = documents / "내노트북" / "ai4s"
    mini = documents / "ai4s" / "ai4s knowledge graph"
    paths = (mini, laptop) if role == "primary" else (laptop, mini)
    for root in ((Path(override).expanduser(),) if override else paths):
        if (root.is_absolute() and (root / "src/ai4skg/peer.py").is_file()
                and (root / "data").is_dir() and os.access(root / ".venv/bin/python", os.X_OK)):
            return root
    return None


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _held(path):
    import fcntl  # Only needed on a configured Mac, not for starting the KG server.
    try:
        with path.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def _recent_queue(path):
    try:
        return time.time() - path.stat().st_mtime < 30
    except FileNotFoundError:
        return False


def _timestamp(value):
    try:
        return datetime.fromisoformat(value).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _counts(summary):
    # Never pass the manifest, deleted paper names, CLI output or connection details to the page.
    reviews = summary.get("reviews") if isinstance(summary, dict) else None
    if isinstance(reviews, dict) and reviews.get("state") == "skipped":
        return {"state": "skipped"}
    keys = ("to_primary", "to_replica", "deleted", "conflicts", "total")
    if isinstance(reviews, dict) and all(type(reviews.get(k)) is int and reviews[k] >= 0 for k in keys):
        result = {k: reviews[k] for k in keys}
        files = reviews.get("assets")
        cols = ("to_primary", "to_replica", "conflicts")
        if isinstance(files, dict) and all(type(files.get(k)) is int and files[k] >= 0 for k in cols):
            result["assets"] = {k: files[k] for k in cols}
        return result
    return None


def _failure(message):
    reason = str(message).casefold()
    if "진행 중" in reason or "busy" in reason:
        return "다른 작업이 끝난 뒤 다시 시도해 주세요."
    if any(word in reason for word in ("ssh", "connect", "timed out", "접속", "연결")):
        return "두 컴퓨터의 네트워크 연결과 AI4S 접속 설정을 확인해 주세요."
    if "버전" in reason or "protocol" in reason:
        return "두 컴퓨터의 AI4S 버전을 확인해 주세요."
    return "AI4S의 동기화 기록을 확인해 주세요."


class PeerBridge:
    def __init__(self):
        self._lock = threading.Lock()
        self._child = None
        self._previous = None

    def request(self, *, start=False):
        with self._lock:
            try:
                return self._request(start)
            except (ImportError, OSError, RuntimeError):
                return 503, dict(state="unavailable", error="AI4S 동기화 폴더와 실행 권한을 확인해 주세요.")

    def _request(self, start):
        cfg = _read(Path(os.environ.get("AI4SKG_PEER") or Path.home() / ".config/ai4skg/peer.json"))
        role, peer = cfg.get("role"), cfg.get("peer")
        if (role not in ("primary", "replica") or not isinstance(peer, dict)
                or not peer.get("name") or not cfg.get("name")
                or (role == "replica" and not peer.get("ssh"))
                or (peer.get("ssh") and not peer.get("path"))):
            return (503 if start else 200), dict(state="unavailable", error="AI4S에서 두 컴퓨터의 동기화 설정을 확인해 주세요.")
        root = _project(role)
        if root is None:
            return (503 if start else 200), dict(state="unavailable", error="이 컴퓨터의 AI4S 설치 경로와 실행 환경을 확인해 주세요.")
        folder = root / "data/peer"
        record = _read(folder / "state.json")
        state = record.get("state", "none")
        step = record.get("step")
        held = _held(folder / "lock")
        # The initiating mini can be waiting for the laptop even after the CLI has exited.
        expires = record.get("expires")
        reverse = (record.get("reverse") is True and state == "running"
                   and type(expires) in (int, float) and expires > time.time())
        pending = self._child is not None and self._child.poll() is None
        if held or pending or reverse or (state == "queued" and _recent_queue(folder / "state.json")):
            active = state == "running" and (held or reverse)
            return (409 if start else 200), dict(
                state="running" if active else "queued",
                step=step if active and isinstance(step, str) and step in STEPS else None,
                reverse=reverse)
        # Successful syncs started at the other end update only base.json here.
        base = _read(folder / "base.json")
        last = _timestamp(base.get("synced_at"))
        if start:
            command = [str(root / ".venv/bin/python"), "-I", "-B", "-m", "ai4skg.cli",
                       "--data", str(root / "data"), "peer", "sync", "--trigger", "manual"]
            folder.mkdir(mode=0o700, exist_ok=True)
            with open(folder / "peer.log", "ab", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW, 0o600)) as log:
                self._child = subprocess.Popen(command, cwd=root, start_new_session=True,
                                               stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            self._previous = record, last
            return 202, dict(state="queued")

        # A command that exited before writing a record did not complete the previous successful sync.
        if self._child is not None and (record, last) == self._previous:
            return 200, dict(state="failed", error="동기화를 시작하지 못했습니다. AI4S 실행 환경을 확인해 주세요.")
        finished = _timestamp(record.get("finished")) or _timestamp(record.get("started"))
        if last and (not finished or last > finished):
            return 200, dict(state="done", finished=last, reviews=_counts(base.get("summary")))
        if state == "done":
            return 200, dict(state="done", finished=finished, reviews=_counts(record.get("summary")))
        if state in ("failed", "running", "queued"):
            message = _failure(record.get("error")) if state == "failed" else (
                "맥북의 응답 시간이 지났습니다. 연결을 확인하고 다시 시도해 주세요."
                if record.get("reverse") else "동기화가 중단되었습니다. 다시 시도해 주세요.")
            return 200, dict(state="failed", finished=finished, error=message)
        return 200, dict(state="none")
