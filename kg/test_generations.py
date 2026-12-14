"""Read-only proof checks, short-ID stability and safe publication regression."""
import json
import sqlite3
import unittest
from pathlib import Path

from kg import build_knowledge_graph as b, snapshots, relations, test_build_knowledge_graph


class GenerationTests(unittest.TestCase):
    def setUp(self):
        case = test_build_knowledge_graph.KnowledgeGraphTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.db, self.index, self.output = case.db, case.index, case.root.resolve() / "kg"

    def test_parallel_relations_and_held_direction(self):
        with sqlite3.connect(self.db) as db:
            db.execute("ALTER TABLE paper_connections ADD COLUMN model TEXT")
            db.execute("ALTER TABLE paper_connections ADD COLUMN topics TEXT")
            db.executemany("INSERT INTO paper_connections VALUES (?,?,?,?,?,?,?)", [
                (1, 2, "application", "First ground", "llm", "model", "ai4s"),
                (2, 1, "extension", "Second ground", "llm", "model", "scisci")])
        graph = b.build(self.index, self.db)
        links = [e for e in graph["edges"] if e["relation"] == "related_paper"]
        self.assertEqual(len(links), 3)
        self.assertEqual(len({e["reason"] for e in links}), 3)
        for link in links:
            if link["relation_label"] != "alternative":
                self.assertEqual(link["direction_status"], "conflicting_directions")
                self.assertEqual(link["model"], "model")
                self.assertNotIn("ground", str(relations.for_answer(link)))
        catalog, views = b.browser_views(graph)
        science = next(t for t in catalog["topics"] if t["id"] == "scisci")
        self.assertEqual(sum(e["relation"] == "related_paper" for e in views[science["file"]]["edges"]), 2)

    def test_switch_only_after_complete_build_and_stable_identity(self):
        def publish(writer=b.write_snapshot):
            return snapshots.publish(self.output, self.index, self.db, b.build, writer)
        first = publish()
        self.assertEqual(snapshots.resolve(self.output), first)
        self.assertEqual(publish(), first)
        def read(path):
            return json.loads(path.read_bytes())
        before = read(first / "graph.json")
        for filename in ("metadata.json", "catalog.json", "graph.json", "views/overview.json"):
            data = read(first / filename)
            self.assertEqual(data.get("metadata", data)["snapshot_id"], first.name)
        self.index.write_text(json.dumps(read(self.index)[::-1]))
        self.assertEqual(snapshots.freshness(self.output, self.index, self.db), "stale")
        def fail(folder, graph):
            raise OSError("simulated interruption")
        with self.assertRaises(OSError):
            publish(fail)
        self.assertEqual(snapshots.resolve(self.output), first)
        second = publish()
        self.assertNotEqual(first, second)
        self.assertEqual(snapshots.node_ids(before), snapshots.node_ids(read(second / "graph.json")))
        self.assertEqual(snapshots.freshness(self.output, self.index, self.db), "fresh")

    def test_invalid_pointer_rejected(self):
        self.output.mkdir()
        (self.output / "current.json").write_text('{"snapshot_id": "../escape"}')
        with self.assertRaises(ValueError):
            snapshots.resolve(self.output)

    def test_secondary_relation_never_inherits_another_claim(self):
        item = dict(relation="alternative", reason="A different claim", model="test",
                    evidence=dict(quote="alternative only", generated_at="2001"))
        row = dict(slug="one", related_slug="two", relation="application", model="test",
                   reason="second assertion", source="llm", evidence=json.dumps({"item": item}))
        for matches in (False, True):
            if matches:
                row.update(relation=item["relation"], reason=item["reason"])
            edges = {}
            relations.project([row], {"one", "two"}, {"one": {}, "two": {}}, edges, [])
            link, = edges.values()
            self.assertEqual(link["evidence"], item["evidence"] if matches else {})
            self.assertEqual(link["generated_at"], "2001" if matches else None)
