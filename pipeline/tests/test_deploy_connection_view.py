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
    def test_direct_paper_assets_only_render_selected_public_members(self):
        import os
        import review_to_html

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            papers = root / "papers"
            stage = root / "dist-public"
            (stage / "papers" / "001_Public").mkdir(parents=True)
            for slug in ("001_Public", "002_Local"):
                (papers / slug).mkdir(parents=True)
                (papers / slug / "review.md").write_text("# review")
                (papers / slug / "index.html").write_text("local buttons")

            def render(source, scope, folder, *, public_license):
                self.assertEqual(os.environ["PC_PUBLIC_BUILD"], "1")
                self.assertEqual(Path(folder).name, "001_Public")
                self.assertEqual(scope, "pub")
                self.assertEqual(public_license, "cc-by")
                return "public buttons"

            with patch.object(deploy, "PAPERS_DIR", papers), \
                 patch.object(review_to_html, "_deploy_topics", return_value={"pub"}), \
                 patch.object(review_to_html, "_paper_topics", return_value=["pub"]), \
                 patch.object(review_to_html, "convert_review", side_effect=render) as convert, \
                 patch("build_topic_index._run_topic_index", autospec=True) as topic:
                deploy._render_public_copies(stage, {"pub": {"001_Public"}}, {"001_Public": "cc-by"})
                topic.assert_called_once_with("pub", output_docs=stage)
                convert.assert_called_once()
                self.assertFalse((stage / "papers" / "002_Local").exists())
                self.assertEqual((stage / "papers" / "001_Public/index.html").read_text(), "public buttons")
                for slug in ("001_Public", "002_Local"):
                    self.assertEqual((papers / slug / "index.html").read_text(), "local buttons")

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

    def test_only_staged_connections_are_redacted(self):
        from lib.public_assets import stage_assets
        with tempfile.TemporaryDirectory() as d:
            docs, stage = Path(d) / "docs", Path(d) / "stage"
            (docs / "t1").mkdir(parents=True)
            (docs / "t1/index.html").touch()
            (docs / ".assetsignore").touch()
            path = docs / "t1" / "_paper_connections.json"
            full = json.dumps(FULL, ensure_ascii=False, indent=2).encode("utf-8")
            path.write_bytes(full)
            records = [{"slug": slug, "topics": ["t1"]} for slug in ("a", "b")]
            for record in records:
                folder = docs / "papers" / record["slug"]
                folder.mkdir(parents=True)
                (folder / "index.html").touch()
            (docs / "papers/_papers_index.json").write_text(json.dumps(records))
            stamp = path.stat().st_mtime_ns
            stage_assets(docs, stage, ["t1"], connection_view=deploy._public_connection_view)
            public = stage / "t1" / "_paper_connections.json"
            self.assertEqual(json.loads(public.read_text()),
                             {"a": deploy._public_connection_view(FULL)["a"][:1], "b": []})
            self.assertLess(public.stat().st_size, len(full))
            self.assertEqual(path.read_bytes(), full)
            self.assertEqual(path.stat().st_mtime_ns, stamp)


if __name__ == "__main__":
    unittest.main()
