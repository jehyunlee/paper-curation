"""Two-paper retrieval and bilateral review evidence. No external calls."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import chat_models, comparison
from kg.build_knowledge_graph import browser_views
from kg.chat import ChatError, ChatService, MAX_SOURCE_CHARS
from kg.test_chat import FakeRuntime, shared_runtime


QUESTION = "Co-Scientist와 ScientistTwo의 관계는?"


def edge(src, dest, kind, via=""):
    return {"source": src, "target": dest, "relation": kind, "provenance": [via] if via else []}


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(chat_models, "GENERATION_ERROR_LOG", root / "generation.jsonl"))
        self.kg, self.papers = root / "kg", root / "papers"
        self.kg.mkdir()

        def paper(key, title, doi=""):
            return dict(kind="paper", id=key, label=title, slug=key, doi=doi, topics=["ai4s"],
                        essence="Generic graph note about ScientistTwo and Co-Scientist")

        self.nodes = [
            paper("first", "Accelerating scientific discovery with Co-Scientist", "10.1/example"),
            paper("second", "ScientistTwo: Autonomous AI"),
            paper("blog", "Towards an AI co-scientist"),
            paper("news", "Why AI Co-Scientists matter"),
            dict(id="topic", kind="topic", topic="ai4s", label="ai4s"),
            dict(id="lab", kind="institution", label="Example Lab"),
            dict(id="noise", kind="institution", label="Novel"),
            dict(id="a", kind="author", label="Alex Kim"),
            dict(id="b", kind="author", label="Alex Kim"),
            dict(id="other", kind="topic", topic="other", label="Other"),
            paper("third", "Delta: Better discovery")]
        self.edges = [edge(k, "topic", "classified_in") for k in ("first", "second")]
        self.edges += [edge(k, "lab", "affiliated_with", "scopus+pdf") for k in ("first", "second")]
        self.edges += [edge(k, "noise", "affiliated_with", "pdf") for k in ("first", "second")]
        self.edges += [edge("first", "a", "authored"), edge("second", "b", "authored"),
                       edge("first", "third", "related_paper"), edge("third", "second", "related_paper")]
        for key in ("first", "second", "third"):
            folder = self.papers / key
            folder.mkdir(parents=True)
            (folder / "review.md").write_text("---\nprivate header\n---\n# Title\n## Essence\n"
                f"Review body {key}.\n## How\n![ignore](figures/x)\n\n- **Method** {key}\n"
                "## Limitation & Further Study\nLimited to one field.\n## Related Papers\nUnverified reference.")
        self.configure()

    def configure(self):
        graph = dict(nodes=self.nodes, edges=self.edges, metadata=dict(schema_version=1, generated_at="test",
                     warnings=[], inputs={"paper_count": sum(n["kind"] == "paper" for n in self.nodes)}))
        catalog, _ = browser_views(graph)
        (self.kg / "catalog.json").write_text(json.dumps(catalog))
        (self.kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = ChatService(self.kg, self.papers, runtime=self.runtime)

    def retrieve(self, question=QUESTION, scope=None):
        return self.service.corpus.retrieve(question, [], scope or {}, allow_embeddings=False)

    def mapping_systems(self):
        self.nodes[0].update(label="Towards a Solar Co-Mapper")
        self.nodes[1].update(label="The Solar Mapper: Mapping roofs")
        self.nodes[2].update(label="Evaluating Solar Mapper: Findings from field trials")
        self.nodes[5].update(label="Orchid", ror_id="012345678", country="Japan")
        self.nodes[6].update(label="Alpine AI", ror_id="022345678", country="Canada")
        self.nodes[10].update(label="The Solar Mapper-v2: Mapping roofs at scale", doi="10.1/version")
        self.edges = [edge("first", "lab", "affiliated_with", "scopus+pdf")]
        self.edges.extend(edge(k, "noise", "affiliated_with", "scopus+pdf") for k in ("second", "third", "blog"))
        self.configure()

    def test_institution_shorthand_identifies_originals_and_their_own_reviews(self):
        self.mapping_systems()
        for q in ("Orchid의 Solar Co-Mapper와 Alpine의 Solar Mapper는 무엇이 다르지?",
                  'Orchid의 "Solar Co-Mapper"와 Alpine AI의 "Solar Mapper"는 뭐가 달라?',
                  "Orchid의 Solar Co Mapper와 Alpine의 Solar Mapper를 비교해줘"):
            with self.subTest(question=q):
                sources, citations, ctx = self.retrieve(q)
                self.assertTrue(ctx["qualified_comparison"])
                self.assertEqual(ctx["retrieval"], "paper-comparison")
                self.assertEqual(ctx["paper_ids"], ["n0", "n1"])
                self.assertEqual([c["id"] for c in citations], ["G1", "G2", "G3"])
                self.assertEqual([c["url"] for c in citations[1:]],
                                 ["/papers/first/index.html", "/papers/second/index.html"])
                self.assertIn("Orchid", sources[0]["text"])
                self.assertIn("Alpine AI", sources[0]["text"])
                self.assertIn("Review body first.", sources[1]["text"])
                self.assertIn("Review body second.", sources[2]["text"])
        _, _, ctx = self.retrieve("Alpine의 Solar Mapper v2와 Orchid의 Solar Co-Mapper의 차이는?")
        self.assertEqual(ctx["paper_ids"], ["n10", "n0"])

    def test_weak_mismatched_and_ambiguous_owners_cannot_be_skipped(self):
        self.mapping_systems()
        self.edges[1] = edge("second", "noise", "affiliated_with", "pdf")
        self.nodes[1]["essence"] = "Alpine AI의 Solar Mapper를 소개했다."
        self.configure()
        for prefix in ("Alpine", "Orchid", "Unknown"):
            with self.subTest(prefix=prefix):
                sources, citations, ctx = self.retrieve(f"Orchid의 Solar Co-Mapper와 {prefix}의 Solar Mapper 비교")
                self.assertTrue(ctx["qualified_comparison"])
                self.assertIn("comparison_error", ctx)
                self.assertFalse(sources or citations)
        self.edges[1] = edge("second", "noise", "affiliated_with", "scopus+pdf")
        self.nodes.append(dict(self.nodes[6], id="other-lab", ror_id="032345678", country="Japan"))
        self.configure()
        q = "Orchid의 Solar Co-Mapper와 Alpine AI의 Solar Mapper 차이는?"
        self.assertIn("comparison_error", self.retrieve(q)[2])
        self.assertEqual(self.retrieve(q.replace("Alpine AI", "Alpine AI (Canada)"))[2]["paper_ids"], ["n0", "n1"])
        self.assertFalse(self.runtime.requests)

    def test_no_substitution_when_only_a_followup_or_critique_is_available(self):
        self.mapping_systems()
        self.nodes[1]["label"] = "A follow-up study on solar power"
        self.configure()
        q = "Orchid의 Solar Co-Mapper와 Alpine의 Solar Mapper는 어떻게 달라?"
        self.assertIn("comparison_error", self.retrieve(q)[2])
        self.assertEqual(self.retrieve(q.replace("Solar Mapper는", "Solar Mapper-v2는"))[2]["paper_ids"], ["n0", "n10"])
        self.nodes[2]["label"] = "The Solar Mapper: An independent evaluation"
        self.configure()
        self.assertIn("comparison_error", self.retrieve(q)[2])

    def test_quoted_titles_with_possessives_keep_their_original_meaning(self):
        self.nodes[0]["label"] = "저층 지붕의 구조"
        self.nodes[1]["label"] = "고층 지붕의 형태"
        self.configure()
        _, _, ctx = self.retrieve('"저층 지붕의 구조"와 "고층 지붕의 형태"는 무엇이 다르지?')
        self.assertEqual(ctx["paper_ids"], ["n0", "n1"])
        self.assertNotIn("qualified_comparison", ctx)

    def test_only_explicit_abbreviations_resolve_and_ambiguous_matches_stop(self):
        self.mapping_systems()
        self.nodes[1]["label"] = "Solar Roof Mapper (SRM): Coverage and depth"
        self.configure()
        q = "Orchid의 Solar Co-Mapper와 Alpine의 SRM을 비교해 줘"
        self.assertEqual(self.retrieve(q)[2]["paper_ids"], ["n0", "n1"])
        self.nodes[1]["label"] = "Solar Roof Mapper: Coverage and depth"
        self.configure()
        self.assertIn("comparison_error", self.retrieve(q)[2])
        self.nodes[1]["label"] = "SRM: Coverage and depth"
        self.nodes[10]["label"] = "SRM: A different approach"
        self.configure()
        self.assertIn("여러 편", self.retrieve(q)[2]["comparison_error"])

    def test_incidental_title_terms_and_date_filters_stay_out_of_the_paper_pair_route(self):
        self.mapping_systems()
        self.nodes[2]["label"] = "Rainfall observations in spring"
        self.nodes[3]["label"] = "Snowfall measurements"
        self.configure()
        for q in ("Rainfall과 Snowfall의 비교", "Solar Co-Mapper와 Solar Mapper의 2024년 차이",
                  "Solar Co-Mapper와 Solar Mapper는 최근 2년간 어떻게 달라졌지?"):
            with self.subTest(question=q):
                self.assertIsNone(comparison.retrieve(self.service.corpus, self.service.corpus._view({}),
                                                     q, None, {}, MAX_SOURCE_CHARS))

    def test_graph_intersection_uses_ids_both_edge_directions_and_all_views(self):
        sources, cites, ctx = self.retrieve(scope={"mode": "topic", "topic": "other", "selected_id": "n9"})
        self.assertEqual(ctx["retrieval"], "paper-comparison")
        self.assertEqual(ctx["paper_ids"], ["n0", "n1"])
        self.assertEqual(ctx["direct_edges"], [])
        self.assertEqual(ctx["raw_shared_count"], 4)
        self.assertEqual(ctx["shared_count"], 3)
        self.assertEqual({r["node_id"] for r in ctx["shared_nodes"]}, {"n4", "n5", "n10"})
        self.assertEqual(ctx["unconfirmed_institutions"], ["Novel"])
        self.assertNotIn("Alex Kim", sources[0]["text"])
        self.assertTrue(all(not c["in_scope"] for c in cites[1:]))
        self.assertEqual(cites[1]["url"], "/papers/first/index.html")
        self.assertIn("Review body first.", sources[1]["text"])
        self.assertIn("- **Method** second", sources[2]["text"])
        for noise in ("private header", "Generic graph note", "Unverified reference", "figures/x"):
            self.assertNotIn(noise, str(sources))
        self.assertLessEqual(sum(len(s["title"]) + len(s["text"]) + 20 for s in sources), MAX_SOURCE_CHARS)

    def test_other_names_and_no_common_nodes_still_compare(self):
        self.edges = [dict(edge("second", "third", "related_paper"), relation_label="유사 연구")]
        self.configure()
        sources, _, ctx = self.retrieve("Delta vs. ScientistTwo")
        self.assertEqual(ctx["paper_ids"], ["n10", "n1"])
        self.assertEqual(ctx["shared_count"], 0)
        self.assertIn("둘째 → 첫째", sources[0]["text"])
        self.assertIn("유사 연구", sources[0]["text"])
        self.assertIn("인용 정보가 없어", sources[0]["text"])
        self.assertEqual(len(sources), 3)

    def test_unicode_and_reversed_title_and_selection(self):
        for question in ("Scientist Two와 Co‑Scientist의 차이점은?", "Compare ScientistTwo and Co-Scientist",
                         "ScientistTwo 논문과 Co-Scientist 논문을 비교해 줘"):
            with self.subTest(question=question):
                self.assertEqual(self.retrieve(question)[2]["paper_ids"], ["n1", "n0"])
        self.assertEqual(self.retrieve("이 논문과 ScientistTwo의 관계는?", {"selected_id": "n0"})[2]["paper_ids"], ["n0", "n1"])
        self.assertEqual(self.retrieve("Google의 AI Scientist 연구 현황은?")[2]["retrieval"], "whole-kg-keyword-and-neighbours")
        self.assertEqual(self.retrieve("선택한 논문과 연결된 연구들의 공통점은 무엇인가요?")[2]["retrieval"], "whole-kg-keyword-and-neighbours")

    def test_missing_ambiguous_and_same_paper_stop_before_generation(self):
        self.nodes.append(dict(self.nodes[10], id="delta-2", slug="delta-2", label="Delta: An alternative"))
        self.configure()
        for q in ("Co-Scientist와 Absent의 관계는?", "Delta와 ScientistTwo의 관계는?", "ScientistTwo vs Scientist Two"):
            with self.subTest(q=q):
                data = self.service.answer({"question": q})
                self.assertEqual(data["status"], "insufficient-data")
                self.assertIn("comparison_error", data["context"])
        self.assertFalse(self.runtime.requests)

    def test_missing_or_unsafe_review_never_uses_graph_essence_instead(self):
        path = self.papers / "second" / "review.md"
        path.unlink()
        path.symlink_to(self.kg / "catalog.json")
        data = self.service.answer({"question": QUESTION})
        self.assertEqual(data["status"], "insufficient-data")
        self.assertIn("ScientistTwo", data["answer"])
        self.assertFalse(self.runtime.requests)

    def test_both_review_ids_required_and_resolved_to_original_passages(self):
        runtime = shared_runtime()
        service = ChatService(self.kg, self.papers, runtime=runtime)
        row = dict(left="G2.1", right="G3.2", heading="검증 방법", first="첫 결과.", second="둘째 결과.", synthesis="비교.")
        with patch.object(runtime, "generate", side_effect=chat_models.execute), \
                patch.object(chat_models, "_local", return_value={"status": "completed", "claims": [row]}):
            data = service.answer({"question": QUESTION})
            self.assertIn("첫 결과. 둘째 결과. 비교. [G2] [G3]", data["answer"])
            self.assertIn("[G1]", data["answer"])
            self.assertEqual(data["citations"][1]["excerpt"], "Review body first.")
            self.assertEqual(data["citations"][2]["excerpt"], "- **Method** second")
            row["right"] = "G2.2"
            with self.assertRaises(chat_models.ModelError):
                service.answer({"question": QUESTION})

    def test_codex_split_checks_each_half_against_both_reviews(self):
        sources, _, _ = self.retrieve()
        request = dict(provider="codex", model="test", paper_comparison=True, output_target=16384,
                       settings=dict(effort="high", max_output_tokens=None),
                       params=dict(sources=sources, question=QUESTION))
        def section(label, right="G3.2"):
            row = dict(left="G2.1", right=right, heading=label, first="첫 결과.", second="둘째 결과.", synthesis="비교.")
            return dict(status="completed",claims=[row])
        with patch.object(chat_models, "_codex", side_effect=[section("방법"),section("한계")]) as cli:
            result = chat_models.execute(request)
        self.assertEqual(cli.call_count, 2)
        self.assertEqual([c["columns"][0] for c in result["data"]["claims"]], ["방법", "한계"])
        for call in cli.call_args_list:
            self.assertIn("Review body first.",call.args[2])
            self.assertIn("Review body second.",call.args[2])
            self.assertIsNone(call.args[0]["settings"]["max_output_tokens"])
        with patch.object(chat_models, "_codex", side_effect=[section("방법"),section("한계","G2.2")]):
            with self.assertRaises(chat_models.ModelError):
                chat_models.execute(request)

    def test_parent_rejects_one_sided_evidence(self):
        row = {"source_id": "G2", "text": "결과", "quote": "Review body first."}
        self.runtime.response = {"status": "completed", "data": {"claims": [row]}}
        for bad in (None, "", "Review body first.", "invented"):
            row["other_quote"] = bad
            with self.assertRaises(ChatError):
                self.service.answer({"question": QUESTION})
        self.assertTrue(self.runtime.requests[0]["paper_comparison"])
