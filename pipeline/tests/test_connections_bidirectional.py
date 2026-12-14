"""Regression tests for the bidirectional consumer connection views."""
from __future__ import annotations

import os
import sys
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PIPELINE not in sys.path:
    sys.path.insert(0, PIPELINE)

import lib.connections as connections  # noqa: E402
from lib.connections import (  # noqa: E402
    filter_for_topic,
    make_bidirectional_deduped,
    merge_to_global,
)
from lib.related import build_connections  # noqa: E402
import build_bibliography_db as bib  # noqa: E402
import rebuild_connections  # noqa: E402
import sync_paper_connections as sync  # noqa: E402

PAPERS = [{"slug": "A"}, {"slug": "B"}, {"slug": "C"}]


def _edge(target, cosine, reason="A는 실험 계획을 고정하며 B는 관측 결과에 따라 계획을 갱신한다.",
          source="A", papers=PAPERS):
    explanation = {
        "relation": "alternative",
        "reason": reason,
        "model": "claude-sonnet-5",
        "evidence": {"source_quote": "A uses fixed experimental plans.",
                     "target_quote": "B updates plans using observations."},
        "reverse": {
            "relation": "alternative",
            "reason": "B의 관측 기반 계획 갱신을 A의 고정 실험 계획과 비교할 수 있다.",
            "evidence": {"source_quote": "B updates plans using observations.",
                         "target_quote": "A uses fixed experimental plans."},
        },
    }
    with patch("lib.related.explain_pair", return_value=explanation):
        return build_connections({source: [(target, cosine)]}, papers)[source][0]


