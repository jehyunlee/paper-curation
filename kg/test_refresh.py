"""Only temporary corpora and loopback fixture servers are used here."""
from contextlib import closing
import fcntl
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from kg import build_knowledge_graph as builder, refresh, snapshots
from kg.chat import ChatError, GraphCorpus
from kg.serve import create_server


class RefreshTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "kg"
        self.root.mkdir()
        self.papers = self.base / "docs/papers"
        self.papers.mkdir(parents=True)
        self.index = self.papers / "_papers_index.json"
        self.database = self.base / ".cache/bibliography.sqlite3"
        self.database.parent.mkdir()
        self.rows = [{"slug": slug, "title": "Example " + slug, "topics": ["demo"]}
                     for slug in ("001_예시", "002_Two", "003_Three")]
        for row in self.rows:
            folder = self.papers / row["slug"]
            folder.mkdir()
            (folder / "review.md").write_text("# " + row["title"] + "\n\n## Essence\nA synthetic review.\n")
        self.write_index()
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript("""
                CREATE TABLE papers (paper_id INTEGER, slug TEXT);
                CREATE TABLE authors (author_id INTEGER, display_name TEXT);
                CREATE TABLE paper_authors (paper_id INTEGER, author_id INTEGER, author_order INTEGER,
                    is_first_author INTEGER, is_corresponding_author INTEGER);
                CREATE TABLE institutions (institution_id INTEGER,institution_name TEXT,country_name_en TEXT,
                    parent_name TEXT,parent_ror_id TEXT,ror_id TEXT,name_source TEXT,source TEXT);
                CREATE TABLE paper_institutions (paper_id INTEGER,institution_id INTEGER,country_name TEXT,source TEXT);
                CREATE TABLE paper_author_institutions (paper_id INTEGER,author_id INTEGER,institution_id INTEGER,source TEXT);
                CREATE TABLE paper_connections (paper_id INTEGER,related_paper_id INTEGER,relation TEXT,reason TEXT,source TEXT);
            """)
            db.executemany("INSERT INTO papers VALUES (?,?)", enumerate((r["slug"] for r in self.rows), 1))
            db.commit()
        self.version = self.publish().name
        self.service = refresh.RefreshService(self.root, self.papers)

    def write_index(self):
        self.index.write_text(json.dumps(self.rows, ensure_ascii=False))

    def change_index(self):
        self.rows[0]["title"] += " revised"
        self.write_index()

    def publish(self):
        return snapshots.publish(self.root, self.index, self.database, builder.build, builder.write_snapshot)

    def test_fresh_noop_and_real_offline_subprocess_publish(self):
        with patch.object(self.service, "_build") as run:
            self.assertEqual(self.service.request(), (200, {"status": "fresh", "snapshot_id": self.version}))
            run.assert_not_called()
        self.change_index()
        before = [hashlib.sha256(p.read_bytes()).digest() for p in (self.index, self.database)]
        status, result = self.service.request()
        self.assertEqual(status, 200, result)
        self.assertNotEqual(result["snapshot_id"], self.version)
        self.assertEqual(result["status"], "fresh")
        self.assertEqual(before, [hashlib.sha256(p.read_bytes()).digest() for p in (self.index, self.database)])
        corpus = GraphCorpus(self.root, self.papers)
        with self.assertRaises(ChatError) as stale:
            corpus.revision({"snapshot_id": self.version})
        self.assertEqual(stale.exception.status, 409)
        scope = {"snapshot_id": result["snapshot_id"]}
        corpus.check_revision(scope, corpus.revision(scope), inputs=True)
        with patch.object(self.service, "_build") as run:
            self.assertEqual(self.service.request(), (200, result))
            run.assert_not_called()

    def test_small_deletion_and_partial_bibliography_are_allowed(self):
        self.rows.pop()
        self.write_index()
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("DELETE FROM papers WHERE paper_id > 1")
            db.execute("INSERT INTO papers VALUES (99, 'outside-this-index')")
            db.commit()
        status, result = self.service.request()
        self.assertEqual(status, 200, result)
        self.assertEqual(snapshots.freshness(self.root, self.index, self.database), "fresh")

    def test_corrupt_empty_duplicate_missing_and_escaped_inputs_never_build(self):
        original = self.index.read_bytes()
        mutations = [b"[]", b"[", b"{}", json.dumps([self.rows[0], self.rows[0]]).encode(),
                     json.dumps([dict(self.rows[0], slug="../outside")]).encode(),
                     json.dumps([dict(self.rows[0], title="")]).encode(),
                     json.dumps([dict(self.rows[0], slug="004_Missing")]).encode()]
        with patch.object(self.service, "_build") as run:
            for data in mutations:
                with self.subTest(data=data[:20]):
                    self.index.write_bytes(data)
                    self.assertIn(self.service.request()[0], (409, 503))
                    self.assertEqual(snapshots.resolve(self.root).name, self.version)
            self.index.write_bytes(original)
            self.change_index()
            review = self.papers / self.rows[0]["slug"] / "review.md"
            review.unlink()
            review.symlink_to(self.papers / self.rows[1]["slug"] / "review.md")
            self.assertEqual(self.service.request()[0], 409)
            run.assert_not_called()

    def test_large_missing_set_and_wrong_database_preserve_existing_graph(self):
        self.index.write_text(json.dumps(self.rows[:1]))
        with patch.object(self.service, "_build") as run:
            self.assertEqual(self.service.request(), (409, {"error": refresh.MISSING}))
            self.write_index()
            with closing(sqlite3.connect(self.database)) as db:
                db.execute("UPDATE papers SET slug = 'unrelated'")
                db.commit()
            self.assertEqual(self.service.request(), (409, {"error": refresh.INVALID}))
            self.database.write_bytes(b"not a database")
            self.assertEqual(self.service.request()[0], 503)
            self.database.unlink()
            self.assertEqual(self.service.request()[0], 409)
            run.assert_not_called()
        self.assertEqual(snapshots.resolve(self.root).name, self.version)

    def test_same_server_does_not_launch_duplicate_builds(self):
        self.change_index()
        entered, release = threading.Event(), threading.Event()
        results = []

        def build(before):
            entered.set()
            self.assertTrue(release.wait(3))
            self.publish()
            return 0

        with patch.object(self.service, "_build", side_effect=build) as run:
            thread = threading.Thread(target=lambda: results.append(self.service.request()))
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.service.request(), (409, {"error": refresh.BUSY}))
            finally:
                release.set()
                thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results[0][0], 200)
            self.assertEqual(run.call_count, 1)

    def test_publisher_lock_timeout_is_bounded_and_releases_request_guard(self):
        self.change_index()
        self.service.timeout = 0.15
        with (self.root / "snapshots/.publish.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            status, result = self.service.request()
        self.assertEqual(status, 503)
        self.assertIn("시간이 초과", result["error"])
        self.assertEqual(snapshots.resolve(self.root).name, self.version)
        self.assertTrue(self.service._lock.acquire(blocking=False))
        self.service._lock.release()

    def test_exit_success_alone_is_not_success_and_changes_are_retryable(self):
        self.change_index()
        with patch.object(self.service, "_build", return_value=0):
            self.assertEqual(self.service.request(), (409, {"error": refresh.BUSY}))

        def changed(before):
            self.change_index()
            return 1

        with patch.object(self.service, "_build", side_effect=changed):
            self.assertEqual(self.service.request(), (409, {"error": refresh.BUSY}))
        with patch.object(self.service, "_build", side_effect=OSError("private path and token")):
            self.assertEqual(self.service.request(), (503, {"error": refresh.FAILED}))
        self.assertEqual(snapshots.resolve(self.root).name, self.version)

    def test_subprocess_uses_only_fixed_server_paths_and_suppresses_output(self):
        before = snapshots.inputs(self.index, self.database)
        with patch.object(refresh.subprocess, "run", return_value=Mock(returncode=1)) as run:
            self.assertEqual(self.service._build(before), 1)
        args, = run.call_args.args
        self.assertEqual(args[1:4], ["-I", "-B", "-c"])
        self.assertEqual(args[-7:], ["--refresh", "--index", str(self.index), "--db", str(self.database),
                                     "--output", str(self.root)])
        self.assertEqual(run.call_args.kwargs["timeout"], 60)
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), before)
        for stream in ("stdout", "stderr"):
            self.assertEqual(run.call_args.kwargs[stream], subprocess.DEVNULL)

    def test_child_rejects_inputs_replaced_after_preflight(self):
        original = self.index.read_bytes()
        real_build = self.service._build
        for replacement in (b"[]", json.dumps(self.rows[:1]).encode(), None):
            with self.subTest(replacement=replacement):
                self.index.write_bytes(original)
                self.change_index()

                def replace(before):
                    if replacement is None:
                        self.index.unlink()
                    else:
                        self.index.write_bytes(replacement)
                    return real_build(before)

                with patch.object(self.service, "_build", side_effect=replace):
                    self.assertIn(self.service.request()[0], (409, 503))
                self.assertEqual(snapshots.resolve(self.root).name, self.version)

    def test_child_rechecks_after_waiting_for_publish_lock(self):
        self.change_index()
        before = snapshots.inputs(self.index, self.database)
        results = []
        with (self.root / "snapshots/.publish.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # The child can only reach its build callback after this flock is
            # released, regardless of how quickly its Python imports finish.
            thread = threading.Thread(target=lambda: results.append(self.service._build(before)))
            thread.start()
            self.index.write_text("[]")
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [1])
        self.assertEqual(snapshots.resolve(self.root).name, self.version)


class RefreshHTTPTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        (root / "kg").mkdir()
        (root / "docs/papers").mkdir(parents=True)
        self.server = create_server(0, kg_root=root / "kg", papers_root=root / "docs/papers")
        self.server.refresh.request = Mock(return_value=(200, {"status": "fresh", "snapshot_id": "test-version"}))
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, *, method="POST", path=refresh.ROUTE, body=b"{}", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=headers if headers is not None else {
                "Origin": self.origin, "Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_exact_post_empty_object_and_same_origin_required(self):
        for headers in ({"Content-Type": "application/json"},
                        {"Origin": "https://example.org", "Content-Type": "application/json"},
                        {"Origin": self.origin, "Content-Type": "text/plain"}):
            self.assertEqual(self.request(headers=headers)[0], 403)
        for body in (b"[]", b"null", b"{", b'{"index":"elsewhere"}', b'{"snapshot_id":"old"}'):
            self.assertEqual(self.request(body=body)[0], 400)
        self.assertEqual(self.request(body=b" " * 65)[0], 413)
        self.assertEqual(self.request(path=refresh.ROUTE + "?force=1")[0], 404)
        self.assertEqual(self.request(method="GET", body=None)[0], 404)
        self.server.refresh.request.assert_not_called()
        status, body = self.request(body=b" { } ")
        self.assertEqual((status, json.loads(body)), (200, {"status": "fresh", "snapshot_id": "test-version"}))
        self.server.refresh.request.assert_called_once_with()

    def test_status_get_remains_read_only_and_safe_errors_keep_status(self):
        status, body = self.request(method="GET", path="/snapshot-status.json", body=None)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "unavailable")
        self.server.refresh.request.assert_not_called()
        for code in (409, 503):
            self.server.refresh.request.return_value = (code, {"error": refresh.BUSY})
            status, body = self.request()
            self.assertEqual((status, json.loads(body)), (code, {"error": refresh.BUSY}))


if __name__ == "__main__":
    unittest.main()
