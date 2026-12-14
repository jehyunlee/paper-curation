"""DOI evidence boundaries and a reversible, offline index-only repair."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import audit_paper_identity as audit
import build_papers_index as build
from lib.doi_status import classify_doi


DOI = "10.1234/Example.12345678901234567890"


class DoiStatusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.papers = self.root / "docs" / "papers"
        self.folder = self.papers / "001_first"
        self.folder.mkdir(parents=True)
        self.index = self.papers / "_papers_index.json"
        self.source = self.folder / "text.md"

    def test_missing_and_no_independent_source(self):
        for doi in ("", None, "N/A", "10.48550/arXiv.1234.12345", "10.1007/sxxxxx-yyy-zzzz-1"):
            self.assertEqual(classify_doi(doi, self.folder), "missing")
        (self.folder / "review.md").write_text("DOI: " + DOI)
        self.assertEqual(classify_doi(DOI, self.folder), "unverified")
        self.source.write_text("DOI: 10.1177/ToBeAssigned")
        self.assertEqual(classify_doi(DOI, self.folder), "unverified")

    def test_identifier_normalization_and_complete_match(self):
        for line in ("DOI: " + DOI, "https://doi.org/" + DOI.lower(), "### DOI: " + DOI + "."):
            self.source.write_text("Title\n" + line + "\nAbstract\nDOI: 10.8888/other")
            self.assertEqual(classify_doi("doi:" + DOI, self.folder), "verified")
        self.source.write_text("DOI: " + DOI + "1")
        self.assertEqual(classify_doi(DOI, self.folder), "conflict")
        self.source.write_text("DOI: " + DOI + "\nDOI: 10.8888/other")
        self.assertEqual(classify_doi(DOI, self.folder), "conflict")

    def test_body_citations_and_truncated_identifiers(self):
        for prefix in ("## Abstract\n", "1. Introduction\n", "References\n", "Bibliography\n",
                       "See also\n", "[1] Authors (2025)\n", "According to ", " " * 2501):
            self.source.write_text("Title\n" + prefix + "https://doi.org/" + DOI)
            self.assertEqual(classify_doi(DOI, self.folder), "unverified", prefix)
        self.source.write_text(" " * (2500 - len(DOI)) + DOI + "extra")
        self.assertEqual(classify_doi(DOI, self.folder), "unverified")

    def test_yaml_and_legacy_rebuild(self):
        for review in (f"---\nschema_version: v1\ntitle: Sample\ndoi: {DOI}\n---\n",
                       f"# Sample\n> **DOI**: [{DOI}](https://doi.org/{DOI})\n"):
            with self.subTest(review=review), patch.object(build, "PAPERS_DIR", str(self.papers)):
                (self.folder / "review.md").write_text(review)
                self.source.write_text("No identifier")
                row = build.parse_review(self.folder.name)
                self.assertEqual(row["doi_status"], "unverified")
                self.assertIs(row["doi_verified"], False)
                self.source.write_text("DOI: " + DOI)
                with redirect_stdout(io.StringIO()):
                    row = build._run_build_index()[0]
                self.assertEqual(row["doi_status"], "verified")
                self.assertIs(row["doi_verified"], True)

    def test_audit_preserves_fields_backs_up_and_is_idempotent(self):
        rows = [{"slug": self.folder.name, "doi": DOI, "extra": {"nested": [1, "한글"]}},
                {"slug": "002_missing", "doi": "N/A", "doi_verified": True}]
        self.source.write_text("DOI: " + DOI)
        original = json.dumps(rows, ensure_ascii=False).encode() + b"\n"
        self.index.write_bytes(original)
        report = io.StringIO()
        with redirect_stdout(report):
            self.assertEqual(audit.main(["--papers-dir", str(self.papers)]), 0)
        self.assertEqual(json.loads(report.getvalue())["changed"], 2)
        self.assertEqual(self.index.read_bytes(), original)
        self.assertFalse((self.root / ".cache").exists())
        self.assertFalse((self.papers / "._papers_index.json.flock").exists())
        with patch.object(audit, "corpus_index_lock", wraps=audit.corpus_index_lock) as lock:
            result = audit.audit(self.papers, apply=True)
            lock.assert_called_once_with(self.papers.resolve())
        backup = Path(result["backup"])
        self.assertTrue(backup.is_relative_to((self.root / ".cache").resolve()))
        self.assertEqual(backup.read_bytes(), original)
        rows[0].update(doi_status="verified", doi_verified=True)
        rows[1].update(doi_status="missing", doi_verified=False)
        self.assertEqual(json.loads(self.index.read_text()), rows)
        self.assertEqual(audit.audit(self.papers, apply=True)["changed"], 0)
        self.assertEqual(list((self.root / ".cache").rglob("*.json")), [backup])

    def test_backup_failure_does_not_write_and_invalid_slug_is_refused(self):
        original = json.dumps([{"slug": self.folder.name}])
        self.index.write_text(original)
        with patch.object(audit, "atomic_write_bytes", side_effect=OSError("backup failed")):
            with self.assertRaises(OSError):
                audit.audit(self.papers, apply=True)
        self.assertEqual(self.index.read_text(), original)
        self.index.write_text('[{"slug": "../escape"}]')
        with self.assertRaises(ValueError):
            audit.audit(self.papers, apply=True)
