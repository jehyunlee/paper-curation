"""KG audit regressions on the builder's temporary four-paper corpus."""
from contextlib import closing, redirect_stdout
import io
import json
import sqlite3
import unittest
from unittest.mock import patch

from kg import audit, test_build_knowledge_graph as fixtures


class AuditTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.KnowledgeGraphTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root, self.index, self.db = fixture.root, fixture.index, fixture.db
        self.args = ["--index", str(self.index), "--db", str(self.db)]

    def execute(self, *extra):
        with redirect_stdout(io.StringIO()) as out:
            code = audit.main([*self.args, *map(str, extra)])
        return code, json.loads(out.getvalue())

    def sql(self, script):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(script)

    def align(self):
        self.sql("DELETE FROM papers WHERE paper_id=99; INSERT INTO papers VALUES (3,'three'),(4,'four');")

    def test_read_only_aggregates_and_strict_coverage(self):
        graph = self.root / "graph.json"
        graph.write_text("keep")
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        code, summary = self.execute()
        self.assertEqual(code, 0)
        self.assertEqual(summary["input_papers"], summary["output_papers"])
        self.assertEqual(summary["output_papers"], 4)
        self.assertEqual(summary["supported_papers"], 2)
        self.assertEqual(summary["author_affiliations"], 2)
        self.assertEqual(summary["integrity_errors"], 0)
        self.assertEqual(summary["warnings"], 1)
        self.assertEqual(self.execute("--strict")[0], 1)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir()})
        self.align()
        self.assertEqual(self.execute("--strict")[0], 0)

    def test_private_report_and_no_raw_metadata_in_summary(self):
        self.align()
        self.sql("""
            ALTER TABLE papers ADD COLUMN metadata_json TEXT;
            UPDATE papers SET metadata_json='{"byline_source":"conflict","byline_reason":"private text"}'
            WHERE slug='one';
        """)
        report = self.root / ".cache" / "audit.json"
        code, summary = self.execute("--strict", "--report", report)
        self.assertEqual(code, 1)
        self.assertEqual(summary["unresolved"], 1)
        self.assertEqual(summary["issues"], {"byline": 1})
        self.assertNotIn("Same Name", json.dumps(summary))
        self.assertNotIn("private text", json.dumps(summary))
        details = json.loads(report.read_text())
        self.assertEqual(details["summary"], summary)
        self.assertEqual(details["findings"][0]["slug"], "one")
        self.assertEqual(report.stat().st_mode & 0o077, 0)
        before = report.read_bytes()
        with patch.object(audit.json, "dump", side_effect=OSError("private text")):
            self.assertEqual(self.execute("--report", report)[0], 2)
        self.assertEqual(before, report.read_bytes())
        self.assertEqual(list(report.parent.iterdir()), [report])

    def test_lost_parallel_relation_is_an_integrity_failure(self):
        self.align()
        self.sql("INSERT INTO paper_connections VALUES (1,2,'application','second','llm')")
        graph = audit.builder.build(self.index, self.db)
        graph["edges"] = [e for e in graph["edges"] if e.get("relation_label") != "alternative"]
        with patch.object(audit.builder, "build", return_value=graph):
            code, summary = self.execute("--strict")
        self.assertEqual(code, 1)
        self.assertEqual(summary["issues"]["missing_relation"], 1)
        self.assertEqual(summary["integrity_errors"], 1)

    def test_existing_unrelated_files_are_preserved(self):
        dest = self.root / "config.json"
        dest.write_text("{}")
        self.assertEqual(self.execute("--report", dest)[0], 2)
        self.assertEqual(dest.read_text(), "{}")

    def test_forbid_served_paths_input_files_and_symlink_aliases(self):
        with patch.object(audit.builder, "ROOT", self.root):
            for directory in ("kg", "docs", "dist-public"):
                (self.root / directory).mkdir()
                self.assertEqual(self.execute("--report", self.root / directory / "data.json")[0], 2)
            alias = self.root / "alias"
            alias.symlink_to(self.root / "docs", target_is_directory=True)
            for path in (alias / "report.json", self.index, self.db, self.root / "graph.json",
                         self.root / "DOCS" / "report.json"):
                self.assertEqual(self.execute("--report", path)[0], 2)
            self.assertEqual(list(alias.iterdir()), [])

    def test_header_confirmed_byline_is_informational(self):
        self.align()
        graph = audit.builder.build(self.index, self.db)

        def confirmed(index, db, *, findings):
            findings.append({"issue": "byline", "slug": "one", "choice": "db",
                             "reason": "first_author_mismatch_confirmed_by_header"})
            return graph

        with patch.object(audit.builder, "build", side_effect=confirmed):
            code, summary = self.execute("--strict")
        self.assertEqual(code, 0)
        self.assertEqual(summary["unresolved"], 0)
        self.assertEqual(summary["reasons"], {"first_author_mismatch_confirmed_by_header": 1})

    def test_collapsed_index_rows_are_reported(self):
        self.align()
        rows = json.loads(self.index.read_text())
        self.index.write_text(json.dumps(rows + [{"slug": " one "}, {}]))
        code, summary = self.execute("--strict")
        self.assertEqual(code, 1)
        self.assertEqual(summary["input_rows"], 6)
        self.assertEqual(summary["input_papers"], 4)
        self.assertEqual(summary["issues"]["duplicate_index_slug"], 1)
        self.assertEqual(summary["issues"]["missing_index_slug"], 1)

    def test_duplicate_author_order_and_missing_support(self):
        graph = audit.builder.build(self.index, self.db)
        authored = next(e for e in graph["edges"] if e["relation"] == "authored")
        graph["edges"].append({**authored, "target": "author:other"})
        link = next(e for e in graph["edges"] if e["relation"] == "author_affiliated_with")
        del link["papers"]
        with patch.object(audit.builder, "build", return_value=graph):
            summary = self.execute()[1]
        self.assertEqual(summary["issues"]["duplicate_author_order"], 1)
        self.assertEqual(summary["issues"]["missing_affiliation_evidence"], 1)
        self.assertEqual(summary["issues"]["omitted_affiliation_evidence"], 1)

    def test_invalid_paper_level_evidence_and_provenance(self):
        graph = audit.builder.build(self.index, self.db)
        link = next(e for e in graph["edges"] if e["relation"] == "author_affiliated_with"
                    and e["source"] == "author:db:10")
        evidence = link["papers"]["one"]
        for slug, ref, reason in [
            ("outside-index", evidence, "unknown_paper"),
            ("two", evidence, "missing_authorship"),
            ("one", {**evidence, "date": "1900"}, "date_mismatch"),
            ("one", {**evidence, "sources": []}, "source_mismatch"),
            # "pdf" exists for the institution but not this author deposit.
            ("one", {**evidence, "sources": ["pdf"]}, "source_mismatch"),
        ]:
            with self.subTest(reason=reason):
                link["papers"] = {slug: ref}
                findings = []
                audit.check_graph(graph, self.db, findings)
                self.assertIn(reason, [f.get("reason") for f in findings])
        self.assertIn("affiliation_provenance_mismatch", [f["issue"] for f in findings])
        link["papers"] = {"one": evidence}
        graph["edges"] = [e for e in graph["edges"] if e["relation"] != "affiliated_with"]
        findings = []
        audit.check_graph(graph, self.db, findings)
        self.assertIn("missing_paper_institution", [f.get("reason") for f in findings])

    def test_missing_paper_even_when_another_paper_supports_the_same_edge(self):
        self.sql("""
            UPDATE paper_authors SET author_id=10 WHERE paper_id=2;
            UPDATE paper_author_institutions SET author_id=10, institution_id=20 WHERE paper_id=2;
        """)
        graph = audit.builder.build(self.index, self.db)
        link = next(e for e in graph["edges"] if e["relation"] == "author_affiliated_with")
        self.assertEqual(set(link["papers"]), {"one", "two"})
        del link["papers"]["one"]
        findings = []
        audit.check_graph(graph, self.db, findings)
        self.assertIn(("one", "omitted_affiliation_evidence"), [(f["slug"], f["issue"]) for f in findings])

    def test_quarantined_duplicate_slot_is_not_a_dropped_deposit(self):
        self.sql("""
            ALTER TABLE paper_author_institutions ADD COLUMN author_order INTEGER;
            UPDATE paper_author_institutions SET author_order=1;
            INSERT INTO paper_author_institutions VALUES (1,10,21,'llm.byline',9);
        """)
        held = [{"slug": "one", "issue": "ambiguous_affiliation", "author_ids": [10], "position": 9}]
        expected = audit._expected_affiliations(self.db, {("one", "author:db:10")}, held)
        self.assertEqual(dict(expected), {
            ("one", "author:db:10", "institution:20"): {"pdf.byline-marker", "openalex"}})


if __name__ == "__main__":
    unittest.main()
