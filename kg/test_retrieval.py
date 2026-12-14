"""The search evaluation and local-only fallback never need a live service."""
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from kg import evaluate_search, retrieval, semantic_check


def fixture():
    nodes = {
        "a": dict(kind="paper", label="Protein design", slug="a"),
        "b": dict(kind="paper", label="Protein engineering", slug="b"),
        "c": dict(kind="paper", label="Weather prediction", slug="c"),
        "org": dict(kind="institution", label="Example Lab"),
    }
    adjacent = defaultdict(list)
    for paper, source in (("a", "pdf"), ("b", "pdf"), ("c", "scopus-unconfirmed")):
        edge = dict(source=paper, target="org", relation="affiliated_with", provenance=[source])
        adjacent[paper].append(edge)
        adjacent["org"].append(edge)
    return dict(nodes=nodes, searchable={k: n["label"].lower() for k, n in nodes.items()},
                adjacent=adjacent, view_nodes=set(nodes), metadata={"snapshot_id": "v1"})


class SearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "kg"
        self.view = fixture()
        self.enterContext(patch.dict(os.environ, KG_LOCAL_RERANK="0", KG_LOCAL_EMBED="0"))
        retrieval._rerank_cache.clear()

    def test_two_hops_require_supported_edges_and_target_relevance(self):
        result, paths, diagnostics = retrieval.fuse(
            self.view, "protein", ["protein"], {"a": 1}, root=self.root)
        self.assertEqual(set(result), {"a", "b"})
        self.assertIn("Example Lab", paths["b"])
        self.assertEqual(diagnostics["graph_hits"], 1)
        self.view["adjacent"]["b"][0]["provenance"] = ["scopus-unconfirmed"]
        _, paths, info = retrieval.fuse(self.view, "protein", ["protein"], {"a": 1}, root=self.root)
        self.assertNotIn("Example Lab", paths["b"])
        self.assertEqual(info["graph_hits"], 0)

    def test_bilingual_titles_remain_scoped_and_respect_negation(self):
        scores, paths, info = retrieval.fuse(
            self.view, "단백질 설계를 알려 줘", ["설계"], {}, root=self.root)
        self.assertEqual(set(scores), {"a"})
        self.assertIn("protein design", paths["a"])
        self.assertEqual(info["translated_title_hits"], 1)
        self.assertFalse(retrieval._title_matches(self.view, "단백질 설계 제외"))
        self.assertFalse(retrieval._title_matches(self.view, "without 단백질 설계"))
        self.view["nodes"].pop("a")
        self.assertFalse(retrieval._title_matches(self.view, "단백질설계"))

    def test_korean_quantities_only_boost_the_correct_magnitude(self):
        self.view["adjacent"].clear()
        self.assertEqual(retrieval._quantity_terms("15억 매개변수와 250만 건"), {"1.5b", "2.5m"})
        self.assertEqual(retrieval._quantity_terms("1,200만 개, 2024 조사, 5조합"), {"12m"})
        self.assertEqual(retrieval._tokens("Quantized 1.5B"), ["quantized", "1.5b"])
        self.view["nodes"]["a"]["label"] = "ProteinBERT 1.5B"
        self.view["nodes"]["b"]["label"] = "ProteinBERT 11.5B"
        for key in ("a", "b"):
            self.view["searchable"][key] = self.view["nodes"][key]["label"].lower()
        scores, paths, _ = retrieval.fuse(self.view, "15억 매개변수", ["15억"], {"a": 1, "b": 1}, root=self.root)
        self.assertGreater(scores["a"], scores["b"])
        self.assertIn("환산", paths["a"])
        self.assertNotIn("환산", paths.get("b", ""))

    def test_semantic_rank_uses_corroboration_from_another_section(self):
        def vectors(*args, agreement, evidence, **kwargs):
            evidence.update(a="How", b="Essence")
            agreement.update(a=.52, b=.75)
            return {"a":.77, "b":.76}, "local"
        with patch.dict(os.environ, KG_LOCAL_EMBED="1"), patch.object(retrieval, "inspect_vectors", vectors):
            scores, _, _ = retrieval.fuse(self.view, "natural question", ["question"], {}, root=self.root)
        self.assertGreater(scores["b"], scores["a"])

    def test_named_organization_and_restricted_view(self):
        scores, _, _ = retrieval.fuse(self.view, "Example Lab", ["example", "lab"], {"org": 1},
                                      root=self.root)
        self.assertEqual(set(scores), {"a", "b", "org"})
        self.view["nodes"].pop("b")
        self.view["searchable"] = {k: self.view["searchable"][k] for k in self.view["nodes"]}
        scores, _, _ = retrieval.fuse(self.view, "Example Lab", ["example", "lab"],
                                      {"org": 1, "b": 10}, root=self.root)
        self.assertNotIn("b", scores)
        self.assertNotIn("c", scores)

    def test_citation_keeps_the_real_direction_and_requires_reference_evidence(self):
        self.view["adjacent"].clear()
        for other in ("b", "c"):
            edge = dict(source=other, target="a", relation="cites",
                        provenance=["references.md"], line=12, doi="10.1234/test")
            self.view["adjacent"]["a"].append(edge)
            self.view["adjacent"][other].append(edge)
        def search():
            return retrieval.fuse(self.view, "protein", ["protein"], {"a": 1}, root=self.root)
        scores, paths, _ = search()
        self.assertIn("← 인용함", paths["b"])
        self.assertNotIn("c", scores)
        self.view["adjacent"]["b"][0].pop("doi")
        self.assertEqual(search()[2]["graph_hits"], 0)

    def test_matched_concept_with_quote_and_line_can_recover_a_paper(self):
        self.view["adjacent"].clear()
        self.view["nodes"]["method"] = dict(kind="method", label="Synthetic")
        self.view["searchable"]["method"] = "synthetic"
        for paper in ("a", "b", "c"):
            edge = dict(source=paper, target="method", relation="uses_method", provenance=["review.md"],
                        evidence=dict(quote="Synthetic", line=4) if paper != "c" else {})
            self.view["adjacent"]["method"].append(edge)
            self.view["adjacent"][paper].append(edge)
        scores, paths, _ = retrieval.fuse(self.view, "synthetic", ["synthetic"], {"method": 1}, root=self.root)
        self.assertEqual(set(scores), {"a", "b", "method"})
        self.assertIn("사용 방법", paths["a"])
        _, paths, _ = retrieval.fuse(self.view, "protein", ["protein"], {"a": 1}, root=self.root)
        self.assertIn("Synthetic", paths["b"])
        self.view["adjacent"]["b"][0]["evidence"].pop("line")
        _, paths, _ = retrieval.fuse(self.view, "protein", ["protein"], {"a": 1}, root=self.root)
        self.assertNotIn("Synthetic", paths["b"])

    def test_snapshot_change_invalidates_postings(self):
        self.assertIn("a", retrieval._bm25(self.view, {"protein"}))
        self.view["metadata"]["snapshot_id"] = "v2"
        self.view["searchable"]["a"] = "solar energy"
        self.assertNotIn("a", retrieval._bm25(self.view, {"protein"}))

    def test_korean_particles_and_distinct_conditions_beat_a_repeated_single_word(self):
        self.view["searchable"].update(a="기압을 추정하는 기압 기압 기압 기압 기압",
                                       b="기압과 강수량을 추정한 논문", c="기온을 측정했다")
        scores, paths, _ = retrieval.fuse(self.view, "강수량과 기압을 추정하는 논문을 찾아주세요",
                                          ["강수량", "기압", "추정", "찾아주세요"], {}, root=self.root)
        self.assertEqual(retrieval._rank(scores)[0], "b")
        self.assertIn("강수량", paths["b"])
        self.assertNotIn("c", scores)

    def test_bilingual_method_and_dataset_require_grounded_review_edges(self):
        self.view["adjacent"].clear()
        for kind, name, relation, papers in (("method", "Transformer", "uses_method", "ab"),
                                              ("dataset", "ImageNet", "uses_dataset", "bc")):
            self.view["nodes"][kind] = dict(kind=kind, label=name)
            for paper in papers:
                edge = dict(source=paper, target=kind, relation=relation,
                            provenance=["review.md"], evidence=dict(quote=name, line=7))
                self.view["adjacent"][kind].append(edge)
                self.view["adjacent"][paper].append(edge)
        question = "트랜스포머와 이미지넷을 함께 사용한 논문 찾아주세요"
        terms = ["트랜스포머", "이미지넷", "함께", "사용한", "찾아주세요"]
        scores, paths, info = retrieval.fuse(self.view, question, terms, {}, root=self.root)
        self.assertEqual(set(scores), {"b"})
        self.assertIn("ImageNet", paths["b"])
        self.assertIn("Transformer", paths["b"])
        self.assertEqual(info["all_concepts_hits"], 1)
        self.view["adjacent"]["b"][0]["evidence"].pop("quote")
        scores, _, info = retrieval.fuse(self.view, question, terms, {}, root=self.root)
        self.assertFalse(scores)
        self.assertEqual(info["all_concepts_hits"], 0)

    def offline(self, *, title="Protein engineering", doi="", section="Essence", vector=None):
        folder = self.root.parent / "docs" / "_cross"
        folder.mkdir(parents=True, exist_ok=True)
        model = "qwen3-embedding:4b-q8_0"
        rows = []
        for slug in ["outside", "b"]:
            path = folder.parent / "papers" / slug / "review.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("## Essence\nSynthetic text")
            sha = hashlib.sha256(f"{model}@768\nSynthetic text".encode()).hexdigest()
            rows.append({"slug": slug, "section": section if slug == "b" else "Essence",
                         "text": "Synthetic text", "text_sha": sha})
        source = json.dumps({"chunks": rows}).encode()
        (folder / "_search_index.json").write_bytes(source)
        name = "_search_index_offline_emb.bin"
        (folder / name).write_bytes((vector or b"\x7f" + bytes(767)) * 2)
        (folder / "_search_index.offline.json").write_text(json.dumps(dict(
            model=model, dim=768, count=2, quant="int8-l2norm", emb_file=name, chunks=rows,
            source_index_sha256=hashlib.sha256(source).hexdigest(),
            papers={"outside": {"title": "Outside"}, "b": {"title": title, "doi": doi}})))
        return folder

    def test_local_reranking_requires_provider_and_explicit_opt_in(self):
        def search(semantic=None):
            return retrieval.fuse(self.view, "protein", ["protein"], {"a": 1, "b": .8},
                                  root=self.root, semantic=semantic)
        with patch.object(retrieval, "_ask_omlx", return_value=[2]) as ask:
            self.assertEqual(search(True)[2]["reranker"], "disabled")
            os.environ["KG_LOCAL_RERANK"] = "1"
            self.assertEqual(search()[2]["reranker"], "disabled")
            baseline = search(False)[0]
            ask.assert_not_called()
            scores, paths, info = search(True)
            self.assertEqual(info["reranker"], "omlx")
            self.assertFalse(info["semantic_available"])
            self.assertEqual(set(scores), set(baseline))
            self.assertIn("Qwen", paths[retrieval._rank(baseline)[1]])
            ask.side_effect = TimeoutError()
            self.assertEqual(search(True)[2]["reranker"], "cached")
            ask.assert_called_once()
            self.view["metadata"]["snapshot_id"] = "new"
            fallback, _, info = search(True)
            self.assertEqual(info["reranker"], "timeout")
            self.assertEqual(fallback, baseline)

    def test_rerank_timeout_is_bounded(self):
        for raw, expected in [("0", 1.), ("3.5", 3.5), ("17", 15.), ("nan", 3.), ("bad", 3.)]:
            with patch.dict(os.environ, KG_LOCAL_RERANK_TIMEOUT=raw):
                self.assertEqual(retrieval._deadline_seconds(), expected)

    def test_opt_in_vectors_are_independent_scoped_and_fail_closed(self):
        self.offline()
        def search(semantic=None):
            return retrieval.fuse(self.view, "enzyme", ["enzyme"], {}, root=self.root, semantic=semantic)
        with patch.object(retrieval, "_query_vector", return_value=[1.0] + [0.] * 767) as query:
            self.assertEqual(search()[2]["semantic"], "disabled")
            os.environ["KG_LOCAL_EMBED"] = "1"
            self.assertEqual(search(False)[2]["semantic"], "disabled")
            query.assert_not_called()
            scores, paths, info = search()
            self.assertEqual(info["semantic"], "local")
            self.assertTrue(info["semantic_available"])
            self.assertEqual(info["reranker"], "disabled")
            self.assertEqual(set(scores), {"b"})
            self.assertIn("Essence", paths["b"])
            query.side_effect = TimeoutError()
            self.assertEqual(search()[2]["semantic"], "unavailable")
        os.environ["OLLAMA_URL"] = "https://example.org"
        with patch.object(retrieval, "HTTPConnection") as connection:
            self.assertEqual(search()[2]["semantic"], "unavailable")
            connection.assert_not_called()

    def test_only_one_normalized_loopback_embedding_is_accepted(self):
        self.offline()
        with patch.dict(os.environ, OLLAMA_URL="http://localhost:11434"), patch.object(retrieval, "HTTPConnection") as cls:
            response = cls.return_value.getresponse.return_value
            response.status = 200
            for vectors in ([], [[1]*768]*2, [[0]*768], [[float("nan")]*768], [[1]*40]):
                response.read.return_value = json.dumps({"embeddings": vectors}).encode()
                self.assertEqual(retrieval.inspect_vectors(self.view, self.root, question="question")[1], "unavailable")
            response.read.return_value = json.dumps({"embeddings": [[3, 4]+[0]*766+[400]]}).encode()
            result, state = retrieval.inspect_vectors(self.view, self.root, question="question")
            self.assertEqual(state, "local")
            self.assertAlmostEqual(result["b"], .6)
            self.assertEqual(cls.call_args.args[:2], ("127.0.0.1", 11434))
            self.assertTrue(json.loads(cls.return_value.request.call_args.args[2])["input"][0].endswith("Query: question"))
            response.status = 302
            self.assertEqual(retrieval.inspect_vectors(self.view, self.root, question="question")[1], "unavailable")

    def test_bad_assets_or_no_paper_match_fail_closed_without_inference(self):
        self.view["nodes"]["b"]["doi"] = "10.2345/b"
        def status():
            return retrieval.inspect_vectors(self.view, self.root)[1]
        with patch.object(retrieval, "_ask_omlx") as query:
            self.assertEqual(status(), "missing")
            for kwargs in ({"title": "Reused identifier"}, {"doi": "10.2345/conflict"},
                           {"section": "My Notes"}, {"section": "Personal Note (1)"}, {"section": "Detail (1)"}):
                with self.subTest(kwargs=kwargs):
                    self.offline(**kwargs)
                    self.assertEqual(status(), "no_coverage")
            self.offline(vector=bytes(768))
            self.assertEqual(status(), "incompatible")
            folder = self.offline()
            (folder / "_search_index.json").write_text("replaced")
            self.assertEqual(status(), "stale")
            self.offline()
            review = folder.parent / "papers/b/review.md"
            later = (folder / "_search_index.json").stat().st_mtime_ns + 1_000_000_000
            os.utime(review, ns=(later, later))
            self.assertEqual(status(), "no_coverage")
            query.assert_not_called()

    def test_seed_review_vectors_are_normalized_and_scoped(self):
        self.offline()
        scores, state = retrieval.inspect_vectors(self.view, self.root, seed="b")
        self.assertEqual((scores, state), ({}, "neighbors"))
        self.view["nodes"]["x"] = dict(kind="paper", slug="outside", label="Outside")
        scores, state = retrieval.inspect_vectors(self.view, self.root, seed="b")
        self.assertEqual((scores, state), ({"x": 1.}, "neighbors"))

    def test_omlx_only_accepts_schema_valid_ids_and_sends_bounded_public_fields(self):
        self.view["nodes"]["a"].update(essence="Relevant summary", notes="private notes", authors=["hidden"])
        self.view["digests"] = {"a": "private digest"}
        def run():
            return retrieval.rerank_omlx(self.view, "Question", {"a": 1, "b": .9}, {})
        with patch.object(retrieval, "HTTPConnection") as cls, patch.object(retrieval, "_local_llm") as module:
            llm = module.return_value
            llm.omlx_url.return_value = "http://127.0.0.1:8001"
            res = cls.return_value.getresponse.return_value
            res.status = 200
            for ids in [[1,1], [3], [True], ["2"], "bad", [1.2]]:
                res.read.return_value = json.dumps({"choices": [{"message": {
                    "content": json.dumps({"ids": ids})}}]}).encode()
                self.assertEqual(run(), ("unavailable", []))
            res.read.return_value = json.dumps({"choices": [{"message": {
                "content": json.dumps({"ids": [2,1]})}}]}).encode()
            self.assertEqual(run(), ("omlx", ["b","a"]))
            self.assertEqual(cls.call_args.args[:2], ("127.0.0.1", 8001))
            self.assertEqual(cls.return_value.request.call_args.args[:2], ("POST", "/v1/chat/completions"))
            payload = llm.chat_request.call_args.args[1]
            self.assertEqual(json.loads(payload)["papers"][0], {
                "id": 1, "title": "Protein design", "essence": "Relevant summary"})
            self.assertNotIn("private", payload)
            self.view["nodes"]["a"]["essence"] = "Updated"
            res.status = 302
            self.assertEqual(run(), ("unavailable", []))
            llm.omlx_url.return_value = "https://other.example"
            cls.reset_mock()
            self.assertEqual(run(), ("unavailable", []))
            cls.assert_not_called()

    def test_late_local_call_cannot_mutate_fallback_or_queue_new_requests(self):
        import threading
        unblock, done = threading.Event(), threading.Event()
        scores, paths = {"a": 1, "b": .9}, {}
        def delayed(*args):
            unblock.wait(2)
            done.set()
            return [2]
        with patch.object(retrieval, "_ask_omlx", side_effect=delayed):
            try:
                self.assertEqual(retrieval.rerank_omlx(self.view, "x", scores, paths, timeout=.03), ("timeout", []))
                self.assertEqual(retrieval.rerank_omlx(self.view, "x", scores, paths), ("busy", []))
            finally:
                unblock.set()
                self.assertTrue(done.wait(1))
            self.assertEqual(scores, {"a": 1, "b": .9})
            self.assertFalse(paths)

    def test_static_diagnostic_never_invokes_a_live_model(self):
        folder = self.offline()
        (folder.parent / "papers/_papers_index.json").write_text(
            json.dumps([{"slug": "b", "title": "Protein engineering"}]))
        os.environ["KG_LOCAL_RERANK"] = "1"
        with patch.object(retrieval, "_ask_omlx") as query:
            self.assertEqual(semantic_check.diagnose(self.root)["status"], "ready")
            query.assert_not_called()

    def test_evaluator_uses_snapshot_and_forbids_semantic_calls(self):
        corpus = Mock(root=self.root)
        corpus._view.return_value = self.view
        corpus._scores.return_value = ({"a": 1}, [])
        os.environ["KG_LOCAL_RERANK"] = "1"
        os.environ["KG_LOCAL_EMBED"] = "1"
        with patch.object(retrieval, "_ask_omlx") as semantic, patch.object(retrieval, "_query_vector") as embed:
            report = evaluate_search.evaluate(corpus, [{"question": "protein", "relevant": ["a"]}])
            semantic.assert_not_called()
            embed.assert_not_called()
        self.assertEqual(report["queries"], 1)
        self.assertEqual(report["before"]["mrr@10"], 1)
        self.assertEqual(report["after"]["recall@5"], 1)
