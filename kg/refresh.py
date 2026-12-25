"""Explicit, bounded publication of the served corpus's offline KG."""
from __future__ import annotations

from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata

if __package__:
    from . import snapshots
else:
    import snapshots

ROUTE = "/api/kg/refresh"
BUSY = "논문 자료나 지식그래프를 갱신 중입니다. 잠시 후 다시 시도해 주세요."
INVALID = "논문 색인과 서지정보를 확인할 수 없습니다. 자료 갱신이 끝난 뒤 다시 시도해 주세요."
MISSING = "기존 그래프의 논문이 대량 누락되어 갱신을 중단했습니다. 논문 자료를 확인해 주세요."
FAILED = "지식그래프를 갱신하지 못했습니다. 잠시 후 다시 시도해 주세요."
SOURCE = Path(__file__).resolve().parents[1]
MAX_INDEX_BYTES = 64 * 1024 * 1024


class UnsafeInputs(ValueError):
    pass


def _slug(value):
    if (not isinstance(value, str) or not value.strip() or value in {".", ".."}
            or "/" in value or "\\" in value or any(ord(c) < 32 for c in value)):
        raise UnsafeInputs(INVALID)
    return unicodedata.normalize("NFC", value)


def _regular(path):
    if path.resolve() != path or not path.is_file() or not path.stat().st_size:
        raise UnsafeInputs(INVALID)


def _guarded_cli():
    """Run the original CLI with the preflight stamp checked under its publish lock."""
    from kg import build_knowledge_graph as builder

    before = json.loads(sys.stdin.buffer.read(65536))
    if not isinstance(before, dict) or set(before) != {"builder", "index", "db", "wal", "evidence"}:
        raise ValueError("invalid preflight stamp")
    build = builder.build

    def checked(index, database):
        # snapshots.publish has already captured its starting stamp here. A
        # replacement while starting the child or waiting for that lock must
        # not turn a previously validated corpus into an unvalidated snapshot.
        if snapshots.inputs(index, database) != before:
            raise UnsafeInputs(BUSY)
        return build(index, database)

    builder.build = checked
    return builder.main()


class RefreshService:
    def __init__(self, root, papers, *, timeout=60):
        self.root = Path(root).resolve()
        self.papers = Path(papers).resolve()
        self.index = self.papers / "_papers_index.json"
        self.database = self.papers.parent.parent / ".cache/bibliography.sqlite3"
        self.timeout = timeout
        self._lock = threading.Lock()

    def _state(self):
        folder = snapshots.resolve(self.root)
        state = snapshots.freshness(self.root, self.index, self.database)
        if folder != snapshots.resolve(self.root):
            return "stale", None
        return state, folder.name if folder != self.root else None

    def _validate(self):
        """Reject partial replacements without requiring a fully matched bibliography.

        Do not take a corpus writer lease: the publisher owns its own lock and
        verifies input stamps across its build. Long curation jobs may continue.
        """
        _regular(self.index)
        _regular(self.database)
        if self.index.stat().st_size > MAX_INDEX_BYTES:
            raise UnsafeInputs(INVALID)
        rows = json.loads(self.index.read_bytes())
        if not isinstance(rows, list) or not rows:
            raise UnsafeInputs(INVALID)
        current = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("title"), str) or not row["title"].strip():
                raise UnsafeInputs(INVALID)
            slug = _slug(row.get("slug"))
            if slug in current:
                raise UnsafeInputs(INVALID)
            current.add(slug)
            _regular(self.papers / row["slug"] / "review.md")

        deadline = time.monotonic() + 5
        # mode=ro sees committed WAL records; immutable=1 would silently miss them.
        with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            db.execute("PRAGMA query_only=ON")
            if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise UnsafeInputs(INVALID)
            registered = {_slug(slug) for slug, in db.execute("SELECT slug FROM papers")}
        if not registered.intersection(current):
            raise UnsafeInputs(INVALID)

        previous = snapshots.resolve(self.root) / "graph.sqlite3"
        _regular(previous)
        with closing(sqlite3.connect(previous.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            old = {_slug(json.loads(data)["slug"])
                   for data, in db.execute("SELECT data FROM nodes WHERE kind='paper'")}
        # Small, deliberate deletions are valid. A partial index, a different
        # corpus or a large unexplained loss needs an explicit data repair.
        allowed_missing = max(1, min(100, math.ceil(len(old) * 0.1)))
        if old and (not old.intersection(current) or len(old - current) > allowed_missing):
            raise UnsafeInputs(MISSING)

    def _build(self, before):
        if sys.version_info[:2] != (3, 12):
            raise RuntimeError("py312 required")
        # Isolated Python imports only this checkout, regardless of the server's
        # launch directory or PYTHONPATH. The original builder CLI stays in use.
        launcher = ("import sys; sys.path.insert(0,sys.argv.pop(1)); "
                    "from kg.refresh import _guarded_cli; raise SystemExit(_guarded_cli())")
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", launcher, str(SOURCE), "--refresh",
             "--index", str(self.index), "--db", str(self.database), "--output", str(self.root)],
            cwd=SOURCE, input=json.dumps(before).encode(), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=self.timeout, check=False,
        ).returncode

    def request(self):
        if not self._lock.acquire(blocking=False):
            return 409, {"error": BUSY}
        try:
            return self._request()
        except UnsafeInputs as exc:
            return 409, {"error": str(exc)}
        except subprocess.TimeoutExpired:
            return 503, {"error": "지식그래프 갱신 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요."}
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, RuntimeError):
            return 503, {"error": FAILED}
        finally:
            self._lock.release()

    def _request(self):
        state, version = self._state()
        if state == "fresh" and version:
            return 200, {"status": "fresh", "snapshot_id": version}
        if state != "stale":
            return 503, {"error": "기존 그래프 상태를 확인할 수 없습니다. 그래프 자료를 점검해 주세요."}
        before = snapshots.inputs(self.index, self.database)
        self._validate()
        if snapshots.inputs(self.index, self.database) != before:
            return 409, {"error": BUSY}
        result = self._build(before)
        state, version = self._state()
        if state == "fresh" and version:
            return 200, {"status": "fresh", "snapshot_id": version}
        if not result or snapshots.inputs(self.index, self.database) != before:
            return 409, {"error": BUSY}
        return 503, {"error": FAILED}
