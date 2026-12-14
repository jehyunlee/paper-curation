"""Synthetic Crossref fixtures written by the actual offline metrics renderer."""
from pathlib import Path
import tempfile
import unittest

from kg import citations
from pipeline.lib.metrics.store import write_references


class CitationsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.papers = {s: dict(slug=s, title="Study " + s, authors=["Same Author"],
                               doi="10.1234/" + s, doi_status="verified") for s in "abcd"}
        self.records = {}
        self.groups = {}

    def refs(self, slug, *items, **overrides):
        metadata = {k: self.papers[slug][k] for k in ("slug", "title", "doi")}
        entries = [dict(n=i, **(item if isinstance(item, dict) else dict(doi=item)))
                   for i, item in enumerate(items, 1)]
        return write_references(self.root / slug, references=entries, **{**metadata, **overrides})

    def project(self):
        self.edges, self.findings = {}, []
        counts = citations.project(self.root, self.papers, self.records, self.edges, self.findings, self.groups)
        self.assertEqual(counts["references"], counts["confirmed"] + sum(counts["reasons"].values()))
        self.assertEqual(counts["internal_candidates"], counts["confirmed"] + sum(counts["candidate_reasons"].values()))
        self.assertEqual(counts["confirmed"], len(self.edges))
        return counts

    def test_link_provenance_duplicate_and_self_work(self):
        path = self.refs("a", {"raw": "see doi:10.1234/c"}, "10.1234/B", "10.1234/b", "10.1234/a",
                         "10.48550/arxiv.2201.12345", "10.5678/elsewhere")
        stats = self.project()
        self.assertEqual(stats["reasons"], {"duplicate": 1, "same_work": 1, "without_doi": 1,
                                          "unsupported_doi": 1, "outside_corpus": 1})
        edge = self.edges["paper:a", "paper:b", "cites"]
        self.assertEqual(edge["provenance"], ["references.md"])
        self.assertEqual((edge["reference_number"], edge["doi"]), (2, "10.1234/b"))
        self.assertEqual(path.read_text().splitlines()[edge["line"] - 1], "2. [10.1234/B](https://doi.org/10.1234/B)")
        self.groups = {"a": "work:shared", "b": "work:shared"}
        self.assertEqual(self.project()["confirmed"], 0)

    def test_no_inference_from_db_only_unverified_or_conflicting_doi(self):
        self.refs("a", "10.1234/b", "10.1234/c", "10.1234/d")
        self.papers["b"].update(doi="", doi_status="missing")
        self.records["b"] = {"doi": "10.1234/b"}
        self.papers["c"].update(doi_status="unverified")
        self.records["d"] = {"doi": "10.1234/wrong"}
        self.assertEqual(self.project()["candidate_reasons"], {"target_missing": 1, "target_unverified": 1,
                                                             "target_conflict": 1})
        self.papers["a"].update(doi_status="unverified")
        self.assertEqual(self.project()["candidate_reasons"], {"source_unverified": 3})
        self.papers["a"].update(doi_status="conflict")
        self.assertEqual(self.project()["candidate_reasons"], {"source_conflict": 3})

    def test_ambiguous_doi_is_held_until_the_work_is_resolved(self):
        self.papers["d"].update(doi="10.1234/b")
        self.refs("a", "10.1234/b")
        self.refs("d", "10.1234/c")
        self.assertEqual(self.project()["candidate_reasons"], {"target_ambiguous": 1, "source_ambiguous": 1})
        self.groups = {"b": "work:b", "d": "work:b"}
        self.assertEqual(self.project()["confirmed"], 2)
        self.assertIn(("paper:a", "paper:b", "cites"), self.edges)

    def test_stale_files_malformed_counts_and_broken_links(self):
        for overrides in (dict(title="Other study"), dict(doi="10.1234/other"), dict(source="unknown")):
            with self.subTest(overrides=overrides):
                self.refs("a", "10.1234/b", **overrides)
                self.assertEqual(self.project()["confirmed"], 0)
                self.assertTrue(self.findings)
        path = self.refs("a", "10.1234/b")
        original = path.read_text()
        path.write_text(original.replace("count: 1", "count: 2"))
        self.assertEqual(self.project()["file_issues"], {"invalid_references": 1})
        path.write_text(original.replace("[10.1234/b]", "[10.1234/c]"))
        self.assertEqual(self.project()["reasons"], {"doi_link_mismatch": 1})
        path.rename(path.with_suffix(".bak"))
        path.symlink_to(path.with_suffix(".bak"))
        self.assertEqual(self.project()["file_issues"], {"unsafe_reference_path": 1})

    def test_publication_after_citing_work_requires_review(self):
        self.refs("a", "10.1234/b")
        self.records.update(a=dict(publication_date="2024"), b=dict(publication_date="2025"))
        self.assertEqual(self.project()["candidate_reasons"], {"chronology_conflict": 1})
        self.records["b"]["published_online_date"] = "2024-01"
        self.assertEqual(self.project()["confirmed"], 1)

    def test_co_citation_and_coupling_have_opposite_directions(self):
        for src in ("a", "b"):
            self.refs(src, "10.1234/c", "10.1234/d")
        self.assertEqual(self.project()["confirmed"], 4)
        self.edges["other"] = {"relation": "related_paper", "source": "paper:b", "target": "paper:a"}
        sources, targets = ("paper:a", "paper:b"), ("paper:c", "paper:d")
        self.assertEqual(citations.co_citation(self.edges), {targets: sources})
        self.assertEqual(citations.bibliographic_coupling(list(self.edges.values())), {sources: targets})


if __name__ == "__main__":
    unittest.main()
