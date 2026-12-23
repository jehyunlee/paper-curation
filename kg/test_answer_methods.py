"""Public evidence, attribution and answer-only enrichment without model calls."""
import unittest

from kg import answer_methods, inquiry, test_comparison, test_inquiry


class AnswerMethodsTests(unittest.TestCase):
    def fixture(self, cls=test_inquiry.FocusedInquiryTests):
        case = cls()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def test_examples_keep_original_method_and_citation_and_exclude_private_notes(self):
        case = self.fixture()
        folder = case.service.corpus.papers_root / "direct"
        line = "과학적 가설을 생성하기 위해 지식 그래프를 사용했다."
        (folder / "review.md").write_text(
            f"## Essence\n{line}\n## How\n추가 평가에 전이학습을 사용했다.\n"
            "## Achievement\n*그래프의 그림 설명*\n1. **평가 결과**: 기준선 대비 오차가 감소하지 않았다. **별도 평가**: 보류했다.\n"
            "## Limitation\n<!-- 내부 검토 -->\n<해당 내용 없음>\n개인 메모\n비공개 항목\n"
        )
        result = case.service.plan(dict(question="가설을 생성하는 방법에는 어떤 것들이 있지?", provider="kg"),
                                   inline_graph=True)
        self.assertFalse(case.runtime.calls)
        self.assertEqual(result["context"]["method_rows"], [
            dict(ref="G1", method="지식 그래프", approach=line, effect="평가 결과: 기준선 대비 오차가 감소하지 않았다.", limit="")])
        self.assertEqual(result["citations"][0]["excerpt"], line)

    def test_generated_method_only_enriches_cited_papers(self):
        case = self.fixture()
        question = "#science 2024년 소량의 실험 자료로 물성을 예측하려면 어떤 방법이 가장 좋을까?"
        sources, _, context = case.search(question)
        request = dict(params=dict(sources=sources),
                       inquiry=dict(kind="method", groups=context["evidence_groups"], select_sentences=True))
        claim = dict(axis="제약", id0="A1", conclusion="별도 검증이 필요하다.")
        case.runtime.response = dict(status="completed", data=inquiry.cited(dict(status="completed", claims=[claim]), request))
        result = case.service.answer(dict(question=question))
        self.assertIn(dict(label="근거 논문", count=1), result["context"]["answer_scope"]["counts"])
        self.assertEqual(result["context"]["method_rows"], [
            dict(ref="G2", method="가우시안 프로세스", approach="소량의 실험 데이터로 가우시안 프로세스를 학습했다.",
                 effect="오차를 줄였다.", limit="외부 검증에 실패함.")])
        self.assertNotIn("method_rows", str(case.runtime.calls))

    def test_transfer_does_not_swap_effects_or_promote_negated_methods(self):
        case = self.fixture()
        question = "#science 2024년 신약 개발에서 사용한 기법을 배터리 소재 개발에 적용할 수 있을까?"
        result = case.service.answer(dict(question=question, provider="kg"))
        by_id = {c["id"]: c for c in result["citations"]}
        rows = result["context"]["method_rows"]
        self.assertEqual([r["effect"] for r in rows[:2]], ["정확도는 80%였다.", "정확도는 90%였다."])
        self.assertEqual([by_id[r["ref"]]["evidence_role"] for r in rows[:2]],
                         ["출발 분야 · 신약 개발", "적용 분야 · 배터리 소재 개발"])
        self.assertTrue(all(r["effect"] in by_id[r["ref"]]["excerpt"] for r in rows))
        self.assertEqual(next(r["method"] for r in rows if "확산 모델" in r["approach"]), "")

    def test_comparison_preserves_names_and_checks_node_against_review_url(self):
        case = self.fixture(test_comparison.ComparisonTests)
        result = case.service.answer(dict(question=test_comparison.QUESTION, provider="kg"))
        rows = result["context"].pop("method_rows")
        self.assertEqual([(r["ref"], r["method"]) for r in rows], [("G2", "Co-Scientist"), ("G3", "ScientistTwo")])
        self.assertTrue(all(r["effect"] == "" and r["limit"] == "Limited to one field." for r in rows))
        result["citations"][1]["url"] = result["citations"][2]["url"]
        result["citations"].append(dict(result["citations"][2], id="G4"))
        answer_methods.attach(case.service.corpus, {}, result)
        self.assertEqual(result["context"]["method_rows"], rows[1:])

    def test_no_unfinished_or_untrusted_passages(self):
        fields = answer_methods._passages(
            "## How\n[자료](https://example.org)\n부분 설명…\n개인 노트\n기록 금지.\n"
            "## Achievement\n검증 [G4] 결과.\n<script>부분 코드</script>\n"
            "## Limitation\n*그림 설명 문구*\n- **향후 연구**:\n"
            "## Related Papers\n대상 외 문구.\n")
        self.assertFalse(any(fields.values()))
