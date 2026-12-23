"""Question-type regressions with synthetic public and private review material."""
import unittest
from unittest.mock import patch

from kg import chat, discovery, landscape, test_inquiry


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        case = test_inquiry.InquiryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.service = case.service
        self.corpus = self.service.corpus
        self.runtime = case.runtime

    def review(self, slug, text):
        (self.corpus.papers_root / slug / "review.md").write_text(text, encoding="utf8")

    def direct(self, question, provider="google"):
        with patch.object(self.runtime, "config", side_effect=AssertionError("unexpected model")):
            result = self.service.plan(dict(question=question, provider=provider), inline_graph=True)
        self.assertEqual(result["provider"], "kg")
        self.assertFalse(self.runtime.calls)
        refs = {c["id"] for c in result["citations"]}
        for row in result.get("presentation", {}).get("rows", ()):
            self.assertTrue(row["refs"] and refs.issuperset(row["refs"]))
        return result

    def test_recall_preserves_time_and_exact_review_text(self):
        line = "여러 언어 모델이 토론을 거쳐 관측 결과를 설명하는 가설을 생성했다."
        for key in ("a", "b"):
            self.review(key, "## Essence\n" + line + "\n개인 메모\n숨겨진 문장")
        result = self.direct("2024년 전에 읽었던 논문인데 LLM이 토론해서 가설을 생성한 논문이 뭐였지?")
        self.assertEqual(result["context"]["retrieval"], "paper-recall")
        self.assertEqual([c["url"] for c in result["citations"]], ["/papers/b/index.html"])
        self.assertEqual(result["citations"][0]["excerpt"], line)
        self.assertNotIn("숨겨진", str(result))

    def test_methods_require_public_positive_support_and_diversity(self):
        lines = ["다중 에이전트가 새로운 가설을 생성하는 방법을 평가했다.",
                 "과거 관측으로부터 가설을 생성하기 위해 지식 그래프를 사용했다.",
                 "가설 생성에는 GNN을 쓰지 않고 Transformer를 사용했다."]
        for key, line in zip("abc", lines):
            self.review(key, "## Essence\n" + line + "\n개인 메모\n강화학습으로 가설을 생성하는 법을 사용했다.")
        result = self.direct("가설을 생성하는 방법에는 어떤 것들이 있지?")
        self.assertEqual(result["context"]["retrieval"], "method-examples")
        self.assertEqual({r["cells"][0] for r in result["presentation"]["rows"]}, {"다중 에이전트","지식 그래프"})
        self.assertNotIn("강화학습", str(result))
        self.assertEqual({c["excerpt"] for c in result["citations"]}, set(lines[:2]))

    def test_private_fragments_and_reference_sections_are_not_methods(self):
        raw = ("## Essence\n앞선 연구는 AI 관련 논문 수와 참고문헌을 집계했다.\n"
               "<!--\n비공개 구절\n-->\n개인 메모: 내부 기밀\n추가 메모\n"
               "## How\n문헌을 연도별로 분류해 비교했다.\n### 관련 논문\n별도 자료")
        public = " ".join(landscape._sections(raw))
        self.assertIn("관련 논문 수", public)
        self.assertIn("연도별", public)
        self.assertNotRegex(public, "기밀|비공개|메모|별도 자료")

    def test_specific_model_and_followup_are_not_generic_lookups(self):
        self.assertFalse(discovery._matches(discovery._clues(["gemini"])[0], "GPT 사용"))
        self.assertFalse(discovery._matches(discovery._clues(["gpt"])[0], "Gemini 사용"))
        for q in ("이 논문에서 사용한 방법은 어떤 게 있어?", "가설 생성 방법에는 어떤 한계가 있나?",
                  "논문 제목이 기억이 안나", "두 연구의 장단점 및 사용한 기법은 어떤 게 있지?"):
            self.assertIsNone(discovery.find(None, None, q, {}, chat._terms))

    def test_year_comparison_scope_and_missing_year(self):
        q = "2023년과 2024년의 AI4S 연구는 어떻게 달라졌지?"
        result = self.direct(q)
        self.assertEqual(result["context"]["retrieval"], "year-contrast")
        self.assertEqual(result["context"]["year_counts"], {"2023": 1, "2024": 1})
        self.assertEqual(result["presentation"]["columns"][1:3], ["2024년", "2023년"])
        empty = self.direct("2010년과 2024년 AI for Science 연구의 차이점은?")
        self.assertIn("비교할 수 없", empty["answer"])
        self.assertNotIn("presentation", empty)
        for other in (q.replace("AI4S", "AI4S 단백질"), q.replace("AI4S", "Example Lab AI4S"),
                      q.replace("2023년", "2020년부터 2023년"), q.replace("연구", "연구 성능")):
            s, c, ctx = self.corpus.retrieve(other, [], {}, allow_embeddings=False)
            self.assertNotEqual(ctx["retrieval"], "year-contrast")

    def test_ranking_and_graph_only_are_not_model_synthesis(self):
        result = self.direct("2024년 단백질 분야에서 가장 활발한 기관은?")
        self.assertEqual(result["presentation"]["rows"][0]["cells"], ["1", "Example Lab", "1"])
        self.assertIn("소속 확인", result["answer"])
        self.assertNotIn("direct_answer", self.corpus.retrieve("단백질 분야에서 가장 영향력 있는 기관은?", [], {})[2])
        method = self.direct("단백질 구조 예측을 하기 위한 최선의 방법", "kg")
        self.assertTrue(method["context"]["evidence_only"])
        self.assertNotIn("비공개", str(method))
        self.assertIn("단일 순위", method["answer"])
        planned = self.service.plan(dict(question="단백질 구조 예측을 하기 위한 최선의 방법", provider="local"))
        self.assertIn("plan_id", planned)
