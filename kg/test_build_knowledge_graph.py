"""Scope, identity and evidence regression tests for the standalone KG builder."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from kg.build_knowledge_graph import annotate, build, browser_views, edge, safe_topic_filename


class KnowledgeGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.index, self.db = self.root / "index.json", self.root / "bibliography.sqlite3"
        self.index.write_text(json.dumps([
            {"slug": "one", "title": "One", "authors": ["Same Name"], "topics": ["ai4s", "scisci"],
             "classifications": {
                 "ai4s": {"primary_category": "Agents", "all_categories": ["Agents"], "sub_category": "Labs"},
                 "scisci": {"primary_category": "Policy", "all_categories": ["Policy"], "sub_categories": {"Policy": "Teams"}}}},
            {"slug": "two", "title": "Two", "authors": ["Same Name"], "topics": ["scisci"],
             "classifications": {"scisci": {"all_categories": ["Teams"], "sub_categories": {"Teams": "Labs"}},
                                 "obsolete": {"all_categories": ["Do not expose"]}}},
            {"slug": "three", "title": "Three", "authors": ["Same Name"], "topics": ["uncategorized"]},
            {"slug": "four", "title": "Four", "authors": ["Same Name"], "topics": []},
        ]))
        conn = sqlite3.connect(self.db)
        conn.executescript("""
            CREATE TABLE papers (paper_id INTEGER, slug TEXT);
            CREATE TABLE authors (author_id INTEGER, display_name TEXT);
            CREATE TABLE paper_authors (paper_id INTEGER, author_id INTEGER, author_order INTEGER,
                is_first_author INTEGER, is_corresponding_author INTEGER);
            CREATE TABLE institutions (institution_id INTEGER,institution_name TEXT,country_name_en TEXT,
                parent_name TEXT,parent_ror_id TEXT,ror_id TEXT,name_source TEXT,source TEXT);
            CREATE TABLE paper_institutions (paper_id INTEGER,institution_id INTEGER,country_name TEXT,source TEXT);
            CREATE TABLE paper_author_institutions (paper_id INTEGER,author_id INTEGER,institution_id INTEGER,source TEXT);
            CREATE TABLE paper_connections (paper_id INTEGER,related_paper_id INTEGER,relation TEXT,reason TEXT,source TEXT);
            INSERT INTO papers VALUES (1,'one'),(2,'two'),(99,'outside-index');
            INSERT INTO authors VALUES (10,'Same Name'),(11,'Same Name'),(99,'Outside Author');
            INSERT INTO paper_authors VALUES (1,10,1,1,0),(2,11,1,1,0),(99,99,1,1,0);
            INSERT INTO institutions VALUES (20,'Alpha Institute','Korea','Science Group','ror:group','ror:a','ror','pdf'),
                (21,'Beta Institute','France','','','ror:b','ror','pdf'),
                (99,'Outside Institute','Atlantis','','','ror:o','ror','pdf');
            INSERT INTO paper_institutions VALUES (1,20,'Korea','pdf'),(2,21,'France','scopus-unconfirmed'),(99,99,'Atlantis','pdf');
            INSERT INTO paper_author_institutions VALUES (1,10,20,'pdf.byline-marker'),(1,10,20,'openalex'),
                (2,11,21,'pdf.sole-affiliation'),(1,10,21,'pdf.unmarked-multi'),(99,99,99,'pdf.byline-marker');
            INSERT INTO paper_connections VALUES (1,2,'alternative','Grounded comparison','llm'),(1,99,'extension','Outside index','llm');
        """)
        conn.close()

    def test_all_index_papers_and_read_only_inputs(self):
        before = [hashlib.sha256(path.read_bytes()).digest() for path in (self.index, self.db)]
        graph = build(self.index, self.db)
        self.assertEqual({n["slug"] for n in graph["nodes"] if n["kind"] == "paper"}, {"one", "two", "three", "four"})
        self.assertEqual(before, [hashlib.sha256(path.read_bytes()).digest() for path in (self.index, self.db)])
        self.assertTrue(graph["metadata"]["warnings"])
        self.assertFalse(graph["metadata"]["citation_edges"])

    def test_no_dangling_edges_or_outside_index_entities(self):
        graph = build(self.index, self.db)
        ids = {node["id"] for node in graph["nodes"]}
        self.assertNotIn("author:db:99", ids)
        self.assertNotIn("institution:99", ids)
        for link in graph["edges"]:
            self.assertIn(link["source"], ids)
            self.assertIn(link["target"], ids)

    def test_identity_uses_db_ids_and_paper_scoped_fallbacks(self):
        graph = build(self.index, self.db)
        authorship = {(e["source"], e["target"]) for e in graph["edges"] if e["relation"] == "authored"}
        self.assertIn(("paper:one", "author:db:10"), authorship)
        self.assertIn(("paper:two", "author:db:11"), authorship)
        self.assertIn(("paper:three", "author:index:three:1"), authorship)
        self.assertIn(("paper:four", "author:index:four:1"), authorship)
        self.assertEqual(len(authorship), 4)
        affiliations = {(e["source"], e["target"]): e for e in graph["edges"] if e["relation"] == "author_affiliated_with"}
        self.assertEqual(set(affiliations), {("author:db:10", "institution:20"), ("author:db:11", "institution:21")})
        self.assertEqual(affiliations[("author:db:10", "institution:20")]["provenance"], ["pdf.byline-marker", "openalex"])
        self.assertEqual(affiliations[("author:db:10", "institution:20")]["papers"],
                         {"one": {"date": "", "sources": ["pdf.byline-marker", "openalex"]}})

    def test_disagreeing_names_never_create_two_authors_at_one_position(self):
        rows = json.loads(self.index.read_text())
        rows[0]["authors"] = ["Actual Writer", "Second Writer"]
        self.index.write_text(json.dumps(rows))
        for confirmed in (False, True):
            if confirmed:
                (self.root / "one").mkdir()
                (self.root / "one/text.md").write_text("# Title\nActual Writer¹, Second Writer²\nAbstract")
            findings = []
            graph = build(self.index, self.db, findings=findings)
            self.assertEqual(next(f["choice"] for f in findings if f["slug"] == "one"),
                             "index" if confirmed else "conflict")
            links = [e for e in graph["edges"] if e["source"] == "paper:one" and e["relation"] == "authored"]
            self.assertEqual([e["target"] for e in links], ["author:index:one:1", "author:index:one:2"])
            self.assertFalse(any(e["source"] == "author:db:10" for e in graph["edges"]))

    def test_truncated_review_and_initials_keep_db_ids(self):
        rows = json.loads(self.index.read_text())
        rows[0]["authors"] = ["S. Name"]
        self.index.write_text(json.dumps(rows))
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO authors VALUES (12,'Another Writer')")
            db.execute("INSERT INTO paper_authors VALUES (1,12,2,0,0)")
        graph = build(self.index, self.db)
        links = [e for e in graph["edges"] if e["source"] == "paper:one" and e["relation"] == "authored"]
        self.assertEqual([e["target"] for e in links], ["author:db:10", "author:db:12"])

    def test_source_cannot_overwrite_endpoint(self):
        edges = {}
        edge(edges, "paper:one", "institution:20", "affiliated_with", provenance="pdf")
        self.assertEqual(next(iter(edges.values()))["source"], "paper:one")
        with self.assertRaises(ValueError):
            edge(edges, "paper:one", "institution:20", "affiliated_with", source="pdf")

    def test_topic_membership_hierarchy_and_related_edges_are_isolated(self):
        catalog, views = browser_views(build(self.index, self.db))
        self.assertEqual({entry["id"] for entry in catalog["topics"]}, {"ai4s", "scisci", "uncategorized"})
        for entry in catalog["topics"]:
            topic = entry["id"]
            payload = views[entry["file"]]
            nodes = {n["id"]: n for n in payload["nodes"]}
            for node in nodes.values():
                if node["kind"] == "paper":
                    self.assertIn(topic, node["topics"])
                else:
                    self.assertEqual(node["topic"], topic)
            for link in payload["edges"]:
                self.assertIn(link["source"], nodes)
                self.assertIn(link["target"], nodes)
                self.assertNotIn("reason", link)
                if link["relation"] == "related_paper":
                    self.assertEqual(topic, "scisci")
                    self.assertEqual(link["provenance"], ["llm"])
            if topic != "uncategorized":
                self.assertTrue(any(e["relation"] == "has_category" for e in payload["edges"]))
                self.assertTrue(any(e["relation"] == "has_subcategory" for e in payload["edges"]))
        overview_ids = {n["slug"]: n["id"] for n in views["views/overview.json"]["nodes"] if n["kind"] == "paper"}
        geography_ids = {n["slug"]: n["id"] for n in views["views/geography.json"]["nodes"] if n["kind"] == "paper"}
        self.assertEqual(overview_ids, geography_ids)
        self.assertEqual(len(overview_ids), 4)
        self.assertLessEqual({e["relation"] for e in views["views/geography.json"]["edges"]},
                             {"affiliated_with", "located_in", "part_of"})

    def test_hierarchy_paper_counts_do_not_depend_on_order(self):
        nodes = [{"id": "paper:one", "kind": "paper"}, {"id": "i:1", "kind": "institution"},
                 {"id": "i:2", "kind": "institution"}, {"id": "country", "kind": "country"}]
        edges = [{"source": "i:2", "target": "country", "relation": "located_in"},
                 {"source": "i:1", "target": "i:2", "relation": "part_of"},
                 {"source": "paper:one", "target": "i:1", "relation": "affiliated_with", "provenance": ["pdf"]}]
        annotate(nodes, edges)
        self.assertTrue(all(node["paper_count"] == 1 for node in nodes))

    def test_missing_db_keeps_every_paper(self):
        graph = build(self.index, self.root / "missing.sqlite3")
        self.assertEqual(graph["metadata"]["counts"]["nodes_by_kind"]["paper"], 4)
        self.assertTrue(graph["metadata"]["warnings"])

    def test_topic_filenames_never_collide_or_escape(self):
        names = ["ai4s+scisci", "ai4s-scisci", "../other", "과학"]
        paths = [safe_topic_filename(name) for name in names]
        self.assertEqual(len(set(paths)), len(names))
        self.assertTrue(all(Path(path).parent == Path("views") for path in paths))


if __name__ == "__main__":
    unittest.main()