class BidirectionalConnectionTests(unittest.TestCase):
    def test_only_the_matching_primary_reason_can_inherit_header_provenance(self):
        edge = dict(_edge("B", .8), source="original_text", source_topic="primary",
                    generated_at="2026-02-01")
        primary = {"relation": "related", "reason": edge["reason"]}
        for changed in ({"relation": "extension"}, {"reason": "Different explanation"},
                        {"model": "another-model"}, {"evidence": {"source_sha256": "different"}}):
            with self.subTest(changed=changed):
                other = {**primary, **changed}
                first, second = connections._entry_reasons({**edge, "reasons": [primary, other]})
                self.assertEqual(first["relation"], "alternative")
                for key in ("source", "source_topic", "generated_at", "model", "evidence", "reverse"):
                    self.assertEqual(first[key], edge[key])
                    if key not in other:
                        self.assertNotIn(key, second)
                self.assertEqual(second["basis"], "embedding")
                self.assertEqual(second["slug"], "B")

    def test_primary_can_supply_its_own_evidence_and_override_topic_aliases(self):
        edge = _edge("B", .8)
        primary = dict(relation=edge["relation"], reason=edge["reason"],
                       source_topic="actual", evidence=edge.pop("evidence"))
        edge.update(source_topics=["older"], reasons=[primary])
        view = make_bidirectional_deduped({"A": [edge]})
        for slug in ("A", "B"):
            self.assertEqual(view[slug][0]["source_topics"], ["actual"])
            self.assertEqual(view[slug][0]["model"], edge["model"])
        self.assertEqual(view["A"][0]["evidence"], primary["evidence"])

    def test_secondary_reason_uses_its_own_proof_in_both_directions(self):
        edge = dict(_edge("B", .8), source="original_text", source_topics=["first"],
                    generated_at="2026-02-01")
        other = dict(relation="extension", reason="Second comparison", model="another-model",
                     source_topic="second", evidence={"source": "summary"},
                     reverse=dict(relation="foundation", reason="Second reverse", evidence={"source": "summary"}))
        edge["reasons"] = [{"relation": edge["relation"], "reason": edge["reason"]}, other]
        view = make_bidirectional_deduped({"A": [edge]})
        for slug in ("A", "B"):
            item = next(r for r in view[slug][0]["reasons"] if r["model"] == "another-model")
            self.assertEqual(item["source_topics"], ["second"])
            self.assertEqual(item["evidence"], {"source": "summary"})
            self.assertNotIn("generated_at", item)
            self.assertNotIn("source", item)
        del other["reverse"]
        with self.assertRaisesRegex(ValueError, "requires a reverse"):
            make_bidirectional_deduped({"A": [edge]})

    def test_multiple_retrieval_topics_survive_projection_and_partial_refresh(self):
        bucket = []
        connections.merge_topic_hits(bucket, [_edge("B", .8)], "t1")
        connections.merge_topic_hits(bucket, [_edge("B", .7)], "t2")
        self.assertEqual(len(bucket), 1)
        self.assertEqual(bucket[0]["evidence"]["cosine"], .8)
        view = make_bidirectional_deduped({"A": bucket})
        for key in ("A", "B"):
            self.assertEqual(view[key][0]["source_topics"], ["t1", "t2"])
        with patch.object(connections, "load_global_connections", return_value={"A": bucket}), \
                patch.object(connections, "save_global_connections"):
            updated = merge_to_global({"A": []}, source_topic="t1")
        self.assertEqual(updated["A"][0]["source_topic"], "t2")

    def test_reverse_edge_uses_its_own_explanation_and_evidence(self):
        got = make_bidirectional_deduped({"A": [_edge("B", .8)]})
        forward, reverse = got["A"][0], got["B"][0]
        self.assertEqual((forward["slug"], reverse["slug"]), ("B", "A"))
        self.assertEqual(reverse["relation"], "alternative")
        self.assertNotEqual(reverse["reason"], forward["reason"])
        self.assertEqual(reverse["evidence"]["source_quote"],
                         forward["evidence"]["target_quote"])
        self.assertEqual(reverse["basis"], "embedding")

    def test_forward_reason_wins_over_synthesized_reverse(self):
        got = make_bidirectional_deduped({
            "A": [_edge("B", .8)],
            "B": [{**_edge("B", .7), "slug": "A"}],
        })
        self.assertEqual(got["A"][0]["evidence"]["cosine"], .8)
        self.assertEqual(got["B"][0]["evidence"]["cosine"], .7)

    def test_provenance_survives_merge_and_filter(self):
        new = {"A": [_edge("B", .8)]}
        with patch("lib.connections.load_global_connections", return_value={}), \
             patch("lib.connections.save_global_connections"):
            merged = merge_to_global(new, source_topic="demo")
        view = make_bidirectional_deduped(merged)
        item = filter_for_topic(view, ["A"])["A"][0]
        self.assertEqual(item["basis"], "embedding")
        self.assertEqual(item["model"], "claude-sonnet-5")
        self.assertEqual(item["evidence"]["cosine"], .8)
        self.assertEqual(item["evidence"]["source_quote"], "A uses fixed experimental plans.")
        self.assertEqual(item["reasons"][0]["basis"], "embedding")
        self.assertNotIn("source_topic", item)

    def test_related_normalizes_to_alternative(self):
        got = make_bidirectional_deduped({
            "A": [{"slug": "B", "relation": "related", "reason": "x", "basis": "embedding"}]
        })
        self.assertEqual(got["A"][0]["relation"], "alternative")
        self.assertEqual(got["B"][0]["relation"], "alternative")

    def test_db_import_keeps_only_embedding_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "papers").mkdir()
            (root / "papers" / "_papers_index.json").write_text(json.dumps([
                {**paper, "topics": ["demo"]} for paper in PAPERS]), encoding="utf-8")
            topic_path = Path(tmp) / "demo" / "_paper_connections.json"
            topic_path.parent.mkdir()
            topic_path.write_text(json.dumps({
                "A": [
                    _edge("B", .8),
                    {"slug": "C", "relation": "related", "reason": "이전 항목"},
                    {"slug": "C", "relation": "counterpoint", "reason": "판단",
                     "basis": "model", "model": "claude-haiku-4-5"},
                ], "B": [], "C": []
            }, ensure_ascii=False), encoding="utf-8")
            with patch.object(sync, "DOCS", root):
                claims, _ = sync.load_json_connections()
        self.assertEqual(list(claims), [("A", "B", "alternative")])
        self.assertEqual(claims[("A", "B", "alternative")]["model"], "claude-sonnet-5")

    def test_consumer_graph_db_roundtrip_keeps_numeric_forward_and_reverse_evidence(self):
        graph = make_bidirectional_deduped({"A": [_edge("B", .8234)], "C": []})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "docs"
            (root / "papers").mkdir(parents=True)
            (root / "demo").mkdir()
            (root / "papers" / "_papers_index.json").write_text(json.dumps([
                {**paper, "topics": ["demo"]} for paper in PAPERS]), encoding="utf-8")
            topic_path = root / "demo" / sync.CONNECTIONS_NAME
            topic_path.write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
            db = Path(tmp) / "bibliography.sqlite3"
            with sqlite3.connect(db) as conn:
                conn.executescript(bib.SCHEMA)
                for paper in PAPERS:
                    conn.execute("INSERT INTO papers (slug,title,review_dir) VALUES (?,?,?)",
                                 (paper["slug"], paper["slug"], f"docs/papers/{paper['slug']}"))
            with patch.object(sync, "DOCS", root):
                self.assertEqual(sync.import_connections(db)["imported"], 2)
                topic_path.write_text("{}", encoding="utf-8")
                sync.export_connections(db)
            restored = json.loads(topic_path.read_text(encoding="utf-8"))
        self.assertEqual(restored, graph)
        for source in ("A", "B"):
            self.assertEqual(restored[source][0]["evidence"]["cosine"], .8234)
            self.assertEqual(restored[source][0]["reasons"][0]["evidence"]["cosine"], .8234)
            self.assertIn("source_quote", restored[source][0]["evidence"])
            self.assertIn("target_quote", restored[source][0]["evidence"])
            self.assertIsInstance(restored[source][0]["evidence"]["cosine"], float)


