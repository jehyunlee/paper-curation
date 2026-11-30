from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import prepare_deploy as deploy


FULL = {
    "a": [
        {
            "slug": "b", "relation": "alternative", "basis": "embedding",
            "reason": "long prose", "reasons": [{"relation": "alternative", "reason": "x"}],
            "reverse": "reverse prose", "model": "m",
            "evidence": {"cosine": 0.8123, "source_quote": "q", "target_quote": "t",
                         "provider": "p"},
        },
        {"slug": "c", "relation": "application", "basis": "llm", "reason": "r"},
    ],
    "b": [],
}


class PublicConnectionViewTest(unittest.TestCase):
    def test_keeps_only_fields_the_browser_reads(self):
        view = deploy._public_connection_view(FULL)
        self.assertEqual(view, {
            "a": [
                {"slug": "b", "relation": "alternative", "basis": "embedding",
                 "evidence": {"cosine": 0.8123}},
                {"slug": "c", "relation": "application", "basis": "llm"},
            ],
            "b": [],
        })

    def test_swap_records_full_bytes_and_restore_puts_them_back(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "t1").mkdir()
            (root / "t2").mkdir()  # topic without a connections file is skipped
            path = root / "t1" / "_paper_connections.json"
            full = json.dumps(FULL, ensure_ascii=False, indent=2).encode("utf-8")
            path.write_bytes(full)
            snaps = {}
            with patch.object(deploy, "get_topic_dir", lambda t: root / t):
                deploy._swap_public_connection_views(["t1", "t2"], snaps)
            self.assertEqual(list(snaps), [str(path)])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                             deploy._public_connection_view(FULL))
            self.assertLess(path.stat().st_size, len(full))
            deploy._restore_full_copies(snaps)
            self.assertEqual(path.read_bytes(), full)


if __name__ == "__main__":
    unittest.main()
