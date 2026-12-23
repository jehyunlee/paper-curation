"""Local recovery is a proof annotation, never an update to the source tables."""
from contextlib import closing, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from kg import byline, recover_evidence, relations, test_build_knowledge_graph as fixtures


class RecoveryTests(unittest.TestCase):
    names = ["Anna Smith", "Bob Jones", "Carol Star"]
    title = "A Test of Ordered Byline Recovery"
    author_line = "Anna Smith¹, Bob Jones² and Carol Star³"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def paper(self, slug="one", line=None, prefix="", **zotero):
        base = self.root / slug
        base.mkdir(exist_ok=True)
        text = f"{prefix}\n# {self.title} {slug}\n{line or self.author_line}\nAbstract\nBody."
        digest = hashlib.sha256(text.encode()).hexdigest()
        (base / "text.md").write_bytes(text.encode())
        data = dict(schema="bibliography-sidecar-1", text_md_sha256=digest, authors=self.names,
                    zotero=dict(title=f"{self.title} {slug}", key=slug, **zotero))
        (base / "bibliography.json").write_text(json.dumps(data), encoding="utf-8")
        return dict(slug=slug, title=data["zotero"]["title"], text_md_sha256=digest[:16],
                    zotero_item_key=slug)

    def reconcile(self, paper, **changes):
        authors = [dict(author_order=i, display_name=name, author_id=i + 10)
                   for i, name in enumerate(self.names, 1)]
        raw = dict(authors[-1], author_order=2, source="llm.byline", institution_id=51)
        raw.update(changes)
        findings = []
        _, accepted = byline.reconcile(self.root, "one", self.names, authors, [raw], {}, findings, paper=paper)
        self.assertNotIn("order_evidence", raw)
        self.assertEqual(raw["author_order"], 2)
        return accepted, findings

    def test_proof_preserves_person_deposit_and_original_position(self):
        accepted, findings = self.reconcile(self.paper())
        self.assertFalse(findings)
        self.assertEqual(accepted[0]["author_id"], 13)
        self.assertEqual(accepted[0]["institution_id"], 51)
        proof = accepted[0]["order_evidence"]
        self.assertEqual((proof["source_position"], proof["byline_position"]), (2, 3))
        self.assertEqual(proof["sha256"], hashlib.sha256((self.root / "one/text.md").read_bytes()).hexdigest())

    def test_order_not_inferred_from_skipped_reversed_or_ambiguous_authors(self):
        for line in ("Bob Jones, Anna Smith and Carol Star", "Anna Smith, Bob Jones, Extra Name and Carol Star",
                     "Anna Smith, Bob Jones and C. Star", "Abstract\n" + self.author_line):
            with self.subTest(line=line):
                accepted, findings = self.reconcile(self.paper(line=line))
                self.assertEqual(findings[0]["issue"], "affiliation_order_mismatch")
                self.assertNotIn("order_evidence", accepted[0])
        # Correct names alone do not associate a competing author id to the slot.
        accepted, findings = self.reconcile(self.paper(), author_id=14)
        self.assertFalse(accepted)
        self.assertEqual(findings[0]["issue"], "affiliation_held")

    def test_malformed_sidecar_and_disputed_or_stale_sources_do_not_resolve(self):
        for field, value in (("doi_status", "conflict"), ("text_md_sha256", "0" * 16),
                             ("title", "Different Paper"), ("zotero_item_key", "wrong")):
            with self.subTest(field=field):
                paper = {**self.paper(), field: value}
                self.assertEqual(self.reconcile(paper)[1][0]["issue"], "affiliation_order_mismatch")
        paper = self.paper()
        sidecar = self.root / "one/bibliography.json"
        for data in (b"not-json", b"[]", b'{"schema":"unknown"}'):
            sidecar.write_bytes(data)
            self.assertIsNone(recover_evidence.local_source(self.root, "one", paper))

    def test_changed_text_and_symlinks_are_not_trusted(self):
        paper = self.paper()
        path = self.root / "one/text.md"
        path.write_bytes(path.read_bytes() + b" amended")
        self.assertIsNone(recover_evidence.local_source(self.root, "one", paper))
        paper = self.paper()
        path.rename(self.root / "other.md")
        path.symlink_to(self.root / "other.md")
        self.assertIsNone(recover_evidence.local_source(self.root, "one", paper))
        self.assertIsNone(recover_evidence.local_source(self.root, "../one", paper))

    def relation(self, a, b, *, reverse=False, provenance=None):
        rows = [dict(slug="one", related_slug="two", relation="extension", reason="Evidence", source="llm",
                     evidence=json.dumps(dict(provenance=provenance)))]
        if reverse:
            rows.append(dict(rows[0], slug="two", related_slug="one"))
        papers = {"one": a, "two": b}
        findings, edges = [], {}
        original = json.dumps(papers)
        relations.project(rows, papers, papers, edges, findings, folder=self.root)
        self.assertEqual(json.dumps(papers), original)
        return edges["paper:one", "paper:two", "related_paper", "extension"]

    def test_publication_month_preserves_uncertainty_and_conflicts(self):
        a = dict(self.paper(prefix="Journal April 2012", itemType="journalArticle", date="04/2012"),
                 publication_date="04/2012", document_type="journalArticle")
        b = dict(slug="two", publication_date="2013")
        link = self.relation(a, b)
        self.assertEqual(link["direction_status"], "supported")
        self.assertEqual(link["direction_evidence"]["source"]["date"], "2012-04")
        self.assertEqual(link["direction_evidence"]["target"]["date"], "2013")
        for changed in (dict(b, publication_date="2012-04-30"), dict(b, publication_date="2010"),
                        dict(b, doi_status="conflict")):
            self.assertNotIn("direction_evidence", self.relation(a, changed))
        self.assertEqual(self.relation(a, b, reverse=True)["direction_status"], "conflicting_directions")
        for status in ("conflicting_directions", "chronology_conflict"):
            self.assertNotIn("direction_evidence", self.relation(a, b, provenance=dict(direction_status=status)))

    def test_same_direction_opposite_labels_block_all_directional_claims(self):
        papers = {"one": {"date": "2020"}, "two": {"date": "2022"}}
        for positive in ("extension", "application"):
            rows = [dict(slug="one", related_slug="two", relation=label, reason=label, source="llm")
                    for label in (positive, "foundation", "alternative")]
            for ordered in (rows, rows[::-1]):
                edges, findings = {}, []
                counts = relations.project(ordered, papers, papers, edges, findings)
                self.assertEqual(counts, {"conflicting_directions": 2, "neutral": 1})
                self.assertEqual(len(edges), 3)
                self.assertEqual({f["label"] for f in findings}, {positive, "foundation"})
                for link in edges.values():
                    if link["relation_label"] != "alternative":
                        self.assertEqual(relations.for_answer(link)["reason"], "")
        rows[1]["relation"] = "extension"
        self.assertEqual(relations.project(rows, papers, papers, {}, []), {"supported": 2, "neutral": 1})

    def test_explicit_prior_conflict_survives_apparently_consistent_current_dates(self):
        for status in ("chronology_conflict", "conflicting_directions"):
            link = self.relation({"date": "2020"}, {"date": "2021"},
                                 provenance={"direction_status": status})
            self.assertEqual(link["direction_status"], status)
            self.assertEqual(relations.for_answer(link)["reason"], "")

    def test_mixed_publication_stages_need_two_original_v1_dates(self):
        a = dict(self.paper(prefix="# arXiv:2401.00001v1[cs.LG]1Jan2024"),
                 document_type="preprint", publication_date="2024-01-01", arxiv_id="2401.00001")
        b = dict(self.paper("two", prefix="arXiv:2402.00002v1  [cs.LG]  3 Feb 2024"),
                 document_type="journalArticle", publication_date="2025")
        link = self.relation(a, b)
        self.assertEqual(link["direction_status"], "supported")
        self.assertEqual(link["direction_evidence"]["field"], "preprint_date")
        self.assertEqual(link["direction_evidence"]["target"]["date"], "2024-02-03")
        self.assertNotIn("direction_evidence", self.relation(dict(a, arxiv_id="2305.00001"), b))
        for stamp in ("2402.00002v2 [cs.LG] 3 Feb 2024", "2402.00002v1 [cs.LG] 3 Jan 2024",
                      "2402.00002v1 [cs.LG] 31 Feb 2024", "2312.00002v1 [cs.LG] 1 Dec 2023"):
            b.update(self.paper("two", prefix="arXiv:" + stamp))
            held = self.relation(a, b)
            self.assertEqual(held["direction_status"], "preprint_uncertain")
            self.assertEqual(relations.for_answer(held)["reason"], "")

    def test_arxiv_v1_must_agree_with_each_deposited_arxiv_doi(self):
        stamp = "arXiv:2402.12345v1  [cs.LG]  3 Feb 2024"
        wrong, matching = "https://doi.org/10.48550/arXiv.2402.12344", "10.48550/arxiv.2402.12345"
        for catalog, doi, zotero in ((None, wrong, matching), (None, matching, wrong), (wrong, matching, matching)):
            paper = dict(self.paper(prefix=stamp, DOI=zotero), doi=catalog)
            source = recover_evidence.local_source(self.root, "one", paper)
            self.assertIsNone(recover_evidence.posting(source, dict(doi=doi)))
        paper = self.paper(prefix=stamp, DOI=matching)
        source = recover_evidence.local_source(self.root, "one", paper)
        self.assertEqual(recover_evidence.posting(source, dict(doi=matching))["date"], "2024-02-03")

    def test_disputed_doi_stays_held_even_with_matching_repository_and_header(self):
        catalog, version = "10.5281/zenodo.100", "10.5281/zenodo.101"
        paper = dict(self.paper(prefix=f"DOI: {version}", DOI=version), doi=catalog, doi_status="conflict")
        index = self.root / "index.json"
        index.write_text(json.dumps([paper]))
        graph = dict(metadata={"warnings": []}, edges=[],
                     nodes=[dict(kind="paper", slug="one", doi="", doi_status="conflict")])

        def review():
            result = recover_evidence.triage(graph, [], 0, index=index)
            self.assertFalse(result["confirmed"])
            self.assertEqual(result["summary"]["remaining"], {"doi_conflict": 1})
            self.assertNotIn("zenodo", json.dumps(result["summary"]))
            self.assertFalse(graph["nodes"][0]["doi"])
            return result["pending"][0]

        item = review()
        self.assertEqual(item["action"], "check_repository_version")
        self.assertEqual((item["catalog_doi"], item["sidecar_doi"], item["header_dois"]),
                         (catalog, version, [version]))
        self.assertIsNone(recover_evidence.local_source(self.root, "one", paper))
        sidecar = self.root / "one/bibliography.json"
        raw = json.loads(sidecar.read_bytes())
        raw["zotero"]["DOI"] = catalog
        sidecar.write_text(json.dumps(raw))
        self.assertEqual(review()["action"], "check_multiple_identifiers")
        (self.root / "one/text.md").write_text("stale")
        self.assertEqual(review(), dict(issue="doi_conflict", slug="one", action="recheck_paper_identity"))

    def test_queue_groups_opposite_claims_and_distinguishes_held_from_kept_affiliations(self):
        graph = dict(metadata={"warnings": []}, nodes=[],
                     edges=[dict(source="paper:one", target="author:db:11", relation="authored", author_order=1)])
        findings = [dict(issue="direction_held", slug=a, target=b, reason="conflicting_directions")
                    for a, b in (("one", "two"), ("two", "one"))]
        findings += [dict(issue=issue, slug="one", position=1, author_id=12)
                     for issue in ("affiliation_held", "affiliation_order_mismatch")]
        result = recover_evidence.triage(graph, findings, 0)
        self.assertEqual(result, recover_evidence.triage(graph, findings[::-1], 0))
        self.assertEqual(result["summary"]["review_cases"], 3)
        self.assertEqual(result["summary"]["remaining"]["direction_held"], 2)
        self.assertEqual(sorted(i for case in result["review_queue"] for i in case["pending_indexes"]),
                         list(range(len(findings))))
        items = {entry["issue"]: entry for entry in result["pending"]}
        self.assertEqual(items["affiliation_held"]["author_at_position"], "author:db:11")
        self.assertEqual(items["affiliation_held"]["affiliation_status"], "held")
        self.assertEqual(items["affiliation_order_mismatch"]["affiliation_status"], "kept_by_id")

    def test_triage_report_is_reproducible_private_and_non_destructive(self):
        fixture = fixtures.KnowledgeGraphTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with closing(sqlite3.connect(fixture.db)) as db:
            db.executescript("""
                DELETE FROM papers WHERE paper_id=99;
                INSERT INTO papers VALUES (3,'three'),(4,'four');
                INSERT INTO paper_connections VALUES (1,2,'extension','private explanation','llm');
                ALTER TABLE paper_author_institutions ADD COLUMN author_order INTEGER;
                UPDATE paper_author_institutions SET author_order=3 WHERE paper_id=1;
            """)
        before = {p: p.read_bytes() for p in fixture.root.iterdir()}

        def run(*options):
            with redirect_stdout(io.StringIO()) as output:
                code = recover_evidence.main(["--index", str(fixture.index), "--db", str(fixture.db), *options])
            return code, json.loads(output.getvalue())

        code, summary = run()
        self.assertEqual(code, 0)
        self.assertEqual(before, {p: p.read_bytes() for p in fixture.root.iterdir()})
        self.assertEqual(summary["actions"], {"check_original_byline": 2, "verify_publication_dates": 1})
        self.assertEqual(summary["cases_by_action"], {"check_original_byline": 1, "verify_publication_dates": 1})
        self.assertEqual(run("--strict"), (1, summary))
        self.assertNotIn("one", json.dumps(summary))
        self.assertEqual(summary["integrity_errors"], 0)
        first, second = self.root / "first.json", self.root / "second.json"
        for path in (first, second):
            self.assertEqual(run("--report", str(path)), (0, summary))
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertNotIn("private explanation", path.read_text())
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(run("--report", str(first))[0], 2)
        self.assertEqual(run("--report", str(fixture.index))[0], 2)
        self.assertEqual(before, {p: p.read_bytes() for p in fixture.root.iterdir()})
