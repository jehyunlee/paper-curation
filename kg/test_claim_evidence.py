"""Synthetic end-to-end regressions. No graph, user documents, or provider required."""
import unittest
from copy import deepcopy

from kg import answer_views, chat_models, claim_evidence, inquiry, landscape_report as report


class EvidenceTests(unittest.TestCase):
    def test_prefix_labels_parallel_values_and_device_counts(self):
        parallel = "모델 A와 모델 B의 정확도는 각각 90%, 80%."
        for source, supported, contradicted in (
            ("모델 A의 정확도는 90%, 모델 B의 정확도는 80%.",
             "모델 B의 정확도는 80%.", "모델 B의 정확도는 90%."),
            (parallel, "B 모델 정확도는 80%.", "모델 B의 정확도는 90%."),
            (parallel, parallel, "모델 A와 모델 B의 정확도는 각각 80%, 90%."),
            (parallel, parallel, "모델 B와 모델 A의 정확도는 각각 90%, 80%."),
            ("학습 시간은 5분 이내.", "학습 시간은 5분 이내였다.", "학습 시간은 5분을 초과했다."),
            ("GPU 2개를 사용했다.", "2개의 GPU를 사용함.", "CPU 2개를 사용했다."),
            ("GPU 2개와 CPU 3개를 사용했다.", "CPU 3개 사용.", "CPU 2개 사용."),
        ):
            with self.subTest(source=source, claim=contradicted):
                self.assertIsNone(claim_evidence.evidence(contradicted, {"G2": source}))
                self.assertTrue(claim_evidence.evidence(supported, {"G2": source}))
        for source in ("모델 A와 모델 B의 정확도는 90%, 80%.",
                       "모델 A와 모델 B의 정확도는 각각 90%, 80%, 70%."):
            self.assertIsNone(claim_evidence.evidence("모델 A와 모델 B의 정확도는 80%, 90%.",
                                                     {"G2": source}))

    def test_threshold_negation_and_subject_are_bound_to_each_value(self):
        for source, supported, contradicted in (
            ("정확도 95%에 도달하지 못했다.", "정확도 95%에 도달하지 못함.", "정확도 95%에 도달했다."),
            ("정확도는 90% 미만.", "정확도 90% 미만임.", "정확도는 90% 이상."),
            ("정확도 90% 이하.", "정확도 ≤ 90%.", "정확도 90% 초과."),
            ("A 모델 정확도 90%, B 모델 정확도 80%.", "B 모델 정확도 80%.", "B 모델 정확도 90%."),
            ("A 모델 정확도 90% 미만, B 모델 정확도 80% 이상.", "A 모델 정확도 90% 미만.",
             "B 모델 정확도 80% 미만."),
            ("A 모델은 정확도 95%에 도달하지 못했고, B 모델은 정확도 90%를 기록했다.",
             "B 모델 정확도 90%.", "A 모델 정확도 95%."),
        ):
            with self.subTest(source=source):
                self.assertIsNone(claim_evidence.evidence(contradicted, {"G2": source}))
                self.assertTrue(claim_evidence.evidence(supported, {"G2": source}))
        self.assertIsNone(claim_evidence.evidence("정확도 95% 도달.", {"G2": "정확도 95%"},
                            originals={"G2": "정확도 95%에 도달하지 못했다."}))

    def test_units_metrics_context_and_direction_are_not_interchangeable(self):
        rejected = [
            ("평가를 5회 실시함.", "평가를 5배 실시함."),
            ("정확도 90%를 확인함.", "오류율 90%를 확인함."),
            ("정확도90", "오류율90"),
            ("정확도는 90%, 오류율은 10%임.", "오류율은 90%임."),
            ("정확도가 5%p 상승함.", "정확도가 5% 상승함."),
            ("정확도가 5% 증가함.", "정확도가 5% 감소함."),
            ("정확도가 5% 증가하지 않음.", "정확도가 5% 증가함."),
            ("정확도가 감소함.", "정확도가 증가함."),
            ("A 모델 대비 정확도 5% 상승.", "B 모델 대비 정확도 5% 상승."),
            ("학습 데이터에서 정확도 90%.", "검증 데이터에서 정확도 90%."),
            ("실험 A에서 정확도 90%, 실험 B에서 정확도 80%.", "실험 A에서 정확도 80%."),
            ("MNIST에서 오류율 5% 감소.", "ImageNet에서 오류율 5% 감소."),
            ("정확도 90%. 오차 4점.", "정확도 90%에 오차 4점."),
            ("최대 5배 증가.", "평균 5배 증가."),
        ]
        for source, claim in rejected:
            with self.subTest(claim=claim):
                self.assertIsNone(claim_evidence.evidence(claim, {"G2": source}))

    def test_valid_paraphrase_gives_server_sentence_id_and_measurement_fields(self):
        source = "첫 번째 문장.\nMNIST에서 A 모델 대비 정확도를 5%p 높임."
        links = claim_evidence.evidence("MNIST에서 A 대비 accuracy 5%p 상승.", {"G2": source})
        self.assertEqual([row["sentence_id"] for row in links], ["G2:S2"])
        self.assertEqual(links[0]["quote"], source.splitlines()[1])
        self.assertEqual(links[0]["measurements"], [
            dict(value="5", unit="%p", direction="증가", metric="정확도",
                 comparison=["a"], condition=["mnist"])])
        self.assertEqual(claim_evidence.measurements("GPT-4, CIFAR-10, ResNet50 및 F1."), [])
        self.assertIsNotNone(claim_evidence.evidence("오차를 12% 낮춤.", {"G2": "오차를 12% 줄임."}))

    def test_general_answer_verifies_only_quoted_sentence_and_routes_to_view(self):
        chat_models._pipeline()
        from lib.text_providers import TextProviderError
        sources = [{"id": "G2", "text": "정확도는 90%임. 오류율은 10%임."}]
        def reply(claim):
            return {"status": "completed", "claims": [
                dict(source_id="G2", text=claim, quote="오류율은 10%임.")]}
        for claim in ("오류율은 90%임.", "정확도는 10%임.", "정확도는 90%임."):
            with self.subTest(claim=claim), self.assertRaises(TextProviderError) as caught:
                chat_models._verified(reply(claim), sources)
            self.assertEqual(caught.exception.reason, "measurement_mismatch")
        checked = chat_models._verified(reply("오류율 10%를 기록함."), sources)
        view = answer_views.build("주요 결과", {"retrieval": "general"}, checked,
                                  [dict(id="G2", label="결과", kind="paper")])
        self.assertEqual(view["claim_evidence"][0]["sentence_id"], "G2:S2")

    def test_inquiry_cannot_borrow_the_opposite_columns_number_or_tamper_after_validation(self):
        sources = [dict(id="G1", text="집계"), dict(id="G2", text="정확도는 90%임."),
                   dict(id="G3", text="정확도는 80%임.")]
        groups = {"첫 방법": ["G2"], "둘째 방법": ["G3"]}
        request = dict(inquiry=dict(groups=groups), params=dict(sources=sources))
        row = dict(axis="검증", id0="A1", id1="B1", finding0="정확도 90%.",
                   finding1="정확도 80%.", conclusion="검증 조건이 다름.")
        for change in ({"finding0": "정확도 80%."}, {"conclusion": "오류율 90%."}):
            with self.assertRaises(ValueError):
                inquiry.cited(dict(status="completed", claims=[dict(row, **change)]), request)
        claims = inquiry.cited(dict(status="completed", claims=[row]), request)["claims"]
        context = dict(evidence_groups=groups, retrieval="contrast", answer_plan="결과")
        result = inquiry.compose(sources, [], context, claims)
        self.assertEqual([e["sentence_id"] for e in result["presentation"]["claim_evidence"]],
                         ["G2:S1", "G3:S1"])
        claims[0]["text"] = claims[0]["text"].replace("90%", "95%")
        with self.assertRaises(ValueError):
            inquiry.compose(sources, [], context, claims)

    def test_landscape_checked_at_generation_and_again_at_assembly(self):
        sources = [dict(id="G1", text="범위"), dict(id="G2", text="평가를 5회 실시함. 정확도 90% 확인.",
                    title="검증 연구", sub="평가", lead=True)]
        text = dict(text="정확도 90% 확인.", refs=["G2"])
        synth = dict(description=text, branches=[],
                     outline={k:dict(text="오류율 90% 확인.", refs=["G2"]) for k in report._OUTLINE_FIELDS})
        raw = dict(status="completed", claims=[dict(source_id="G2", finding="평가를 5회 실시함.",
                   analysis="정확도 90% 확인. 오류율 90% 확인.")], synthesis=synth,
                   leads=dict(G2=dict(contribution="평가를 5배 실시함.", originality="미확인")))
        claims = report.cited(raw, sources)["claims"]
        self.assertNotIn("오류율", str(claims))
        self.assertEqual(claims[0]["contribution"], "")
        context = dict(matched_count=1, landscape_label="검증", map_root="검증",
                       corpus=[dict(year="2026", group="A", sub="평가", secondary=[])],
                       groups=[dict(name="A", count=1, refs=["G2"], all_refs=["G2"], subtopics={"평가":1})])
        citations = [dict(id="G1", kind="scope"), dict(id="G2", kind="paper")]
        result = report.compose(sources, citations, context, claims)
        ids = {item["sentence_id"] for item in result["presentation"]["claim_evidence"]}
        self.assertEqual(ids, {"G2:S1", "G2:S2"})
        for field in ("text", "contribution"):
            altered = deepcopy(claims)
            altered[0][field] = "오류율 90% 확인."
            with self.assertRaises(ValueError):
                report.compose(sources, citations, context, altered)
        self.assertIn("G2", report.validate_paper_notes({"G2":"평가를 5배 실시함."},
                       {"G2": "제목\n평가를 5회 실시함."}, {}))

    def test_all_cards_compete_even_in_batch_without_detail_quota(self):
        scope = dict(id="G1", text="범위")
        papers = [dict(id=f"G{i+2}", group="A", title=f"실험 {i}",
                       card="실험\n자료를 검토함.") for i in range(90)]
        papers[-1].update(title="기상 예측", card="기상 예측\n기준선 대비 정확도를 5% 높여 검증함.")
        request = dict(params=dict(question="기상 예측", sources=[scope, *papers]), triage=dict(quota={"A":1}))
        parts = list(report.triage_sections(request))
        self.assertEqual([p["picks"] for p in parts], [1, 0])
        results = []
        for part in parts:
            ids = [item["id"] for item in part["params"]["sources"][1:]]
            results.append(dict(group="A", notes={sid:"검토함" for sid in ids},
                                picks=ids[:part["picks"]], overview="검토함.", overview_refs=ids[:3]))
        for batches in (results, results[::-1]):
            review = report.merge_triage(batches, request)
            self.assertEqual(review["groups"]["A"]["picks"], ["G91"])
            self.assertEqual(len(review["notes"]), 90)
            self.assertTrue(report.selected(request, review)["params"]["sources"][1]["lead"])


if __name__ == "__main__":
    unittest.main()
