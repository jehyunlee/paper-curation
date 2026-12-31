"""Retired subjective ratings must not return through metadata/older Curio."""
from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))
import build_papers_index as indexer
import inject_frontmatter as frontmatter
from lib import corpus_store


RUBRIC = """## Evaluation

- **Novelty**: 4/5
- **Technical Soundness**: 4/5
- **Significance**: 4/5
- **Clarity**: 4/5
- **Overall**: 4/5

**총평**: Retired generated opinion.

"""
REVIEW = """# Synthetic scientific paper

> **저자**: Ada Researcher | **날짜**: 2026-12 | **DOI**: N/A

## Essence

A scientific summary with benchmark F1 scores.

## Evaluation

The authors evaluate accuracy on a held-out dataset.

## Limitation

Independent validation is needed.

"""
RATINGS = {"score": 4, "scores": {"overall": 4, "novelty": 4}, "verdict": "old opinion"}
SCIENTIFIC = {"evaluation": {"score": 0.91, "scores": [0.9, 0.92]},
              "similarity_score": 0.72, "citation_count": 120,
              "connections": [{"slug": "002_related", "score": 0.8}]}


class RetiredReviewMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.papers = Path(self.temporary.name) / "papers"
        self.papers.mkdir()
        self.slug = "001_Synthetic"
        self.paper = self.papers / self.slug
        self.paper.mkdir()
        (self.paper / "review.md").write_text(REVIEW + RUBRIC, encoding="utf-8")
        (self.paper / "text.md").write_text("Synthetic paper source text", encoding="utf-8")
        self.index_path = self.papers / "_papers_index.json"
        for module in (frontmatter, indexer):
            replace = patch.object(module, "PAPERS_DIR", str(self.papers))
            replace.start()
            self.addCleanup(replace.stop)

    def assert_no_ratings(self, value):
        for key in RATINGS:
            self.assertNotIn(key, value)

    def test_body_signals_extract_summary_only(self):
        signals = frontmatter._read_review_body_signals(self.paper / "review.md")
        self.assertEqual(signals, {"essence": "A scientific summary with benchmark F1 scores."})

    def test_frontmatter_ignores_old_index_ratings_and_keeps_classifications(self):
        paper = {"slug": self.slug, "title": "Synthetic scientific paper", "topics": ["demo"],
                 "classifications": {"demo": {"primary_category": "Methods"}}, **RATINGS}
        before = copy.deepcopy(paper)
        fm = frontmatter.build_frontmatter(paper, {}, None, "demo")
        self.assert_no_ratings(fm)
        self.assertEqual(fm["primary_category"], "Methods")
        self.assertIn("F1 scores", fm["essence"])
        self.assertEqual(paper, before)

    def test_serializer_filters_only_top_level_review_ratings(self):
        fm = {"schema_version": "v1", "title": "Synthetic", **RATINGS, **SCIENTIFIC}
        encoded = frontmatter.frontmatter_to_yaml(fm)
        parsed, _ = frontmatter.parse_frontmatter(encoded + "\n\n# Synthetic\n")
        self.assert_no_ratings(parsed)
        self.assertEqual(parsed["evaluation"], SCIENTIFIC["evaluation"])
        self.assertEqual(parsed["connections"], SCIENTIFIC["connections"])

    def test_inject_removes_generated_rubric_without_erasing_research_evaluation(self):
        # A legacy caller may still pass an already-serialized score block.
        yaml = '---\nschema_version: "v1"\ntitle: "Synthetic scientific paper"\nscore: 4\nscores:\n  overall: 4\n---'
        related = "\n## Related Papers\n\nSimilarity score: 0.72; keep this prose.\n"
        frontmatter.inject_into_review(self.paper / "review.md", yaml, related)
        actual = (self.paper / "review.md").read_text(encoding="utf-8")
        self.assertNotIn("Novelty", actual)
        self.assertNotIn("Retired generated opinion", actual)
        self.assertIn("## Evaluation\n\nThe authors evaluate accuracy", actual)
        self.assertIn("Similarity score: 0.72; keep this prose.", actual)
        parsed, _ = frontmatter.parse_frontmatter(actual)
        self.assert_no_ratings(parsed)

    def test_legacy_and_frontmatter_parsing_return_no_subjective_metadata(self):
        old = indexer.parse_review(self.slug)
        self.assert_no_ratings(old)
        self.assertIn("F1 scores", old["essence"])
        (self.paper / "review.md").write_text(
            '---\nschema_version: "v1"\ntitle: "Synthetic"\nscore: unparseable-old-value\n'
            'scores:\n  overall: old-rating\nessence: "Keep scientific summary"\n---\n' + REVIEW,
            encoding="utf-8")
        parsed = indexer.parse_review(self.slug)
        self.assert_no_ratings(parsed)
        self.assertEqual(parsed["essence"], "Keep scientific summary")

    def test_index_rebuild_drops_previous_ratings_but_preserves_other_metrics(self):
        previous = {"slug": self.slug, "title": "Synthetic scientific paper", "topics": ["demo"],
                    "classifications": {"demo": {"primary_category": "Methods"}}, **RATINGS, **SCIENTIFIC}
        self.index_path.write_text(json.dumps([previous]), encoding="utf-8")
        before_review = (self.paper / "review.md").read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            rebuilt = indexer._run_build_index("demo")
        self.assertEqual(len(rebuilt), 1)
        self.assert_no_ratings(rebuilt[0])
        for key, value in SCIENTIFIC.items():
            self.assertEqual(rebuilt[0][key], value)
        self.assertEqual(rebuilt[0]["classifications"], previous["classifications"])
        self.assertEqual((self.paper / "review.md").read_bytes(), before_review)

    def test_reserved_previous_row_does_not_reintroduce_ratings(self):
        (self.paper / "review.md").unlink()
        previous = {"slug": self.slug, "title": "Synthetic scientific paper", "key": "K", **RATINGS, **SCIENTIFIC}
        self.index_path.write_text(json.dumps([previous]), encoding="utf-8")
        corpus_store.reserve(self.papers, {"title": previous["title"], "key": "K"})
        with contextlib.redirect_stdout(io.StringIO()):
            rebuilt = indexer._run_build_index()
        self.assert_no_ratings(rebuilt[0])
        for key, value in SCIENTIFIC.items():
            self.assertEqual(rebuilt[0][key], value)

    def test_old_curio_registration_filters_fresh_and_previous_ratings(self):
        identity = {"key": "K", "title": "Synthetic scientific paper"}
        previous = {"slug": self.slug, **identity, **RATINGS, **SCIENTIFIC,
                    "classifications": {"demo": {"primary_category": "Methods"}}}
        self.index_path.write_text(json.dumps([previous]), encoding="utf-8")
        reservation = corpus_store.reserve(self.papers, identity)
        (self.paper / "index.html").write_text("<html>Existing review</html>", encoding="utf-8")
        (self.paper / "bibliography.json").write_text(json.dumps({"zotero": identity}), encoding="utf-8")
        entry = {**identity, **RATINGS, "score": 5, "scores": {"overall": 5},
                 "topics": ["demo"], "classifications": {}, "tags": ["papercurio-generated"]}
        before = copy.deepcopy(entry)
        result = corpus_store.register(self.papers, self.slug, reservation["token"], entry, defer_views=True)
        self.assertTrue(result["registered"])
        registered = json.loads(self.index_path.read_text(encoding="utf-8"))[0]
        self.assert_no_ratings(registered)
        for key, value in SCIENTIFIC.items():
            self.assertEqual(registered[key], value)
        self.assertEqual(registered["classifications"], previous["classifications"])
        self.assertEqual(entry, before)


if __name__ == "__main__":
    unittest.main()
