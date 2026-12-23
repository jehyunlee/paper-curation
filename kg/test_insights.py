"""Check analysis provenance, fallback and placement without network access."""

import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from kg import answer_export, answer_text, chat_models, insights
from kg.test_answers import example


class InsightTests(unittest.TestCase):
    def setUp(self):
        self.request = dict(
            provider="local",
            model="test",
            settings=dict(max_output_tokens=2048, effort="none"),
            synthesis=dict(question="연구 동향", papers=["G1", "G2"]),
            params=dict(sources=[dict(id="G1", title="연구 A"), dict(id="G2", title="연구 B")]),
        )
        self.claims = [
            dict(source_id="G1", text="외부 검증을 도입함."),
            dict(source_id="G2", text="관측 자료로 검증함."),
        ]
        self.raw = {
            "trend": dict(
                evidence=["E1", "E2"],
                summary="외부 검증의 확대",
                detail="두 연구에서 독립 자료를 활용한 검증을 도입함.",
            ),
            "case": dict(
                evidence=["E2"],
                summary="연구 B의 관측 자료 활용",
                detail="연구 B는 예측을 실제 관측 자료와 비교함.",
            ),
            "implication": dict(
                evidence=["E2"],
                summary="검증 자료의 범위 공개 필요",
                detail="검증 범위와 관측 조건을 제시할 필요가 있음.",
            ),
        }
        *_, self.cards = insights.prompt(self.request, self.claims)

    def test_no_invented_or_single_source_trend(self):
        for change in (
            dict(evidence=["E1"]),
            dict(evidence=["E1", "E9"]),
            dict(detail="E2는 새로운 방법을 도입함."),
            dict(summary="정확도 99% 달성"),
            dict(summary="검증의 유일한 방법"),
            dict(summary="검증 추勢"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                insights.validate({**self.raw, "trend": {**self.raw["trend"], **change}}, self.cards)
        self.assertIsNone(insights.prompt(self.request, self.claims[:1]))

    def test_cross_study_summary_must_keep_metric_and_value_together(self):
        self.cards["E1"]["text"] = "정확도는 83%였다."
        self.cards["E2"]["text"] = "정밀도는 95%였다."
        self.raw["trend"]["detail"] = "정확도는 95%였다."
        with self.assertRaisesRegex(ValueError, "unsupported synthesis"):
            insights.validate(self.raw, self.cards)
        self.raw["trend"]["detail"] = "정확도는 83%였다."
        self.assertTrue(insights.validate(self.raw, self.cards))

    def test_require_cross_field_trend_and_connected_example(self):
        cards = {**self.cards, "E3": dict(self.cards["E2"], refs=["G3"], groups=["물리"])}
        cards["E1"]["groups"] = cards["E2"]["groups"] = ["재료"]
        with self.assertRaisesRegex(ValueError, "single-group"):
            insights.validate(self.raw, cards)
        mixed = {**self.raw, "trend": dict(self.raw["trend"], evidence=["E1", "E3"])}
        with self.assertRaisesRegex(ValueError, "case unrelated"):
            insights.validate(mixed, cards)
        mixed["case"] = dict(self.raw["case"], evidence=["E3"])
        with self.assertRaisesRegex(ValueError, "implication unrelated"):
            insights.validate(mixed, cards)

    def test_survey_case_may_be_outside_the_core_but_must_support_the_implication(self):
        cards = {**self.cards, "E3": dict(self.cards["E2"], refs=["G3"])}
        for card in cards.values():
            card["survey"]=True
        raw = dict(self.raw,case=dict(self.raw["case"],evidence=["E3"]))
        with self.assertRaisesRegex(ValueError, "implication unrelated"):
            insights.validate(raw,cards)
        raw["implication"]=dict(raw["implication"],evidence=["E3"])
        self.assertEqual(insights.validate(raw,cards)[1]["label"],"대조 사례")

    def test_no_generalization_from_one_paper_or_failed_model(self):
        result = example()
        insights.attach(result, {}, [])
        self.assertIn("근거 부족", result["presentation"]["insights"]["items"][0]["summary"])
        result = example()
        result["citations"].pop()
        insights.attach(result, {}, [])
        self.assertNotIn("insights", result["presentation"])
        self.assertTrue(insights.SHORT.search("두 논문을 한 문장으로 비교"))
        self.assertFalse(insights.SHORT.search("소재 분야 연구 흐름을 정리해줘"))

    def test_cloud_synthesis_and_codex_settings(self):
        chat_models._pipeline()
        generate = Mock(return_value=self.raw)
        deadline = time.monotonic() + 90
        req = dict(self.request, provider="google")
        self.assertEqual(chat_models._synthesize(req, self.claims, generate, deadline)[1], 1)
        generate.assert_called_once()
        req = dict(req, provider="codex", settings={"effort": "medium"})
        self.assertEqual(chat_models._synthesize(req, self.claims, generate, deadline)[1], 1)
        self.assertNotIn("max_output_tokens", generate.call_args.args[0]["settings"])

    def test_verified_evidence_only_and_same_refs_at_both_ends(self):
        chat_models._pipeline()
        generate = Mock(return_value=self.raw)
        items, calls = chat_models._synthesize(self.request, self.claims, generate, time.monotonic() + 100)
        self.assertEqual(calls, 1)
        self.assertEqual(items[0]["refs"], ["G1", "G2"])
        result = example()
        insights.attach(result, {}, items)
        self.assertEqual(result["answer"].count("**시사점**"), 1)
        self.assertTrue(result["answer"].endswith("[G2]"))
        with tempfile.TemporaryDirectory() as path:
            answer_export.prepare(Path(path), "연구 동향", result, [])
            draft = json.loads((Path(path) / "draft.json").read_text())
        self.assertEqual([s["text"] for s in draft["summary"]], [item["summary"] for item in items])
        self.assertEqual(draft["sections"][-1]["title"], "시사점")
        self.assertIn("검증을 도입 [S1,S2]", draft["sections"][-1]["blocks"][0]["text"])
        self.assertNotIn("검증을 도입", json.dumps(draft["sections"][:-1], ensure_ascii=False))

    def test_gate_and_failed_synthesis_keep_original_evidence(self):
        chat_models._pipeline()
        generate = Mock(side_effect=ValueError)
        for req, limit in [
            ({**self.request, "synthesis": None}, 100),
            (self.request, 2),
            ({**self.request, "settings": {"max_output_tokens": 512}}, 100),
        ]:
            self.assertEqual(
                chat_models._synthesize(req, self.claims, generate, time.monotonic() + limit)[1], 0
            )
        generate.assert_not_called()
        self.assertEqual(
            chat_models._synthesize(self.request, self.claims, generate, time.monotonic() + 90)[:2], ([], 1)
        )
        self.assertEqual(len(self.claims), 2)

    def test_distribution_uses_corpus_not_cited_subset(self):
        ctx = dict(
            matched_count=100,
            groups=[dict(name="A", count=53), dict(name="B", count=35), dict(name="C", count=12)],
            corpus=[dict(year="2025")] * 99 + [dict(year="2024")],
        )
        (row,) = insights.distribution(ctx)
        self.assertIn("88편(88.0%)", row["summary"])
        self.assertIn("99편", row["detail"])
        self.assertIn("주의", row["detail"])
        result = example()
        result["citations"].insert(0, dict(kind="graph", id="G1", excerpt=""))
        result["citations"][1]["id"] = "G3"
        result["presentation"]["landscape"] = dict(sections=[])
        insights.attach(result, ctx, [])
        self.assertIn("88편(88.0%)", result["citations"][0]["excerpt"])
        self.assertIn("88편(88.0%)", result["answer"])

    def test_local_repair_and_representatives(self):
        chat_models._pipeline()
        request = dict(self.request, settings=dict(effort="low", max_output_tokens=2048))
        generate = Mock(
            side_effect=[dict(self.raw, case=self.raw["trend"], trend=self.raw["case"]), self.raw]
        )
        items, calls = chat_models._synthesize(request, self.claims, generate, time.monotonic() + 80)
        self.assertEqual(calls, 2)
        self.assertEqual(len(items), 3)
        self.assertEqual(generate.call_args.args[0]["settings"]["effort"], "none")
        self.assertEqual(request["settings"]["effort"], "low")
        sources = [dict(id=f"G{i}", group="재료" if i < 3 else "물리") for i in (1, 2, 3)]
        request["synthesis"]["papers"].append("G3")
        request["params"] = {"sources": sources}
        cards = insights.prompt(request, [*self.claims, dict(source_id="G3", text="관측 자료와 비교")])[3]
        self.assertEqual(cards["E2"]["refs"], ["G3"])

    def test_preserve_negation_nouns_and_units(self):
        self.assertEqual(answer_text.sentences("평가했다.AI 결과다.반면 새 실험이다."),
                         ["평가했다.","AI 결과다.","반면 새 실험이다."])
        for original, expected in [
            ("두 방법을 비교했다.", "두 방법을 비교"),
            ("추가 검증이 필요합니다.", "추가 검증이 필요"),
            ("문제를 분석함", "문제를 분석"),
            ("연구의 목적임", "연구의 목적"),
            ("수율이 10.5%임", "수율이 10.5%"),
            ("데이터를 포함함", "데이터를 포함"),
            ("연구팀의 책임", "연구팀의 책임"),
            ("게임", "게임"),
            ("시간 프레임", "시간 프레임"),
            ("검증에 쓰인 프레임임", "검증에 쓰인 프레임"),
            ("연구자의 책임임", "연구자의 책임"),
            ("자율 연구 프레임워크이다.", "자율 연구 프레임워크"),
            ("실험의 재현성을 중시함", "실험의 재현성을 중시"),
            ("추가 검증이 시급함", "추가 검증이 시급"),
            ("공통 기관은 ‘Google’임", "공통 기관은 ‘Google’"),
            ("연구를 지원하는 시스템임", "연구를 지원하는 시스템"),
            ("검증이 가능해 보임", "검증이 가능해 보임"),
            ("새 접근을 가능하게 함", "새 접근이 가능"),
            ("성능을 높였음", "성능 향상"),
            ("시간을 줄였음", "시간 감소"),
            ("후속 연구가 필요한 것으로 보임", "후속 연구의 필요성 시사"),
            ("위험을 감수하지 않음", "위험을 감수하지 않음"),
            ("영향은 확인되지 않았다.", "영향은 확인되지 않았음"),
            ("일치 여부를 검토해야 함", "일치 여부를 검토할 필요"),
        ]:
            with self.subTest(original=original):
                self.assertEqual(answer_text.report_phrase(original), expected)

    @unittest.skipUnless(
        answer_export.BUILD.is_file() and answer_export.PYTHON.is_file(), "local Hancom export"
    )
    def test_editable_hwpx_structure(self):
        result = example()
        insights.attach(result, {}, insights.validate(self.raw, self.cards))
        data, _ = answer_export.render("연구 동향", result, [])
        with ZipFile(io.BytesIO(data)) as archive:
            section = ET.fromstring(archive.read("Contents/section0.xml"))
            text = "".join(el.text or "" for el in section.findall(".//{*}t"))
            self.assertLess(text.index("외부 검증의 확대"), text.index("검토 범위"))
            self.assertLess(text.index("II. 시사점"), text.index("참고문헌"))
            self.assertEqual(text.count("검증을 도입 [1, 2]"), 1)
            self.assertNotIn("[G1]", text)
