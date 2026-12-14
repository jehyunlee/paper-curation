"""HTTP regression checks for the standalone KG server's file boundaries."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from kg.serve import create_server, probe_server


class KnowledgeGraphServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.kg = self.root / "kg"
        self.papers = self.root / "docs" / "papers"
        self.kg.mkdir()
        self.paper = self.papers / "001_한글 논문"
        (self.paper / "figures").mkdir(parents=True)
        (self.kg / "index.html").write_text("KG home", encoding="utf-8")
        (self.paper / "index.html").write_text("Local review", encoding="utf-8")
        (self.paper / "figures" / "fig1.svg").write_text("<svg/>")
        (self.root / "secret.txt").write_text("must never be served")
        (self.kg / "escape.txt").symlink_to(self.root / "secret.txt")
        (self.paper / "escape.txt").symlink_to(self.root / "secret.txt")
        self.server = create_server(0, kg_root=self.kg, papers_root=self.papers)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request_details(self, path, method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), {key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()

    def request(self, path, method="GET"):
        status, body, _ = self.request_details(path, method)
        return status, body

    def test_serves_kg_and_unicode_paper_assets(self):
        self.assertEqual(self.request("/"), (200, b"KG home"))
        prefix = "/papers/" + quote(self.paper.name)
        self.assertEqual(self.request(prefix + "/index.html"), (200, b"Local review"))
        self.assertEqual(self.request(prefix + "/figures/fig1.svg"), (200, b"<svg/>"))
        self.assertEqual(self.request(prefix + "/index.html", "HEAD"), (200, b""))

    def test_health_and_matching_server_identity(self):
        status, body = self.request("/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["app"], "paper-curation-kg")
        self.assertEqual(probe_server(self.port, self.kg), "running")
        self.assertEqual(probe_server(self.port, self.root / "other-kg"), "occupied")

    def test_snapshot_edges_status_and_private_artifacts(self):
        from kg import snapshots, build_knowledge_graph as builder
        index = self.papers / "_papers_index.json"
        index.write_text(json.dumps([{"slug": self.paper.name, "title": "Test", "topics": ["test"]}]))
        version = snapshots.publish(self.kg, index, self.root / ".cache/bibliography.sqlite3",
                                    builder.build, builder.write_snapshot)
        status, body = self.request("/snapshot-status.json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "fresh", "snapshot_id": version.name})
        entry = json.loads(self.request("/views/overview.json")[1])
        edge = entry["edges"][0]
        query = f"/api/kg/edges?snapshot_id={version.name}&source={edge['source']}&target={edge['target']}"
        status, body = self.request(query)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["edges"][0]["relation"], edge["relation"])
        self.assertEqual(self.request(query.replace(version.name, "old"))[0], 409)
        self.assertEqual(self.request(query + "&target=bad")[0], 400)
        self.assertEqual(self.request_details(query, headers={"Origin": "https://example.org"})[0], 403)
        self.assertEqual(self.request(f"/snapshots/{version.name}/graph.sqlite3")[0], 403)
        index.write_text("[]")
        self.assertEqual(json.loads(self.request("/snapshot-status.json")[1])["status"], "stale")

    def test_rejects_traversal_and_symlinks_outside_allowed_roots(self):
        prefix = "/papers/" + quote(self.paper.name)
        for path in (
            "/../secret.txt", "/%2e%2e/secret.txt", "/.git/config",
            "/escape.txt", prefix + "/escape.txt",
            prefix + "/../../secret.txt", "/papers/_papers_index.json", "/papers/",
            "/%00", "/..%5csecret.txt",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 403)

    def test_recognizes_legacy_kg_without_changing_the_listener(self):
        (self.kg / "metadata.json").write_text(json.dumps({
            "schema_version": "paper-curation-kg-1", "scope": "all_papers",
        }))
        legacy = ThreadingHTTPServer(("127.0.0.1", 0), partial(
            SimpleHTTPRequestHandler, directory=str(self.kg),
        ))
        thread = threading.Thread(target=legacy.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertEqual(probe_server(legacy.server_address[1], self.kg), "legacy")
            self.assertTrue(thread.is_alive())
        finally:
            legacy.shutdown()
            legacy.server_close()
            thread.join(timeout=2)

    def test_json_gzip_negotiation_and_head(self):
        raw = json.dumps({"nodes": [{"label": "한글"}]}, ensure_ascii=False).encode()
        source = self.kg / "catalog.json"
        sidecar = self.kg / "catalog.json.gz"
        source.write_bytes(raw)
        compressed = gzip.compress(raw)
        sidecar.write_bytes(compressed)
        for encoding in ("gzip", "br, gzip;q=0.5", "*"):
            with self.subTest(encoding=encoding):
                status, body, headers = self.request_details("/catalog.json", headers={"Accept-Encoding": encoding})
                self.assertEqual(status, 200)
                self.assertEqual(gzip.decompress(body), raw)
                self.assertEqual(headers["content-encoding"], "gzip")
                self.assertEqual(headers["content-type"], "application/json")
                self.assertEqual(headers["vary"], "Accept-Encoding")
                self.assertEqual(int(headers["content-length"]), len(compressed))
        status, body, headers = self.request_details("/catalog.json", "HEAD", {"Accept-Encoding": "gzip"})
        self.assertEqual((status, body), (200, b""))
        self.assertEqual(headers["content-encoding"], "gzip")
        self.assertEqual(int(headers["content-length"]), len(compressed))
        for encoding in ("", "br", "gzip;q=0", "gzip;q=0, *;q=1", "gzip;q=invalid"):
            with self.subTest(encoding=encoding):
                status, body, headers = self.request_details("/catalog.json", headers={"Accept-Encoding": encoding})
                self.assertEqual((status, body), (200, raw))
                self.assertNotIn("content-encoding", headers)
                self.assertEqual(int(headers["content-length"]), len(raw))

    def test_json_gzip_missing_stale_or_escaped_sidecar_falls_back(self):
        source = self.kg / "catalog.json"
        sidecar = self.kg / "catalog.json.gz"
        source.write_bytes(b'{"current": true}')
        for state in ("missing", "stale", "outside"):
            with self.subTest(state=state):
                if state == "stale":
                    sidecar.write_bytes(gzip.compress(b"stale"))
                    old = source.stat().st_mtime_ns - 1_000_000_000
                    os.utime(sidecar, ns=(old, old))
                elif state == "outside":
                    sidecar.unlink()
                    sidecar.symlink_to(self.root / "secret.txt")
                status, body, headers = self.request_details("/catalog.json", headers={"Accept-Encoding": "gzip"})
                self.assertEqual((status, body), (200, source.read_bytes()))
                self.assertNotIn("content-encoding", headers)


if __name__ == "__main__":
    unittest.main()
