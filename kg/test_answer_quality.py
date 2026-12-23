"""Offline tests for final answer guidance with synthetic citations only."""
from copy import deepcopy
import json
import unittest

from kg import answer_quality, claim_evidence


UP = "MNIST에서 BERT 대비 정확도가 5%p 상승했다."
DOWN = "MNIST에서 BERT 대비 accuracy가 3%p 하락했다."


def paper(number, excerpt, node=None):
    return dict(id=f"G{number}", kind="paper", node_id=node or f"private-{number}", excerpt=excerpt)


def pairs(*quotes):
    citations = [paper(i, q) for i, q in enumerate(quotes, 1)]
    return answer_quality.describe(dict(citations=citations))["contrasts"]


class AnswerQualityTests(unittest.TestCase):
    def test_distinct_sources_and_linked_claims_not_retrieved_candidates(self):
        link = claim_evidence.evidence(UP, {"G2": UP})[0]
        result = dict(
            citations=[dict(kind="graph", id="G1", excerpt="민감한 정보"),
                       paper(2, UP), paper(3, UP, node="private-2"), paper(4, "  "),
                       dict(kind="file", id="G5", excerpt=DOWN), dict(kind="institution", id="G6")],
            context=dict(retrieved_nodes=12, method_rows=[dict(effect=DOWN)]),
            presentation=dict(claim_evidence=[
                link, link, dict(link, source_id="G99", sentence_id="G99:S1"),
                dict(link, claim="주장", measurements=[]), dict(link, claim="누락", quote=DOWN),
                dict(link, claim="다른 자료", sentence_id="G3:S1")]),
            settings=dict(unverified_claims=2),
            answer=DOWN,
        )
        original = deepcopy(result)
        quality = answer_quality.describe(result)
        self.assertEqual(result, original)
        self.assertEqual(quality["cited_papers"], 2)
        self.assertEqual(quality["excerpt_papers"], 1)
        self.assertEqual(quality["graph_sources"], 1)
        self.assertEqual(quality["checked_measurements"], 1)
        self.assertEqual(quality["excluded_claims"], 2)
        self.assertEqual(quality["contrasts"], [])
        self.assertNotRegex(json.dumps(quality, ensure_ascii=False), "private|민감|MNIST|%")

    def test_unknown_exclusion_count_is_not_zero(self):
        for count in (None, True, -1, "3"):
            self.assertIsNone(answer_quality.describe(dict(settings=dict(unverified_claims=count)))["excluded_claims"])
        self.assertEqual(answer_quality.describe(dict(settings=dict(unverified_claims=0)))["excluded_claims"], 0)

    def test_graph_only_coverage_and_schema_specific_guidance(self):
        graph = answer_quality.describe(dict(citations=[dict(id="G1", kind="graph", excerpt=UP)]))
        self.assertEqual(graph["cited_papers"], 0)
        self.assertEqual(graph["checked_measurements"], 0)
        self.assertIn("KG", graph["guidance"])
        for view, context, label in (
            (dict(insights=dict(items=[{}])), {}, "시사점"),
            (dict(columns=["분석 기준", "종합 판단"]), {}, "종합 판단"),
            ({}, dict(retrieval="opportunities", opportunity_count=1), "검증할 가설"),
            ({}, dict(retrieval="paper-recall"), "단서"),
        ):
            result = dict(citations=[paper(1, UP)], presentation=view, context=context)
            self.assertIn(label, answer_quality.describe(result)["guidance"])
        self.assertEqual(answer_quality.describe({})["guidance"], "")

    def test_prefer_shared_conditions_and_preserve_source_direction(self):
        first = DOWN.replace("MNIST", "ImageNet")
        pair, = pairs(first, DOWN, UP)
        self.assertEqual((pair["metric"], pair["up"], pair["down"]), ("정확도", "G3", "G2"))
        self.assertIn("세부 실험 조건", pair["caution"])
        self.assertNotRegex(str(pair), "모순|반박|상충")
        different, = pairs(first, UP)
        self.assertIn("조건이 달라", different["caution"])
        missing, = pairs(DOWN, UP.split(" ", 1)[1])
        self.assertIn("명시되지", missing["caution"])

    def test_different_metric_comparator_subject_or_unit_is_not_an_opposing_result(self):
        for field in (DOWN.replace("accuracy", "오류율"), DOWN.replace("BERT", "GPT"),
                      DOWN.replace("%p", "%"), DOWN.replace("BERT 대비 ", ""),
                      DOWN.replace("하락", "상승"), "Y 모델은 " + DOWN):
            with self.subTest(field=field):
                self.assertFalse(pairs(UP, field))
        self.assertFalse(pairs("모델 X는 " + UP, "모델 Y는 " + DOWN))
        self.assertFalse(pairs("X는 " + UP, "Y는 " + DOWN))
        self.assertFalse(pairs(UP.replace("BERT", "기존 방법"), DOWN.replace("BERT", "기존 방법")))

    def test_shared_subject_without_comparator_requires_same_explicit_conditions(self):
        rise = UP.replace("BERT 대비", "모델 X의")
        fall = DOWN.replace("BERT 대비", "모델 X의")
        self.assertEqual(len(pairs(rise, fall)), 1)
        self.assertFalse(pairs(rise, fall.replace("MNIST", "ImageNet")))
        self.assertFalse(pairs(rise.split(" ", 1)[1], fall.split(" ", 1)[1]))

    def test_improvement_does_not_imply_an_increase_in_errors(self):
        self.assertEqual(len(pairs(UP.replace("상승", "향상"), DOWN)), 1)
        self.assertFalse(pairs(UP.replace("정확도", "오류율").replace("상승", "개선"),
                               DOWN.replace("accuracy", "오류율")))

    def test_reject_negated_speculative_ambiguous_and_unmeasured_results(self):
        for change in ("하락하지 않았다.", "하락할 수 있다.", "하락할 것이다.", "하락하지 않음.",
                       "하락했다가 반대로 상승했다.", "하락했고 오류율이 증가했다.", "하락할 전망이다?",
                       "하락한다고 단정하기 어렵다.", "하락한다는 증거가 부족하다.",
                       "하락할지도 모른다.", "하락한다는 주장은 틀렸다.", "하락, 7%p 상승.", "하락을 목표로 한다."):
            with self.subTest(change=change):
                self.assertFalse(pairs(UP, DOWN.replace("하락했다.", change)))
        self.assertFalse(pairs(UP, DOWN.replace("3%p ", "")))
        self.assertFalse(pairs(UP, DOWN.replace("3%p", "0%p")))

    def test_same_paper_and_both_directions_in_one_paper_are_excluded(self):
        citations = [paper(2, UP), paper(3, DOWN, node="private-2")]
        self.assertFalse(answer_quality.describe(dict(citations=citations))["contrasts"])
        self.assertFalse(pairs(UP + " " + DOWN, DOWN))
