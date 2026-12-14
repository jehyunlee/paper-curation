"""Version checks across static views, plan creation, plan recall and answer generation."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import snapshots, test_build_knowledge_graph
from kg.build_knowledge_graph import browser_views, build, write_snapshot
from kg.chat import ChatError, ChatService
from kg.serve import KnowledgeGraphHandler
from kg.test_chat import FakeRuntime


class SnapshotRequests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "kg"
        self.papers = self.root.parent / "papers"
        self.papers.mkdir()
        self.runtime = FakeRuntime()
        self.service = ChatService(self.root, self.papers, runtime=self.runtime)
        self.first = self.write_graph("a" * 32, "Alpha")
        self.second = self.write_graph("b" * 32, "Beta")
        self.activate(self.first)
        self.body = {"question": "sensor", "scope": {"mode": "overview", "snapshot_id": self.first.name}}

    def activate(self, root):
        pointer = self.root / "next.json"
        pointer.write_text(json.dumps({"snapshot_id": root.name}), encoding="utf-8")
        pointer.replace(self.root / "current.json")

    def write_graph(self, version, label):
        root = self.root / "snapshots" / version if version else self.root
        root.mkdir(parents=True, exist_ok=True)
        metadata = {"schema_version": 1, "generated_at": "test", "warnings": [], "inputs": {"paper_count": 1}}
        if version:
            metadata["snapshot_id"] = version
        graph = {"metadata": metadata, "nodes": [
            {"id": "paper:" + label, "kind": "paper", "label": label + " sensor", "slug": label},
        ], "edges": []}
        catalog, views = browser_views(graph)
        for name, payload in {"catalog.json": catalog, "graph.json": graph, "metadata.json": metadata, **views}.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding="utf-8")
        return root

    def assert_stale(self, operation, body):
        with self.assertRaises(ChatError) as caught:
            operation(body)
        self.assertEqual(caught.exception.status, 409)

    def test_current_graph_paths_are_routed_without_redirecting_ui_or_papers(self):
        handler = object.__new__(KnowledgeGraphHandler)
        handler.kg_root, handler.papers_root = self.root, self.papers
        for active in (self.first, self.second):
            self.activate(active)
            for name in ("graph.json", "metadata.json", "catalog.json", "catalog.json.gz", "views/overview.json"):
                handler.path = "/" + name + "?reload=1"
                self.assertEqual(handler._file_path(), active / name)
        for name, path in (("/", self.root / "index.html"), ("/app.js", self.root / "app.js"),
                           ("/papers/a/index.html", self.papers / "a/index.html")):
            handler.path = name
            self.assertEqual(handler._file_path(), path)
        for name in ("/snapshots/" + self.first.name + "/graph.json", "/views/%2e%2e/graph.json"):
            handler.path = name
            with self.assertRaises(ValueError):
                handler._file_path()

    def test_browser_id_and_answer_match_the_same_snapshot(self):
        view = json.loads((self.first / "views/overview.json").read_text())
        selected = view["nodes"][0]["id"]
        self.assertRegex(selected, r"^n[a-f0-9]{20}$")
        self.body["scope"]["selected_id"] = selected
        planned = self.service.plan(self.body)
        result = self.service.answer({**self.body, "plan_id": planned["plan_id"]})
        self.assertEqual(result["context"]["selected_id"], selected)
        for value in planned, result, result["context"], view["metadata"]:
            self.assertEqual(value["snapshot_id"], self.first.name)

    def test_stale_or_missing_request_version_never_calls_a_model(self):
        self.activate(self.second)
        for method in self.service.plan, self.service.answer:
            self.assert_stale(method, self.body)
            self.assert_stale(method, {"question": "sensor"})
        self.assertEqual(self.runtime.calls, [])

    def test_chat_routes_return_conflict_before_provider_access(self):
        handler = object.__new__(KnowledgeGraphHandler)
        handler.chat_service = self.service
        self.activate(self.second)
        for endpoint in ("/api/chat/plan", "/api/chat"):
            result = handler._chat_response("POST", endpoint, json.dumps(self.body).encode())
            self.assertEqual(result.status, 409)
            self.assertIn("새로고침", json.loads(result.body)["error"])
        self.assertEqual(self.runtime.calls, [])

    def test_equal_counts_cannot_hide_wrong_catalog_or_graph(self):
        for filename in ("catalog.json", "graph.json"):
            path = self.first / filename
            original = path.read_bytes()
            path.write_bytes((self.second / filename).read_bytes())
            with self.subTest(filename=filename):
                self.assert_stale(self.service.plan, self.body)
            path.write_bytes(original)
        self.assertEqual(self.runtime.calls, [])

    def test_stale_plan_refused_with_old_or_changed_scope(self):
        planned = self.service.plan(self.body)
        self.activate(self.second)
        body = {**self.body, "plan_id": planned["plan_id"]}
        self.assert_stale(self.service.answer, body)
        self.assert_stale(self.service.answer, {**body, "scope": {"snapshot_id": self.second.name}})
        self.assertEqual(self.runtime.requests, [])

    def test_switch_during_either_model_call_discards_the_output(self):
        generate = self.runtime.generate

        def switch(request):
            result = generate(request)
            self.activate(self.second)
            return result

        with patch.object(self.runtime, "generate", side_effect=switch):
            self.assert_stale(self.service.plan, self.body)
        self.assertFalse(self.service.plans)
        self.activate(self.first)
        planned = self.service.plan(self.body)
        with patch.object(self.runtime, "generate", side_effect=switch):
            self.assert_stale(self.service.answer, {**self.body, "plan_id": planned["plan_id"]})
        self.assertEqual(len(self.runtime.requests), 1)

    def test_legacy_plans_expire_when_the_unversioned_graph_is_replaced(self):
        (self.root / "current.json").unlink()
        self.write_graph(None, "Legacy")
        body = {"question": "sensor"}
        planned = self.service.plan(body)
        self.assertNotIn("snapshot_id", planned)
        self.write_graph(None, "Other")
        self.assert_stale(self.service.answer, {**body, "plan_id": planned["plan_id"]})
        self.assertEqual(self.runtime.requests, [])


class InputFreshnessTests(unittest.TestCase):
    """Publish real immutable snapshots from disposable index, review and DB files."""

    def setUp(self):
        case = test_build_knowledge_graph.KnowledgeGraphTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        root = case.root.resolve()
        self.kg = root / "kg"
        self.papers = root / "docs/papers"
        (self.papers / "one").mkdir(parents=True)
        self.review = self.papers / "one/review.md"
        self.review.write_text("## Motivation\nOptical sensor.")
        self.index = self.papers / "_papers_index.json"
        rows = json.loads(case.index.read_bytes())
        rows[0]["title"], rows[1]["title"] = "Alpha sensor", "Beta sensor"
        self.index.write_text(json.dumps(rows))
        self.db = root / ".cache/bibliography.sqlite3"
        self.db.parent.mkdir()
        case.db.replace(self.db)
        with sqlite3.connect(self.db) as db:
            db.execute("ALTER TABLE paper_connections ADD COLUMN topics TEXT")
            db.execute("UPDATE paper_connections SET topics='scisci'")
            db.execute("INSERT INTO paper_connections VALUES (1,2,'counterpoint','Other topic','llm','ai4s')")
        self.version = snapshots.publish(self.kg, self.index, self.db, build, write_snapshot)
        self.body = {"question": "sensor", "scope": {"snapshot_id": self.version.name}}
        self.runtime = FakeRuntime()
        self.service = ChatService(self.kg, self.papers, runtime=self.runtime)

    def assert_conflict(self, call, body):
        with self.assertRaises(ChatError) as caught:
            call(body)
        self.assertEqual(caught.exception.status, 409)
        self.assertIn("갱신", str(caught.exception))

    def test_changed_review_prevents_provider_and_web_requests_without_a_pointer_change(self):
        self.review.write_text("## Motivation\nA new replacement review.")
        with patch.object(self.runtime, "config") as config, patch("kg.chat.chat_web.search") as search:
            for fn in self.service.plan, self.service.answer:
                self.assert_conflict(fn, {**self.body, "web_search": True})
            config.assert_not_called()
            search.assert_not_called()
        self.assertEqual(self.runtime.calls, [])

    def test_changed_db_rejects_recalled_plan(self):
        card = self.service.plan(self.body)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE papers SET slug='new' WHERE paper_id=1")
        self.assert_conflict(self.service.answer, {**self.body, "plan_id": card["plan_id"]})
        self.assertEqual(self.runtime.requests, [])

    def test_missing_or_changed_index_and_unknown_papers_directory_are_not_fresh(self):
        other = ChatService(self.kg, self.papers.parent / "other", runtime=self.runtime)
        self.assert_conflict(other.plan, self.body)
        self.index.write_text("[]")
        self.assert_conflict(self.service.plan, self.body)
        self.index.unlink()
        self.assert_conflict(self.service.answer, self.body)
        self.assertEqual(self.runtime.calls, [])

    def test_change_during_web_lookup_prevents_the_planning_call(self):
        def lookup(_):
            self.review.write_text("Replaced during web lookup")
            return {"items": []}
        with patch("kg.chat.chat_web.search", side_effect=lookup):
            self.assert_conflict(self.service.plan, {**self.body, "web_search": True})
        self.assertEqual(self.runtime.calls, [])
        self.assertFalse(self.service.plans)

    def test_change_during_answer_discards_the_output(self):
        card = self.service.plan(self.body)
        original = self.runtime.generate
        def generate(request):
            self.review.write_text("Replacement during generation")
            return original(request)
        with patch.object(self.runtime, "generate", side_effect=generate):
            self.assert_conflict(self.service.answer, {**self.body, "plan_id": card["plan_id"]})
        self.assertEqual(len(self.runtime.requests), 1)

    def test_parallel_topic_edges_report_individual_visibility_without_rehashing_internal_views(self):
        scope = dict(self.body["scope"], mode="topic", topic="scisci")
        with patch.object(snapshots, "freshness") as check:
            sources, _, _ = self.service.corpus.retrieve("sensor", [], scope, specialized=False)
            check.assert_not_called()
        text = next(source["text"] for source in sources if "Alpha sensor" in source["title"])
        facts = json.JSONDecoder().raw_decode(text)[0]
        shown = {item["relation_label"]: item["현재 화면 표시 여부"] for item in facts["검색된 노드 간 관계 발췌"]}
        self.assertEqual(shown, {"alternative": True, "counterpoint": False})


if __name__ == "__main__":
    unittest.main()
