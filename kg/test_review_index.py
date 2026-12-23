"""Offline review-index checks against real parsers and a private temporary corpus."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import review_index


class ReviewIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.papers = self.root / "docs/papers"
        self.folder = self.papers / "001_Test"
        self.folder.mkdir(parents=True)
        self.review = self.folder / "review.md"
        self.text = self.folder / "text.md"
        self.index = self.papers / "_papers_index.json"
        self.output = self.root / ".cache/kg-peer/text.json"
        self.index.write_text(json.dumps([{"slug": self.folder.name}]))
        self.review.write_text("# Readout\n## Essence\n"
                               "Updated methods prevent measurements leaking across evaluation folds.\n")
        self.text.write_text("Model baseline experiment dataset accuracy was 93% after training.\n"
                             "## References\nReference-only marker.\n")
        self.enterContext(patch.dict(os.environ, SKIP_ZOTERO_KEYS="1"))
        self.enterContext(patch.object(sys, "path", [str(review_index.ROOT / "pipeline"), *sys.path]))
        import build_search_index
        self.parser = build_search_index
        self.enterContext(patch.object(self.parser, "PAPERS_DIR", self.papers))
        self.enterContext(patch.object(self.parser, "DOCS_DIR", self.papers.parent))
        self.enterContext(patch.object(self.parser, "get_google_key", side_effect=AssertionError("paid API")))

    def build(self):
        review_index.build(self.root)
        return json.loads(self.output.read_bytes())

    def test_indexes_review_and_source_but_never_private_notes(self):
        notes = self.folder / "notes.md"
        notes.write_text("Private note which should never appear in the shared paper index.")
        private = self.root / "docs/notes/topic"
        private.mkdir(parents=True)
        (private / "private.md").write_text("Another private note, unrelated to the paper.")
        result = self.build()
        self.assertEqual(list(result), [self.folder.name])
        item = result[self.folder.name]
        self.assertEqual(item["fingerprint"][1:], [hashlib.sha256(p.read_bytes()).hexdigest()
                                                   for p in (self.review, self.text)])
        chunks = dict(item["chunks"])
        self.assertIn("Updated methods", chunks["Essence"])
        self.assertIn("93%", chunks["Detail (1)"])
        self.assertNotIn("private", self.output.read_text().lower())
        self.assertNotIn("Reference-only", self.output.read_text())
        self.assertFalse((self.root / ".cache/kg-peer/cached_vectors.bin").exists())

    def test_incremental_build_tracks_review_text_and_membership_independently(self):
        first = self.build()
        stat = self.output.stat()
        (self.folder / "notes.md").write_text("Changed private notes")
        with patch.object(self.parser, "parse_review", side_effect=AssertionError("unnecessary parse")):
            self.assertEqual(self.build(), first)
        self.assertEqual(self.output.stat().st_ino, stat.st_ino)
        self.text.write_text(self.text.read_text().replace("93%", "85%"))
        self.assertIn("85%", dict(self.build()[self.folder.name]["chunks"])["Detail (1)"])
        self.review.write_text("Short fallback")
        self.text.unlink()
        self.assertEqual(self.build()[self.folder.name]["chunks"], [["Review", "Short fallback"]])
        second = self.papers / "002_New"
        second.mkdir()
        (second / "review.md").write_text("Another completed review")
        self.index.write_text(json.dumps([{"slug": second.name}]))
        self.assertEqual(list(self.build()), [second.name])

    def test_failed_refresh_preserves_published_payload(self):
        self.build()
        original = self.output.read_bytes()
        self.review.write_text("   ")
        with self.assertRaises(ValueError):
            self.build()
        self.review.unlink()
        with self.assertRaises(ValueError):
            self.build()
        self.review.symlink_to(self.text)
        with self.assertRaises(ValueError):
            self.build()
        self.review.unlink()
        self.review.write_text("A new review")
        with patch.object(review_index.os, "replace", side_effect=OSError("simulated failure")):
            with self.assertRaisesRegex(OSError, "simulated failure"):
                self.build()
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_rejects_path_traversal_and_symlinked_source_or_output(self):
        self.index.write_text(json.dumps([{"slug": "../other"}]))
        with self.assertRaises(ValueError):
            self.build()
        self.index.write_text(json.dumps([{"slug": self.folder.name}]))
        self.text.unlink()
        self.text.symlink_to(self.review)
        with self.assertRaises(ValueError):
            self.build()
        self.text.unlink()
        self.output.symlink_to(self.review)
        with self.assertRaises(ValueError):
            self.build()
        self.assertTrue(self.review.read_text().startswith("# Readout"))


if __name__ == "__main__":
    unittest.main()
