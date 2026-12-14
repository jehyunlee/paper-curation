"""Regression checks for byline selection and offline bibliography ingestion."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import build_bibliography_db as bib
from lib.author_identity import choose_byline


AUTHORS = ["Yijun Liu", "Jinzheng Yu", "Yang Xu", "Zhongyang Li", "Qingfu Zhu"]
HEADER = ("A Survey on Transformer Context Extension\n"
          "Yijun Liu1, Jinzheng Yu2, Yang Xu1, Zhongyang Li3, Qingfu Zhu1\nAbstract\n")
UNRELATED = ["Yue Wang", "John Doe"]


class BylineTests(unittest.TestCase):
    def test_036_confirmed_by_original(self):
        self.assertEqual(choose_byline(AUTHORS, UNRELATED, HEADER)[0], "index")
        self.assertEqual(choose_byline(UNRELATED, AUTHORS, HEADER)[0], "db")
        self.assertEqual(choose_byline(AUTHORS, UNRELATED)[0], "conflict")

    def test_title_does_not_count_as_et_al(self):
        header = "Metal extraction\nAlice Green¹ and Jess Long²\nAbstract"
        self.assertEqual(choose_byline(["Alice Green", "Jess Long"], UNRELATED, header)[0],
                         "index")

    def test_truncated_review_and_aliases(self):
        full = AUTHORS + ["Alex Green"]
        short = ["Liu, Y.", "J. Yu", *AUTHORS[2:]]
        self.assertEqual(choose_byline(short, full), ("db", ""))
        self.assertEqual(choose_byline(full, short), ("index", ""))
        self.assertEqual(choose_byline(["Alán Aspuru‐Guzik"], ["Alan Aspuru-Guzik"]),
                         ("db", ""))

    def test_order_disagreement(self):
        shuffled = [AUTHORS[0], AUTHORS[2], AUTHORS[1], *AUTHORS[3:]]
        self.assertEqual(choose_byline(AUTHORS, shuffled)[0], "conflict")
        self.assertEqual(choose_byline(AUTHORS, shuffled, HEADER)[0], "index")

    def test_weak_or_body_only_evidence(self):
        for header in ("Yijun Liu", "Liu Yu", "Abstract\n" + HEADER, " " * 2500 + HEADER):
            self.assertEqual(choose_byline(AUTHORS, UNRELATED, header)[0], "conflict")

    def test_a_middle_pair_cannot_establish_a_first_author(self):
        for separator in (", ", ",\n", "\n", " and\n"):
            header = f"Paper title\nAlice Alpha{separator}Bob Bravo and Cara Charlie\nAbstract"
            with self.subTest(separator=separator):
                for left, right in ((["Alice Alpha", "Wrong Person"], ["Bob Bravo", "Cara Charlie"]),
                                    (["Bob Bravo", "Cara Charlie"], ["Alice Alpha", "Wrong Person"])):
                    self.assertEqual(choose_byline(left, right, header)[0], "conflict")

    def test_a_single_matching_name_does_not_resolve_a_multi_author_dispute(self):
        header = "Paper title\nAlice Alpha and Dana Delta\nAbstract"
        self.assertEqual(choose_byline(["Alice Alpha"], UNRELATED, header)[0], "conflict")
        self.assertEqual(choose_byline(["Alice Alpha"], ["Bob Bravo"],
                                       "Paper title\nAlice Alpha\nAbstract")[0], "index")
        self.assertEqual(choose_byline(AUTHORS, UNRELATED, HEADER.replace(", ", ",\n"))[0], "index")

    def test_three_way_selection(self):
        names, source, reason = bib._reconcile_byline(
            {"authors": UNRELATED}, {"authors": AUTHORS},
            {"authors": ["Another Person", "Jane Doe"]}, HEADER)
        self.assertEqual((names, source), (AUTHORS, "review.frontmatter"))
        self.assertIn("mismatch", reason)


class IngestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = root / "test.sqlite"
        self.paper = root / "papers" / "036_survey"
        self.paper.mkdir(parents=True)
        self.entry = {"slug": self.paper.name, "title": "Transformer context extension",
                      "authors": AUTHORS}
        self.patch = mock.patch.multiple(
            bib, ROOT=root, PAPERS_DIR=self.paper.parent, locate_pdf=mock.Mock(return_value=None),
            reconcile_affiliations=mock.Mock(return_value=[]))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def ingest(self, names, header, title=None, **zotero):
        (self.paper / "text.md").write_text(header, encoding="utf-8")
        (self.paper / bib.SIDECAR_NAME).write_text(json.dumps({
            "schema": bib.SIDECAR_SCHEMA, "authors": names,
            "zotero": {"key": "TEST", "title": title or self.entry["title"], **zotero},
        }), encoding="utf-8")
        bib._build_unlocked([self.entry], self.db, offline=True, skip_zotero=True,
                            defer_consolidation=True)
        conn = sqlite3.connect(self.db)
        try:
            meta = json.loads(conn.execute("SELECT metadata_json FROM papers").fetchone()[0])
            rows = conn.execute("SELECT display_name, source FROM paper_authors "
                                "JOIN authors USING(author_id) ORDER BY author_order").fetchall()
        finally:
            conn.close()
        return meta, rows

    def stored_identity(self):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("SELECT doi, url FROM papers").fetchone()
        finally:
            conn.close()

    def test_index_conflict_blocks_every_local_doi_fallback_on_reingest(self):
        doi = "10.1234/rejected"
        url = f"https://doi.org/{doi}"
        self.entry.update(doi=doi)
        meta, _ = self.ingest(AUTHORS, "DOI: " + doi + "\n" + HEADER)
        self.assertEqual(meta["doi_status"], "verified")
        self.assertEqual(self.stored_identity(), (doi, url))
        self.entry["doi_status"] = "conflict"
        (self.paper / "review.md").write_text(f"---\ndoi: {doi}\n---\n", encoding="utf-8")
        with mock.patch.object(bib, "cached_doi_resolution", return_value=doi) as cached:
            meta, _ = self.ingest(AUTHORS, HEADER + "A citation: " + doi, DOI=doi, url=url)
        cached.assert_not_called()
        self.assertEqual(meta["doi_status"], "conflict")
        self.assertEqual(self.stored_identity(), ("", ""))

    def test_legacy_conflict_does_not_silently_switch_to_the_first_pdf_doi(self):
        self.entry.update(doi="10.1234/wrong", arxiv="2601.12345")
        meta, _ = self.ingest(AUTHORS, "DOI: 10.1234/other\n" + HEADER)
        self.assertEqual(meta["doi_status"], "conflict")
        self.assertEqual(self.stored_identity(), ("", "https://arxiv.org/abs/2601.12345"))

    def test_cached_resolution_is_checked_against_the_same_header(self):
        with mock.patch.object(bib, "cached_doi_resolution", return_value="10.1234/stale"):
            meta, _ = self.ingest(AUTHORS, "DOI: 10.1234/new\n" + HEADER)
        self.assertEqual(meta["doi_status"], "conflict")
        self.assertEqual(self.stored_identity(), ("", ""))

    def test_sidecar_title_and_actual_source(self):
        meta, rows = self.ingest(AUTHORS + ["Alex Green"], HEADER, "Cell membrane lipids")
        self.assertEqual(meta["byline_reason"], "sidecar_title_mismatch")
        self.assertEqual(rows, [(a, "papers_index.authors") for a in AUTHORS])
        _, rows = self.ingest(AUTHORS + ["Alex Green"], HEADER)
        self.assertEqual(rows[-1], ("Alex Green", "bibliography.json.authors"))

    def test_conflict_holds_new_rows_and_preserves_old_evidence(self):
        meta, rows = self.ingest(UNRELATED, "")
        self.assertEqual(meta["byline_source"], "conflict")
        self.assertEqual(rows, [])
        _, original = self.ingest(UNRELATED, HEADER)
        self.assertEqual(original, [(a, "papers_index.authors") for a in AUTHORS])
        self.assertEqual(bib.reconcile_affiliations.call_args.kwargs["authors"], AUTHORS)
        meta, rows = self.ingest(UNRELATED, "")
        self.assertEqual(meta["byline_source"], "conflict")
        self.assertEqual(rows, original)
        self.assertEqual(bib.reconcile_affiliations.call_args.kwargs["authors"], [])
