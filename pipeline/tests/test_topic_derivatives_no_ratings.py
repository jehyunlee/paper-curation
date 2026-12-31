"""Legacy review ratings must not leak into downstream topic artifacts."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import build_category_summaries as categories  # noqa: E402
import build_slide_dossier as dossier  # noqa: E402
import compare_papers as compare  # noqa: E402
import extract_insights as insights  # noqa: E402
import generate_moc as moc  # noqa: E402


class TopicDerivativeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.papers = [
            {"slug": f"00{i}_demo", "title": title, "score": rating, "topics": ["demo"],
             "date": "2026", "essence": "Evaluation accuracy 91%"}
            for i, (title, rating) in enumerate([("First", 1), ("Second", 5)], 1)
        ]
        (self.root / "_papers_index.json").write_text(json.dumps(self.papers), encoding="utf-8")

    def test_summary_refresh_also_sanitizes_preserved_categories(self):
        path = self.root / "_category_summaries.json"
        with (
            patch.object(categories, "PAPERS_DIR", self.root),
            patch.object(categories, "get_topic_dir", return_value=self.root),
            patch.object(categories, "anthropic_client", return_value=object()),
            patch.object(categories, "_call_with_invariant_gate",
                         return_value=("한글 설명을 유지합니다." * 5, None)) as call,
        ):
            categories._run_category_summary("demo")
            self.assertEqual(call.call_count, 1)
            prompt = call.call_args.args[0]
            self.assertLess(prompt.index("First"), prompt.index("Second"))
            fresh = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("avg_score", fresh[0])
            self.assertTrue(all("score" not in paper for paper in fresh[0]["papers"]))
            self.assertEqual([p["title"] for p in fresh[0]["papers"]], ["First", "Second"])
            legacy = json.loads(path.read_text(encoding="utf-8"))
            legacy[0]["avg_score"] = 3
            legacy[0]["papers"][0]["score"] = 1
            path.write_text(json.dumps(legacy), encoding="utf-8")
            categories._run_category_summary("demo", categories=["Not being preserved"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), fresh)
            self.assertEqual(call.call_count, 1)

    def test_moc_insights_and_slide_evidence_ignore_legacy_ratings(self):
        with patch.object(moc, "PAPERS_DIR", self.root):
            moc.generate_moc_categories("demo", self.root)
        links = (self.root / "MOC_Categories.md").read_text(encoding="utf-8")
        block = insights._build_cat_block("Other", self.papers)
        for text in (links, block):
            self.assertNotIn("score:", text)
            self.assertLess(text.index("First"), text.index("Second"))
        self.assertIn("Evaluation accuracy 91%", block)
        evidence = dossier._rank_papers(self.papers, since=2025, limit=2)
        self.assertEqual([p["title"] for p in evidence], ["First", "Second"])
        self.assertTrue(all("score" not in p for p in evidence))

    def test_comparison_prompt_retains_research_metrics_without_legacy_verdict(self):
        sections = compare._parse_sections(
            "## Achievement\nEvaluation accuracy 91%\n\n"
            "## Evaluation\n| Overall | 5/5 |\n**총평**: LEGACY-VERDICT\n"
        )
        prompt = compare._build_prompt([
            dict(p, sections=sections, authors=[], category="Other", connections=[])
            for p in self.papers
        ])
        self.assertIn("Evaluation accuracy 91%", prompt)
        self.assertNotIn("LEGACY-VERDICT", prompt)
        self.assertNotIn("5/5", prompt)
        self.assertNotIn("### Evaluation", prompt)
