"""No provider needed to count papers or look up verified bibliography entries."""
import unittest
from unittest.mock import patch
from kg import chat, query_intent, research, test_inquiry


class IntentTests(unittest.TestCase):
    def setUp(self):
        f = test_inquiry.InquiryTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.service = f.service
        self.corpus = f.service.corpus
        self.runtime = f.runtime

    def test_explicit_count_is_cited_even_when_zero(self):
        for q, count in [("2024년 등록 논문 수", 1), ("1999년 논문은 몇 편이야?", 0),
                         ("최근 2년 등록 논문은 총 몇 편?", 4)]:
            req = {"question": q}
            plan = self.service.plan(req)
            answer = self.service.answer(dict(req, plan_id=plan["plan_id"]))
            self.assertEqual(answer["context"]["paper_count"], count)
            self.assertIn(f"{count}편", answer["answer"])
            self.assertEqual(answer["citations"][0]["id"], "G1")
            self.assertIn("집계", answer["citations"][0]["excerpt"])
            self.assertIn("[G1]", answer["answer"])
        self.assertFalse(self.runtime.calls)
        self.assertEqual(research._date("10/2022"), "2022-10")

    def test_no_total_for_a_scoped_or_analytical_request(self):
        for q in ("단백질 논문 수는?", "2024년 MIT 논문은 몇 편?", "논문 수와 발표 기관을 분석해 줘",
                  "2025년 10월 논문 수", "연도별 논문 수", "기관별 논문은 몇 편인가요?"):
            self.assertFalse(query_intent.is_count(q), q)

    def test_union_intersection_and_exclusive(self):
        required = {"science", "lab"}
        for question, mode in [("두 토픽의 공통 논문 수", "intersection"),
                               ("둘 중 하나만 속한 논문 수", "exclusive"),
                               ("두 토픽 중 하나라도 속한 논문 수", "union")]:
            self.assertEqual(query_intent.topic_mode(question, required), mode)
            self.assertEqual(query_intent.matches_topics(["science"], required, mode), mode != "intersection")
            self.assertEqual(query_intent.matches_topics(required, required, mode), mode != "exclusive")
        scope = {"mode": "topic", "topic": "science"}
        view = dict(self.corpus._view({}), **scope)
        with patch.object(self.corpus, "_view", return_value=view):
            self.assertEqual(self.corpus.retrieve("이 토픽의 논문 수", [], scope)[2]["filter_topics"], ["science"])
        with self.assertRaises(chat.ChatError):
            self.corpus.retrieve("이 토픽의 논문 수", [], {})
        for prompt in ("두 토픽의 교집합 논문 수", "둘 중 하나만 속한 논문 수"):
            with self.assertRaises(chat.ChatError):
                self.corpus.retrieve(prompt, [], {})

    def test_graph_only_cannot_fall_back_to_a_model(self):
        with patch.object(self.runtime, "config", side_effect=AssertionError("model access")):
            req = {"question": "2024년 등록 논문 수", "provider": "kg"}
            direct = self.service.plan(req, inline_graph=True)
            self.assertEqual(direct["status"], "completed")
            self.assertNotIn("plan_id", direct)
            self.assertFalse(self.service.plans)
            plan = self.service.plan(req)
            self.assertEqual(self.service.answer(dict(req, plan_id=plan["plan_id"]))["provider"], "kg")
            with self.assertRaises(chat.ChatError):
                self.service.plan(dict(req, question="연구 동향을 분석해줘"))
            with self.assertRaises(chat.ChatError):
                self.service.plan(dict(req, web_search=True))

    def test_quoted_year_and_lookups(self):
        view = self.corpus._view({})
        key = next(k for k,n in view["nodes"].items() if n.get("slug") == "a")
        node = view["nodes"][key]
        title = "A 2018 Dataset of Protein Assemblies"
        with patch.dict(node, label=title, doi="10.1234/abc", doi_status="verified"):
            result = self.service.answer({"question": f"‘{title}’ 논문의 DOI를 알려줘"})
            self.assertNotIn("filter_years", result["context"])
            self.assertIn("https://doi.org/10.1234/abc", result["answer"])
            self.assertIn("text.md", result["citations"][0]["excerpt"])
            self.assertIn(title, self.service.answer({"question": "DOI 10.1234/abc 에 해당하는 논문 제목?"})["answer"])
            for question in (f"‘{title}’의 DOI와 한계는?", "DOI 10.1234/abc 및 DOI 10.1122/other 논문 제목?",
                             f"‘{title}’와 ‘아직 모르는 제목’ DOI?"):
                self.assertIsNone(query_intent.exact_lookup(self.corpus, view, question, [key], {}))
            node["doi"] = "10.1234/2024-010"
            direct = self.service.answer({"question": "DOI 10.1234/2024-010 제목?", "provider": "kg"})
            self.assertIn(title, direct["answer"])
            self.assertNotIn("filter_years", direct["context"])
            node["doi"] = "10.1234/abc"
            node["doi_status"] = "conflict"
            self.assertIsNone(query_intent.exact_lookup(self.corpus, view, "DOI 10.1234/abc 제목?", [], {}))
        self.assertFalse(self.runtime.calls)

    def test_passage_intent_even_when_the_title_mentions_another_section(self):
        for prompt in ["어떤 표본을 썼나?", "측정 절차", "비교 실험 프로토콜"]:
            self.assertEqual(query_intent.section(prompt), "how")
        for prompt in ["적용할 때 유의할 점", "신뢰성을 확인하기 어려운 이유", "추가 검증 과제"]:
            self.assertEqual(query_intent.section(f"‘모델 성능 개선 방법’에서 {prompt}"), "limitation")

    def test_missing_section_never_reads_personal_notes(self):
        node = dict(kind="paper", slug="a")
        path, _ = self.corpus._review_path(node)
        path.write_text("## Personal Notes\nprivate calculations or guesses")
        self.assertEqual(self.corpus._review(node, ["private"], field="how")[0], "")
