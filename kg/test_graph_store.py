"""Verify read-only SQLite, local evidence routing and snapshot checks on fixtures."""
from contextlib import closing
import json
import sqlite3
import unittest
from urllib.parse import urlencode

from kg import build_knowledge_graph as builder, chat, graph_store, snapshots, test_build_knowledge_graph
from kg.serve import KnowledgeGraphHandler


class StoreTests(unittest.TestCase):
    def setUp(self):
        case = test_build_knowledge_graph.KnowledgeGraphTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.root = case.root.resolve() / "kg"
        self.index, self.db = case.index, case.db
        path = case.root / "one"
        path.mkdir(exist_ok=True)
        self.review = path / "review.md"
        self.review.write_text("## Essence\nGraph retrieval.\n## Other\nHidden token.\n")
        with closing(sqlite3.connect(case.db)) as conn, conn:
            conn.executemany("INSERT INTO paper_connections VALUES (?,?,?,?,?)", [
                (1, 2, "application", "withhold one", "llm"),
                (2, 1, "extension", "withhold two", "llm")])
        self.folder = snapshots.publish(self.root, case.index, case.db, builder.build, builder.write_snapshot)
        self.graph = json.loads((self.folder / "graph.json").read_bytes())
        self.ids = snapshots.node_ids(self.graph)
        self.handler = object.__new__(KnowledgeGraphHandler)
        self.handler.kg_root, self.handler.papers_root = self.root, case.root.resolve()
        self.params = dict(snapshot_id=self.folder.name, source=self.ids["paper:two"], target=self.ids["paper:one"])

    def test_roundtrip_and_read_only(self):
        data = graph_store.load(self.folder)
        self.assertEqual(data["nodes"], self.graph["nodes"])
        self.assertEqual(list(data["edges"]), self.graph["edges"])
        self.assertEqual(data["digests"][self.ids["paper:one"]], "graph retrieval.")
        with closing(graph_store._open(self.folder)) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM edges")
            with self.assertRaises(ValueError):
                graph_store.metadata(db, "wrong")

    def test_pair_evidence_omits_held_claims(self):
        self.handler.path = "/api/kg/edges?" + urlencode(self.params)
        result = self.handler._edge_response()
        self.assertEqual(result.status, 200)
        payload = json.loads(result.body)
        self.assertEqual(payload["snapshot_id"], self.folder.name)
        self.assertEqual(len(payload["edges"]), 3)
        self.assertIn("Grounded comparison", str(payload))
        self.assertNotIn("withhold", str(payload))
        self.assertNotIn("extension", str(payload))
        self.assertNotIn("application", str(payload))
        self.assertEqual({e["source"] for e in payload["edges"]}, {self.params["source"], self.params["target"]})

    def test_invalid_or_stale_requests(self):
        for query, status in (("", 400), (urlencode(self.params) + "&target=again", 400),
                              (urlencode({**self.params, "target": "../bad"}), 400),
                              (urlencode({**self.params, "snapshot_id": "old"}), 409)):
            self.handler.path = "/api/kg/edges?" + query
            self.assertEqual(self.handler._edge_response().status, status)
        for path in ("/snapshots/" + self.folder.name + "/graph.sqlite3", "/current.json"):
            self.handler.path = path
            with self.assertRaises(ValueError):
                self.handler._file_path()

    def test_view_and_changed_review(self):
        self.review.write_text("## Essence\nChanged paper text\n")
        self.assertEqual(snapshots.freshness(self.root, self.index, self.db), "stale")
        view = chat.GraphCorpus(self.root, self.index.parent)._view({"snapshot_id": self.folder.name})
        self.assertEqual(view["digests"][self.ids["paper:one"]], "graph retrieval.")
        self.assertNotIn("withhold", str(view["edges"]))
        self.assertEqual(json.loads(self.handler._snapshot_response().body)["snapshot_id"], self.folder.name)

    def test_repeat_rankings_do_not_leak_into_filtered_views_or_new_snapshots(self):
        corpus = chat.GraphCorpus(self.root, self.index.parent)
        view = corpus._view({"snapshot_id": self.folder.name})
        scores, _ = corpus._scores(view, ["retrieval"])
        self.assertEqual(set(scores), {self.ids["paper:one"]})
        scores.clear()
        self.assertTrue(corpus._scores(view, ["retrieval"])[0])
        self.assertFalse(corpus._scores({**view, "searchable": {}}, ["retrieval"])[0])
        self.assertTrue(corpus._scores(view, ["retrieval"], ["graph"])[1][0])
        self.review.write_text("## Essence\nDifferent material")
        fresh = snapshots.publish(self.root, self.index, self.db, builder.build, builder.write_snapshot)
        changed = corpus._view({"snapshot_id": fresh.name})
        self.assertFalse(corpus._scores(changed, ["retrieval"])[0])

    def test_refresh_repairs_truncated_store(self):
        (self.folder / graph_store.DATABASE).write_bytes(b"")
        self.assertEqual(snapshots.freshness(self.root, self.index, self.db), "incomplete")
        folder = snapshots.publish(self.root, self.index, self.db, builder.build, builder.write_snapshot)
        self.assertNotEqual(folder, self.folder)
        self.assertEqual(snapshots.freshness(self.root, self.index, self.db), "fresh")

    def test_corrupt_metadata_fails_closed(self):
        self.handler.path = "/api/kg/edges?" + urlencode(self.params)
        for statement in ("UPDATE snapshot SET metadata='[]'", "DELETE FROM snapshot"):
            with closing(sqlite3.connect(self.folder / graph_store.DATABASE)) as db, db:
                db.execute(statement)
            self.assertEqual(self.handler._edge_response().status, 503)
        for filename, raw in (("manifest.json", "null"), ("metadata.json", "[]")):
            (self.folder / filename).write_text(raw)
            self.assertEqual(snapshots.freshness(self.root, self.index, self.db), "incomplete")
