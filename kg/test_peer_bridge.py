"""Exercise both sides of manual sync against a fake AI4S project only."""
from __future__ import annotations

import concurrent.futures
import fcntl
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import peer_bridge
from kg.serve import create_server


class PeerSyncTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.home / "settings.json"
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "AI4SKG_PEER": str(self.config),
                                                "AI4S_ROOT": ""}))
        self.spawn = self.enterContext(patch("kg.peer_bridge.subprocess.Popen"))
        self.spawn.return_value.poll.return_value = None
        self.bridge = peer_bridge.PeerBridge()
        self.project()

    def project(self, primary=False, root=None):
        self.config.write_text(json.dumps({
            "role": "primary" if primary else "replica", "name": "this",
            "peer": {"name": "other", "ssh": "" if primary else "PRIVATE_ALIAS", "path": "PRIVATE_PATH"}
        }))
        self.root = root or self.home / "Documents" / ("ai4s/ai4s knowledge graph" if primary else "내노트북/ai4s")
        for file in ("src/ai4skg/peer.py", ".venv/bin/python"):
            target = self.root / file
            target.parent.mkdir(parents=True)
            target.touch(mode=0o700)
        self.folder = self.root / "data/peer"
        self.folder.mkdir(parents=True)

    def record(self, **fields):
        (self.folder / "state.json").write_text(json.dumps(fields))

    def test_two_clicks_launch_one_local_cli_and_report_only_public_counts(self):
        self.assertEqual(self.bridge.request(), (200, {"state": "none"}))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.bridge.request(start=True)[0], range(2)))
        self.assertCountEqual(results, [202, 409])
        self.spawn.assert_called_once()
        args, kwargs = self.spawn.call_args
        self.assertEqual(args[0], [str(self.root / ".venv/bin/python"), "-I", "-B", "-m", "ai4skg.cli",
                                   "--data", str(self.root / "data"), "peer", "sync", "--trigger", "manual"])
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(kwargs["cwd"], self.root)
        self.assertNotIn("shell", kwargs)
        with (self.folder / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.record(state="running", step="reviews")
            self.assertEqual(self.bridge.request()[1]["step"], "reviews")
            # A separate page/server must also respect the CLI lock.
            self.assertEqual(peer_bridge.PeerBridge().request(start=True)[0], 409)
        counts = dict(to_primary=55, to_replica=2, deleted=3, conflicts=1, total=6840)
        self.record(state="done", finished="2026-12-17T11:00:00", log="PRIVATE",
                    summary={"reviews": dict(counts, confirmed_deleted=["PRIVATE"])})
        self.spawn.return_value.poll.return_value = 0
        result = self.bridge.request()[1]
        self.assertEqual(result["reviews"], counts)
        self.assertNotIn("PRIVATE", str(result))
        self.spawn.assert_called_once()

    def test_primary_reverse_request_outlives_cli_and_times_out(self):
        self.project(primary=True)
        self.assertEqual(self.bridge.request(start=True)[0], 202)
        self.assertEqual(self.spawn.call_args.kwargs["cwd"], self.root)
        self.spawn.return_value.poll.return_value = 0
        self.record(state="running", step="waiting", reverse=True, expires=time.time()+60)
        self.assertEqual(self.bridge.request()[1]["state"], "running")
        self.assertEqual(self.bridge.request(start=True)[0], 409)
        self.record(state="running", step="waiting", reverse=True, expires=time.time()-10)
        self.assertEqual(self.bridge.request()[1]["state"], "failed")
        self.spawn.assert_called_once()

    def test_remote_success_supersedes_local_failure_without_exposing_base(self):
        self.record(state="failed", finished="2026-12-16T10:00:00", error="SSH failed PRIVATE")
        result = self.bridge.request()[1]
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("PRIVATE", str(result))
        (self.folder / "base.json").write_text(json.dumps(
            dict(synced_at="2026-12-16T11:00:00", files=["PRIVATE"], summary={})))
        result = self.bridge.request()[1]
        self.assertEqual(result["state"], "done")
        self.assertNotIn("PRIVATE", str(result))
        self.spawn.assert_not_called()

    def test_already_queued_ai4s_sync_is_not_restarted(self):
        self.record(state="queued", trigger="manual")
        self.assertEqual(self.bridge.request(start=True)[0], 409)
        self.spawn.assert_not_called()
        self.record(state="done", summary={"reviews": {"state": "skipped", "reason": "PRIVATE"}})
        self.assertEqual(self.bridge.request()[1]["reviews"], {"state": "skipped"})

    def test_install_override_is_authoritative_and_failed_start_cannot_replay_success(self):
        os.environ["AI4S_ROOT"] = str(self.home / "custom location")
        self.assertEqual(self.bridge.request(start=True)[0], 503)
        self.spawn.assert_not_called()
        self.project(root=Path(os.environ["AI4S_ROOT"]))
        self.record(state="done", finished="2026-12-14T09:00:00")
        self.assertEqual(self.bridge.request(start=True)[0], 202)
        self.assertEqual(self.spawn.call_args.kwargs["cwd"], self.root)
        self.spawn.return_value.poll.return_value = 1
        self.assertEqual(self.bridge.request()[1]["state"], "failed")

    def test_http_requires_this_kg_origin_empty_json_and_exact_route(self):
        server = create_server(0, kg_root=self.home, papers_root=self.home)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = "http://127.0.0.1:" + str(port)

        def request(method="POST", path=peer_bridge.ROUTE, body="{}", **headers):
            client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                client.request(method, path, body if method == "POST" else None,
                               {"Content-Type": "application/json", **headers})
                response = client.getresponse()
                data = response.read()
                self.assertNotIn(b"PRIVATE", data)
                return response.status
            finally:
                client.close()

        self.assertEqual(request("GET"), 200)
        self.assertEqual(request(), 403)
        self.assertEqual(request(Origin="null"), 403)
        self.assertEqual(request(Host=f"untrusted.invalid:{port}", Origin=origin), 403)
        self.assertEqual(request(Origin=f"http://localhost:{port}"), 403)
        self.assertEqual(request(Origin=origin, **{"Sec-Fetch-Site": "cross-site"}), 403)
        self.assertEqual(request(Origin=origin, **{"Content-Type":"text/plain"}), 403)
        self.assertEqual(request(Origin=origin, body='{"path":"bad"}'), 400)
        self.assertEqual(request(Origin=origin, path=peer_bridge.ROUTE + "?path=x"), 404)
        self.spawn.assert_not_called()
        self.assertEqual(request(Origin=origin), 202)
        self.assertEqual(request(Origin=origin), 409)
        self.spawn.assert_called_once()
