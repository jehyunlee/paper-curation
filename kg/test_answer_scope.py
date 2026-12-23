"""Question-specific scope accounting with local synthetic fixtures only."""
import unittest
from unittest.mock import patch

from kg import answer_scope, test_inquiry, test_topic_contrast


def counts(scope):
    return {item["label"]: item["count"] for item in scope["counts"]}


class AnswerScopeTests(unittest.TestCase):
    def test_general_node_hits_and_duplicate_references_are_not_paper_counts(self):
        context = dict(retrieval="whole-kg", paper_count=20, view_paper_count=5, matched_count=324,
                       query="private question", label="현재 토픽", selected_id="hidden")
        citations = [dict(kind="graph"), dict(kind="institution", node_id="lab"),
                     dict(kind="paper", node_id="a", excerpt="private snippet"),
                     dict(kind="paper", node_id="a"), dict(kind="paper", node_id="b")]
        scope = answer_scope.describe(context, citations)
        self.assertEqual(scope["label"], "전체 KG")
        self.assertEqual(counts(scope), {"검색 범위": 20, "근거 논문": 2})
        self.assertNotRegex(str(scope), "private|hidden")

    def test_selection_and_final_citations_are_separate(self):
        context = dict(retrieval="method", paper_count=35, matched_count=14, retrieved_nodes=10,
                       filter_years=["2024", "2025", "2026"], filter_label="#science",
                       screening={"중복 판본": 2, "연도 범위 밖·연도 미상": 19})
        scope = answer_scope.describe(context, [dict(kind="paper", node_id="one")])
        self.assertEqual(scope["label"], "#science · 2024~2026년")
        self.assertEqual(counts(scope), {"기간 적용 전": 35, "고유 후보": 14, "분석 근거로 선별": 10, "근거 논문": 1})
        self.assertIn("중복 판본 2편", scope["exclusions"])

    def test_example_screening_counts_papers_instead_of_sentences(self):
        case = test_inquiry.FocusedInquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        corpus = case.service.corpus
        review = "## Essence\n" + "과학적 가설을 생성하기 위해 지식 그래프를 사용했다. " * 2
        for slug in ("drug", "copy", "cell"):
            (corpus.papers_root / slug / "review.md").write_text(review)
        keys = [key for key, paper in corpus._view({})["nodes"].items()
                if paper.get("slug") in ("drug", "copy", "cell", "weather")]
        with patch("kg.discovery._candidates", return_value=keys):
            result = case.service.plan(dict(question="가설을 생성하는 방법에는 어떤 것들이 있지?", provider="kg"),
                                       inline_graph=True)
        scope = result["context"]["answer_scope"]
        self.assertEqual(counts(scope)["검토 후보"], 4)
        self.assertEqual(counts(scope)["근거 논문"], 1)
        self.assertNotIn("선정", counts(scope))
        self.assertIn("중복 판본 1편", scope["exclusions"])
        self.assertIn("검증 가능한 단서 문장 미확인 1편", scope["exclusions"])
        self.assertEqual(len(scope["exclusions"]), 3)

    def test_topic_comparison_reconciles_all_papers_once_in_either_order(self):
        case = test_topic_contrast.TopicContrastTests()
        self.addCleanup(case.doCleanups)
        case.fixture()
        for reverse in (True, False):
            result = case.direct(test_topic_contrast.QUESTION, reverse=reverse)
            context = result["context"]
            scope = context["answer_scope"]
            self.assertIn("과거 자료는 2024년까지", scope["label"])
            self.assertEqual(counts(scope)["검색 범위"], 14)
            self.assertEqual(counts(scope)["학회 발표"], 2)
            self.assertEqual(counts(scope)["과거 자료"], 2)
            self.assertEqual(counts(scope)["비교 대상"], 4)
            self.assertIn("중복 2편", scope["exclusions"])
            self.assertIn("과거 자료의 연도 미상 1편", scope["exclusions"])
            excluded = sum(n for key, n in context["screening"].items() if key != "candidates")
            self.assertEqual(excluded + context["matched_count"], 14)

    def test_ranking_counts_joint_work_once_and_omits_unconfirmed_affiliations(self):
        case = test_inquiry.InquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        # One paper belongs to both institutions. A fourth has no confirmed affiliation.
        with patch("kg.inquiry._affiliations", return_value=[("Example Lab", {"a", "b", "c"}),
                                                            ("Other Lab", {"c"})]):
            result = case.service.plan(dict(question="단백질 구조 예측 분야에서 가장 활발한 기관은?",
                                            provider="kg"), inline_graph=True)
        scope = result["context"]["answer_scope"]
        self.assertEqual(counts(scope)["주제 일치"], 4)
        self.assertEqual(counts(scope)["순위 집계"], 3)
        self.assertIn("대상 기관 소속 미확인 1편", scope["exclusions"])

    def test_period_and_deduplication_are_independent_of_cited_paper_selection(self):
        case = test_inquiry.FocusedInquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        question = "#science 2024년 신약 개발에서 사용한 기법을 배터리 소재 설계에 적용할 수 있을까?"
        result = case.service.answer(dict(question=question, provider="kg"))
        scope = result["context"]["answer_scope"]
        self.assertEqual(scope["label"], "#science · 2024년")
        self.assertIn("중복 판본 1편", scope["exclusions"])
        self.assertIn("연도 범위 밖·연도 미상 1편", scope["exclusions"])
        self.assertNotIn("비공개", str(scope))

    def test_no_matching_papers_are_not_labeled_as_analyzed(self):
        context = dict(retrieval="paper-comparison", paper_count=20, retrieved_nodes=2,
                       comparison_error="review missing")
        self.assertEqual(counts(answer_scope.describe(context, [])), {"검색 범위": 20})