class SharedPaperViewTests(unittest.TestCase):
    def test_topic_run_rederives_other_topic_views_of_shared_papers(self):
        # A and B belong to t1 and t2. Re-running t2 re-explains A→B; t1 must not
        # keep the old copy, or the DB import sees two versions of one claim.
        new_reason = "A의 고정 계획과 B의 관측 기반 갱신은 같은 실험 설계 문제를 다르게 푼다."
        a, b, c = "001_A", "002_B", "003_C"
        index = [{"slug": a, "topics": ["t1", "t2"]}, {"slug": b, "topics": ["t1", "t2"]},
                 {"slug": c, "topics": ["t2"]}]

        def edge(**kw):
            return _edge(b, .8, source=a, papers=index, **kw)

        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "docs"
            papers = docs / "papers"
            papers.mkdir(parents=True)
            (papers / "_papers_index.json").write_text(json.dumps(index), encoding="utf-8")
            old_global = {a: [{**edge(), "source_topic": "t1"}]}
            (papers / "_global_connections.json").write_text(
                json.dumps(old_global, ensure_ascii=False), encoding="utf-8")
            old_view = make_bidirectional_deduped(old_global)
            for topic, members in (("t1", {a, b}), ("t2", {a, b, c})):
                (docs / topic).mkdir()
                view = {slug: old_view.get(slug, []) for slug in members}
                (docs / topic / "_paper_connections.json").write_text(
                    json.dumps(filter_for_topic(view, members), ensure_ascii=False), encoding="utf-8")
            with patch.object(connections, "PAPERS_DIR", str(papers)), \
                 patch.object(connections, "GLOBAL_CONN_PATH", str(papers / "_global_connections.json")), \
                 patch.object(rebuild_connections, "DOCS", str(docs)), \
                 patch.object(rebuild_connections, "PAPERS", str(papers)), \
                 patch.object(rebuild_connections, "INDEX", str(papers / "_papers_index.json")), \
                 patch.object(sync, "DOCS", docs), patch("builtins.print"):
                # build_connections returns every processed source, linked or not.
                connections.sync_topic_connections({a: [edge(reason=new_reason)], c: []},
                                                   "t2", [a, b, c], str(docs / "t2"),
                                                   log=lambda *_: None)
                claims, per_topic = sync.load_json_connections()
            t1 = json.loads((docs / "t1" / "_paper_connections.json").read_text(encoding="utf-8"))
        self.assertEqual(t1[a][0]["reason"], new_reason)
        self.assertEqual(claims[(a, b, "alternative")]["topics"], {"t1", "t2"})
        self.assertEqual(per_topic, {"t1": 2, "t2": 2})


class ProcessedEmptyTests(unittest.TestCase):
    def test_source_with_no_related_paper_stays_as_empty_list(self):
        view = make_bidirectional_deduped({"a": [], "b": [
            {"slug": "c", "relation": "alternative", "basis": "embedding", "reason": "B와 C."}]})
        self.assertEqual(view["a"], [])
        self.assertEqual(view["b"][0]["slug"], "c")
        self.assertNotIn("d", view)


if __name__ == "__main__":
    unittest.main(verbosity=2)
