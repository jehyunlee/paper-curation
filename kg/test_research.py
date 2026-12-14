"""Institution-first retrieval and synthesis checks. No network or model needed."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import chat_models, research
from kg.build_knowledge_graph import browser_views
from kg.chat import ChatError, ChatService, MAX_SOURCE_CHARS
from kg.test_chat import FakeRuntime


QUESTION = "Google의 AI Scientist 연구 현황은?"


class ResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(chat_models, "GENERATION_ERROR_LOG", root / "generation.jsonl"))
        self.kg = root / "kg"
        self.kg.mkdir()
        self.papers = root / "docs" / "papers"
        self.papers.mkdir(parents=True)
        (root / ".cache").mkdir()
        self.db = root / ".cache" / "bibliography.sqlite3"
        db = sqlite3.connect(self.db)
        db.execute("CREATE TABLE papers(slug, publication_date, journal_name, document_type)")
        db.executemany("INSERT INTO papers VALUES (?,?,?,?)", [
            ("pre", "02/18/2025", "Lab blog", "blogPost"),
            ("journal", "2026-05-19", "Journal of Tests", "journalArticle"),
            ("extension", "2026.08", "", "preprint")])
        db.commit()
        db.close()

        def paper(slug, title, essence=""):
            return dict(id=slug, kind="paper", slug=slug, label=title, topics=["science"], essence=essence)

        def edge(src, dest, rel="affiliated_with", via="pdf"):
            return dict(source=src, target=dest, relation=rel, provenance=[via])

        self.nodes = [
            dict(id="google", kind="institution", label="Google"),
            dict(id="parent", kind="institution_parent", label="Google (United States)"),
            dict(id="child", kind="institution", label="Google DeepMind"),
            dict(id="lab", kind="institution", label="Example Lab"),
            dict(id="author", kind="author", label="Alex Doe"),
            dict(id="other", kind="topic", topic="other", label="Other topic"),
            paper("news", "Google AI Scientist research overview", "Google Google Google AI Scientist"),
            paper("journal", "Accelerating discovery with Co-Scientist", "Research result"),
            paper("pre", "Towards an AI co-scientist", "Hypotheses"),
            paper("extension", "Beyond discovery", "AI 공동 과학자 시스템의 실행 기반 평가"),
            paper("noise", "A chair designed using AI"),
            paper("weak", "AI Scientist", "Unconfirmed affiliation"),
            paper("other-paper", "Solar energy research", "Photovoltaics"),
            paper("old-job", "The AI Scientist at Another Company")]
        self.edges = [
            edge("journal", "google"), edge("journal", "child"), edge("child", "parent", "part_of"),
            edge("pre", "google"), edge("extension", "child"), edge("noise", "google"),
            edge("weak", "google", via="scopus-unconfirmed"), edge("other-paper", "lab"),
            edge("old-job", "author", "authored"), edge("author", "google", "author_affiliated_with"),
            edge("news", "journal", "related_paper")]
        (self.papers / "journal").mkdir()
        (self.papers / "journal" / "review.md").write_text(
            "---\nprivate header\n---\n## Achievement\nA measured result.\n## Limitation\nSmall sample.\n"
            "## Related Papers\nSpurious mention.")
        graph = {"nodes": self.nodes, "edges": self.edges, "metadata": {"schema_version": 1,
                 "generated_at": "test", "warnings": [], "inputs": {"paper_count": 8}}}
        catalog, _ = browser_views(graph)
        (self.kg / "catalog.json").write_text(json.dumps(catalog))
        (self.kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = ChatService(self.kg, self.papers, runtime=self.runtime)

    def retrieve(self, question=QUESTION, scope=None):
        return self.service.corpus.retrieve(question, [], scope or {})

    def test_uses_scoped_affiliations_across_views_and_rejects_mentions(self):
        before = self.db.read_bytes()
        sources, citations, info = self.retrieve(scope={"mode": "topic", "topic": "other", "selected_id": "n6"})
        self.assertEqual(info["retrieval"], "institution-survey")
        self.assertEqual((info["institution_papers"], info["matched_count"], info["retrieved_nodes"]), (4, 3, 3))
        self.assertEqual([s["title"] for s in sources[1:]], [self.nodes[i]["label"] for i in (8, 7, 9)])
        self.assertTrue(all(not c["in_scope"] for c in citations[1:]))
        self.assertTrue(citations[1]["label"].startswith("2025-02-18"))
        self.assertTrue(citations[2]["label"].startswith("2026-05-19"))
        self.assertTrue(citations[3]["label"].startswith("2026-08"))
        self.assertEqual(citations[2]["url"], "/papers/journal/index.html")
        self.assertIn("A measured result.", sources[2]["text"])
        self.assertIn("Small sample.", sources[2]["text"])
        self.assertNotIn("Spurious mention", sources[2]["text"])
        self.assertNotIn("private header", sources[2]["text"])
        self.assertLessEqual(sum(len(s["text"]) + len(s["title"]) + 20 for s in sources), MAX_SOURCE_CHARS)
        self.assertEqual(self.db.read_bytes(), before)

    def test_alias_child_and_independent_institution(self):
        self.assertEqual(self.retrieve("구글의 AI 과학자 연구 동향을 알려줘")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Google이 출간한 AI Scientist 연구를 시간순으로 정리해줘")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Overview of Google's AI co-scientist research")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Google의 AI Scientist 연구 동향 1,000단어")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Google DeepMind의 AI Scientist 연구 현황")[2]["matched_count"], 2)
        s, _, info = self.retrieve("Example Lab의 solar energy 연구 현황")
        self.assertEqual(info["institution"], "Example Lab")
        self.assertEqual([p["title"] for p in s[1:]], ["Solar energy research"])
        # A request verb is not a subject; it used to filter out every paper of the institution.
        for question in ("Example Lab의 연구 현황을 정리해줘", "Example Lab의 연구 현황을 요약해 주세요",
                         "Example Lab의 solar 연구 동향을 보여줄래"):
            with self.subTest(question=question):
                s, _, info = self.retrieve(question)
                self.assertEqual(info["retrieval"], "institution-survey")
                self.assertEqual([p["title"] for p in s[1:]], ["Solar energy research"])
        self.assertEqual(research._intent(self.service.corpus._view({}), "Example Lab의 단백질 분해 연구 현황을 정리해줘",
                                          None)[2], {"단백질", "분해"})
        self.assertEqual(self.retrieve("Google의 논문은 몇 편인가요?")[2]["retrieval"], "whole-kg-keyword-and-neighbours")

    def test_no_match_does_not_substitute_an_unrelated_article_or_call_model(self):
        result = self.service.answer({"question": "Example Lab의 AI Scientist 연구 현황은?"})
        self.assertEqual(result["status"], "insufficient-data")
        self.assertEqual(self.runtime.requests, [])

    def test_institution_year_uses_bibliography_date_and_excludes_undated_work(self):
        sources, citations, info = self.retrieve("Google의 2026년 연구 성과")
        self.assertEqual(info["retrieval"], "institution-survey")
        self.assertEqual(info["filter_years"], ["2026"])
        self.assertEqual(info["matched_count"], 2)
        self.assertEqual([c["date"] for c in citations[1:]], ["2026-05-19", "2026-08"])
        self.assertEqual([s["title"] for s in sources[1:]], [self.nodes[i]["label"] for i in (7, 9)])
        self.assertFalse(info["additional_papers"])

    def test_remaining_candidates_are_neither_prompt_sources_nor_citations(self):
        corpus = self.service.corpus
        sources, citations, ctx = research.survey(corpus, corpus._view({}), QUESTION, None, {}, 3, MAX_SOURCE_CHARS)
        self.assertEqual(len(sources), 3)
        extra, = ctx["additional_papers"]
        self.assertNotIn(extra["node_id"], [c["node_id"] for c in citations])
        self.assertNotIn(extra["label"], str(sources))
        self.assertTrue(extra["affiliations"])
        self.assertEqual(ctx["matched_count"], 3)

    def test_report_passages_resolve_to_exact_evidence_and_reject_bad_ids(self):
        sources, _, _ = self.retrieve()
        request = {"institution_survey": True, "provider": "local", "model": "test-model",
                   "params": {"sources": sources, "question": QUESTION}}
        _, message, schema = chat_models.prompt_for(request)
        self.assertIn("[G3.2] A measured result.", message)
        self.assertNotIn("G1", schema["properties"]["claims"]["items"]["properties"]["evidence_id"]["enum"])
        row = {"heading": "결과", "text": "질문을 검토했다.", "findings": "측정 결과가 있다.",
               "significance": "표본이 작다.", "evidence_id": "G3.2"}
        with patch.object(chat_models, "_local", return_value={"status": "completed", "claims": [row]}):
            data = chat_models.execute(request)
            claim, = data["data"]["claims"]
            self.assertEqual((claim["source_id"], claim["quote"]), ("G3", "A measured result."))
            self.assertIn("표본이 작다.", claim["text"])
            row["evidence_id"] = "G3.444"
            with self.assertRaises(chat_models.ModelError):
                chat_models.execute(request)

    def test_report_in_chat_includes_dates_links_and_verified_excerpts(self):
        from kg.test_chat import shared_runtime
        runtime = shared_runtime()
        service = ChatService(self.kg, self.papers, runtime=runtime)
        rows = [dict(heading="검증", text="연구 질문", findings="결과", significance="한계",
                     evidence_id=ident) for ident in ("G2.1", "G3.2", "G4.1")]
        with patch.object(runtime, "generate", side_effect=chat_models.execute), \
                patch.object(chat_models, "_local", return_value={"status": "completed", "claims": rows}):
            result = service.answer({"question": QUESTION})
        self.assertIn("2025-02-18 · Lab blog · 소개 글", result["answer"])
        self.assertIn("2026-05-19 · Journal of Tests · 학술지 논문", result["answer"])
        self.assertIn("2026-08 · 프리프린트", result["answer"])
        self.assertEqual(result["citations"][2]["excerpt"], "A measured result.")
        self.assertEqual(result["citations"][2]["affiliations"], ["Google", "Google DeepMind"])
        self.assertEqual(result["citations"][2]["url"], "/papers/journal/index.html")
        self.assertEqual(result["answer"].count("[G1]"), 1)

    def test_partitioned_generation_keeps_local_budget_and_codex_source_boundaries(self):
        sources, _, _ = self.retrieve()
        extra = [dict(s, id=f"G{i}") for i, s in enumerate(sources[1:], 5)]
        request = dict(provider="local", model="test", institution_survey=True,
                       params=dict(sources=sources + extra, question=QUESTION),
                       settings=dict(effort="low", max_output_tokens=4096))
        calls = []

        def generate(part, system, user, schema):
            calls.append(part["settings"]["max_output_tokens"])
            rows = [dict(evidence_id=s["id"] + ".1", heading="근거", text="연구", findings="결과",
                         significance="설명") for s in part["params"]["sources"][1:]]
            return dict(status="completed", claims=rows)

        with patch.object(chat_models, "_local", side_effect=generate):
            result = chat_models.execute(request)
        self.assertEqual(calls, [2048, 2048])
        self.assertEqual([r["source_id"] for r in result["data"]["claims"]], [f"G{i}" for i in range(2, 8)])
        for provider in ("google", "anthropic", "codex"):
            remote = dict(request, provider=provider)
            self.assertEqual(list(research.sections(remote)), [remote])
        calls.clear()
        remote["settings"] = dict(effort="medium", max_output_tokens=None)
        with patch.object(chat_models, "_codex", side_effect=generate) as adapter:
            result = chat_models.execute(remote)
        self.assertEqual(calls, [None, None])
        self.assertEqual(result["generation"]["sections"], 2)
        self.assertEqual([r["source_id"] for r in result["data"]["claims"]], [f"G{i}" for i in range(2, 8)])
        groups = [[s["id"] for s in c.args[0]["params"]["sources"]] for c in adapter.call_args_list]
        self.assertEqual(groups, [["G1","G2","G3","G4"],["G1","G5","G6","G7"]])

    def test_short_request_and_small_output_caps_keep_the_regular_format(self):
        self.assertFalse(research.long_form(QUESTION + " 짧게", 10, 4096))
        self.assertFalse(research.long_form(QUESTION + " 200단어", 10, 4096))
        self.assertTrue(research.long_form(QUESTION + " 1,000단어", 10, 4096))
        self.assertFalse(research.long_form(QUESTION, 10, 1024))
        self.assertTrue(research.long_form(QUESTION, 10, None))
        self.assertFalse(research.long_form(QUESTION, 1, 8192))
        self.runtime.response = {"status": "completed", "data": {"claims": [
            {"text": "요약", "source_id": "G3", "quote": "A measured result."}]}}
        answer = self.service.answer({"question": QUESTION, "max_output_tokens": 1024})
        self.assertNotIn("institution_survey", self.runtime.requests[0])
        self.assertIn("[G3]", answer["answer"])
        self.assertIn("검색 범위", answer["answer"])

    def test_review_paths_remain_confined_and_absent_database_is_ok(self):
        self.db.unlink()
        (self.papers / "pre").symlink_to(self.kg)
        (self.kg / "review.md").write_text("## Achievement\nDo not serve")
        sources, citations, info = self.retrieve()
        self.assertEqual(info["matched_count"], 3)
        self.assertNotIn("Do not serve", str(sources))
        self.assertNotIn("url", next(c for c in citations if c["node_id"] == "n8"))

    def test_refuses_invented_citations(self):
        self.runtime.response = {"status": "completed", "data": {"claims": [
            {"source_id": "G2", "text": "A", "quote": "unsupported"}]}}
        with self.assertRaises(ChatError):
            self.service.answer({"question": QUESTION})
        self.assertIn("1,000", self.runtime.requests[0]["question"])
        self.assertEqual(len(self.runtime.requests), 1)
