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
    def test_direct_paper_assets_receive_public_render_and_restore(self):
        import os
        import review_to_html

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            papers = root / "papers"
            (root / "pub").mkdir()
            (root / "pub" / "index.html").write_text("list")
            for slug in ("001_Public", "002_Local"):
                (papers / slug).mkdir(parents=True)
                (papers / slug / "review.md").write_text("# review")
                (papers / slug / "index.html").write_text("local buttons")

            def render(*, slugs):
                self.assertEqual(os.environ["PC_PUBLIC_BUILD"], "1")
                self.assertEqual(set(slugs), {"001_Public", "002_Local"})
                for slug in slugs:
                    (papers / slug / "index.html").write_text("public buttons")

            with patch.object(deploy, "PAPERS_DIR", papers), \
                 patch.object(deploy, "_deploy_slugs", return_value=["001_Public"]), \
                 patch.object(deploy, "get_topic_dir", side_effect=lambda t: root / t), \
                 patch.object(review_to_html, "_run_review_to_html", side_effect=render), \
                 patch("build_topic_index._run_topic_index", autospec=True):
                snaps = deploy._render_public_copies(["pub"])
                direct = papers / "002_Local" / "index.html"
                self.assertEqual(direct.read_text(), "public buttons")
                deploy._restore_full_copies(snaps)
                self.assertEqual(direct.read_text(), "local buttons")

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
