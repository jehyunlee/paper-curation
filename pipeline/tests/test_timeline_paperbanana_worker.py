"""generate_timelines image step: one PaperBanana worker process per call, killable."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import generate_timelines as timelines  # noqa: E402


def fake_worker(body: str) -> str:
    """A stand-in worker script: ``job`` (dict) and ``out`` (Path) are in scope."""
    return textwrap.dedent("""
        import json, sys, time
        from pathlib import Path
        job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        out = Path(job["output_path"])
    """) + textwrap.dedent(body)


class WorkerWatchdogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "candidate_1.png"
        fast = patch.multiple(timelines, _PB_POLL_INTERVAL_S=0.2, _PB_IDLE_TIMEOUT_S=1.5,
                              _PB_WALL_TIMEOUT_S=30, _PB_FILE_STABLE_S=0.5)
        fast.start()
        self.addCleanup(fast.stop)

    def use_worker(self, body):
        script = self.root / "worker.py"
        script.write_text(fake_worker(body), encoding="utf-8")
        worker = patch.object(timelines, "_PB_WORKER", str(script))
        worker.start()
        self.addCleanup(worker.stop)

    def test_written_image_is_ok_and_job_carries_the_narrative(self):
        self.use_worker("""
            print("[Planner] got", len(job["method"]), "chars", flush=True)
            out.write_bytes(b"PNG" * 100)
            sys.exit(0)
        """)
        status, tail = timelines._pb_call_with_watchdog("method text", "caption", str(self.output), 3)
        self.assertEqual(status, "ok")
        self.assertIn("[Planner] got 11 chars", tail)
        self.assertEqual(self.output.read_bytes(), b"PNG" * 100)
        self.assertFalse(Path(f"{self.output}.job.json").exists())

    def test_silent_worker_is_killed_on_idle_timeout(self):
        self.use_worker("""
            print("started", flush=True)
            Path(job["output_path"] + ".pid").write_text(str(__import__("os").getpid()))
            time.sleep(60)
        """)
        status, _tail = timelines._pb_call_with_watchdog("m", "c", str(self.output), 3)
        self.assertEqual(status, "idle_timeout")
        pid = int(Path(f"{self.output}.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_failed_worker_reports_its_output(self):
        self.use_worker("""
            print("ERROR: 429 RESOURCE_EXHAUSTED", flush=True)
            sys.exit(1)
        """)
        status, tail = timelines._pb_call_with_watchdog("m", "c", str(self.output), 3)
        self.assertEqual(status, "failed")
        self.assertIn("RESOURCE_EXHAUSTED", tail)
        self.assertTrue(timelines._is_gemini_transient(tail))

    def test_stable_file_counts_as_done_while_worker_wraps_up(self):
        self.use_worker("""
            out.write_bytes(b"PNG" * 10)
            while True:
                print("wrapping up", flush=True)
                time.sleep(0.2)
        """)
        status, _tail = timelines._pb_call_with_watchdog("m", "c", str(self.output), 3)
        self.assertEqual(status, "file_complete")

    def test_stale_output_is_removed_before_the_call(self):
        self.output.write_bytes(b"old")
        self.use_worker("sys.exit(3)")
        status, _tail = timelines._pb_call_with_watchdog("m", "c", str(self.output), 3)
        self.assertEqual(status, "failed")
        self.assertFalse(self.output.exists())


class RetryPolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = str(Path(tmp.name) / "c.png")
        quick = patch.multiple(timelines, _GEMINI_RETRY_SCHEDULE=[0.01, 0.01], _GEMINI_BUDGET_S=60)
        quick.start()
        self.addCleanup(quick.stop)

    def test_killed_call_is_retried_then_succeeds(self):
        outcomes = iter([("idle_timeout", ""), ("ok", "")])

        def call(method, caption, output_path, rounds):
            status, tail = next(outcomes)
            if status == "ok":
                Path(output_path).write_bytes(b"x" * 2048)
            return status, tail
        with patch.object(timelines, "_pb_call_with_watchdog", side_effect=call) as pb:
            self.assertEqual(timelines.generate_with_paperbanana("m", "c", self.output), 2.0)
        self.assertEqual(pb.call_count, 2)

    def test_non_transient_failure_raises(self):
        with patch.object(timelines, "_pb_call_with_watchdog",
                          return_value=("failed", "ModuleNotFoundError: No module named 'agents'")):
            with self.assertRaisesRegex(RuntimeError, "No module named 'agents'"):
                timelines.generate_with_paperbanana("m", "c", self.output)

    def test_transient_failures_give_up_after_the_schedule(self):
        with patch.object(timelines, "_pb_call_with_watchdog",
                          return_value=("failed", "503 UNAVAILABLE")) as pb:
            self.assertIsNone(timelines.generate_with_paperbanana("m", "c", self.output))
        self.assertEqual(pb.call_count, 3)

    def test_candidates_continue_after_a_failed_one(self):
        kbs = iter([None, 12.0, 9.0])
        with patch.object(timelines, "generate_with_paperbanana", side_effect=lambda *a: next(kbs)), \
             patch.object(timelines.time, "sleep"):
            results = timelines.generate_candidates("m", "c", "category_x", "/tmp/none", n=3)
        self.assertEqual([i for i, _, _ in results], [2, 3])


class WorkerScriptTests(unittest.TestCase):
    def test_real_worker_refuses_a_missing_job_argument(self):
        proc = subprocess.run([sys.executable, str(PIPELINE / "lib" / "paperbanana_worker.py")],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage", proc.stderr)


if __name__ == "__main__":
    unittest.main()
