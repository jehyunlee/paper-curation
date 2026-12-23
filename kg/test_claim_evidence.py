"""Synthetic end-to-end regressions. No graph, user documents, or provider required."""
import unittest
from copy import deepcopy
from unicodedata import normalize

from kg import answer_views, chat_models, claim_evidence, inquiry, landscape_report as report


class EvidenceTests(unittest.TestCase):
    def test_automation_level_range_in_the_acceleration_consortium_review(self):
        # G2.2 in the local institution survey, Gary Tom et al., Chemical Reviews (2024).
        review = ("SDL 자동화 수준 프레임워크: 소프트웨어와 하드웨어 자동화 차원에서 "
                  "Level 1-5로 구분하는 계층적 분류 체계 제시.")
        for claim in ("자율실험실의 5단계 자동화 기준", "자동화 수준을 5단계로 구분했다.",
                      "자동화 수준을 다섯 단계로 분류했다.", "자동화 수준 1~5단계",
                      "1단계부터 5단계까지의 분류", "Levels 1–5"):
            with self.subTest(claim=claim):
                issues = []
                links = claim_evidence.evidence(claim, {"G2": review}, issues=issues)
                self.assertEqual(issues, [])
                self.assertEqual(links[0]["quote"], review)
                self.assertTrue(all(m["unit"] == "단계" for m in links[0]["measurements"]))
        self.assertTrue(claim_evidence.evidence("Level 1-5", {"G2": "자동화 수준 1~5단계"}))
        for claim in ("5단계에 도달했다.", "5단계 달성", "Level 5에 도달했다.", "1~5단계를 달성했다.",
                      "자동화 수준을 5단계로 구분하지 않았다.", "2~5단계", "1~4단계", "5~1단계", "1~5개",
                      "1~5단계로 구분하고 정확도 5%를 달성했다.", "1~5단계로 구분하고 5단계도 달성했다."):
            with self.subTest(claim=claim):
                self.assertIsNone(claim_evidence.evidence(claim, {"G2": review}))

    def test_level_endpoint_is_not_a_count_or_an_achievement(self):
        for source in ("Level 5", "진정한 Level 5 SDL (완전 자율 일반 목적 실험실)은 아직 미달성이며",
                       "Level 0-5로 구분했다.", "2~5단계로 구분했다.", "Level 1-5", "Level 1-5로 구분하지 않았다.",
                       "Level 1-5%로 구분했다.", "Level 1 -5로 구분했다.", "Level -1~5로 구분했다.",
                       "값 5로 구분했다.", "1~5로 구분했다.", "5단계", "5단계 미달성", "Level 5 미달성",
                       "-1~5단계로 구분했다.", "1.1~5단계로 구분했다.", "2단계에서 5단계로 구분했다."):
            for claim in ("자동화 수준을 5단계로 구분했다.", "다섯 단계로 분류했다.", "5단계에 도달했다.", "Level 5 달성"):
                with self.subTest(source=source, claim=claim):
                    self.assertIsNone(claim_evidence.evidence(claim, {"G2": source}))
        for source in ("Level 1-5%", "Level 1-5개", "Level 1-5.1", "Level -1~5", "Level 1 -5",
                       "Level 1. Level 5.", "Level 1-3 및 Level 3-5", "1도에서 5도", "1~5"):
            with self.subTest(source=source):
                self.assertIsNone(claim_evidence.evidence("1~5단계", {"G2": source}))
        self.assertIsNone(claim_evidence.evidence(
            "5단계로 구분했다.", {"G2": "Level 1-5로 구분"}, originals={"G2": "Level 1-5로 구분하지 않았다."}))
        self.assertTrue(claim_evidence.evidence("2~5단계", {"G2": "Level 2-5"}))
        self.assertEqual([m["value"] for m in claim_evidence.measurements("온도 -1~-5도")], ["-1", "-5"])

    def test_level_classification_preserves_negation_and_does_not_imply_implementation(self):
        for expression in ("구분할 수 없다.", "구분할 수 없는 사례", "구분할 수 없어 보류했다.",
                           "구분 안 한다.", "구분을 거부했다.", "구분 불가", "구분하지 않았다."):
            with self.subTest(expression=expression):
                self.assertIsNone(claim_evidence.evidence(
                    "5단계로 구분했다.", {"G2": "Level 1-5로 " + expression}))
                self.assertIsNone(claim_evidence.evidence(
                    "5단계로 " + expression, {"G2": "Level 1-5로 구분했다."}))
                self.assertIsNone(claim_evidence.evidence(
                    "1~5단계로 " + expression, {"G2": "Level 1-5로 구분했다."}))
        for action in ("구현했다.", "실증했다.", "모두 완성했다.", "자동화했다.", "자동화 했습니다."):
            with self.subTest(action=action):
                self.assertIsNone(claim_evidence.evidence(
                    "Level 1-5를 " + action, {"G2": "Level 1-5로 구분했다."}))
                self.assertIsNone(claim_evidence.evidence(
                    "1~5단계를 " + action, {"G2": "Level 1-5로 구분했다."}))
        self.assertIsNone(claim_evidence.evidence("5단계로 구분했다.", {"G2": ">1~5단계로 구분했다."}))

    def test_conference_edition_aliases_preserve_venue_year_and_real_counts(self):
        header = "NeurIPS 2026 AI4Science · Agentic System 연구 — 분야별 정리"
        source = {"G2": header}
        for claim in ("2026년 NeurIPS AI4Science 분야별 정리", "NeurIPS2026에서 발표된 연구",
                      "NeurIPS-2026 연구", "NeurIPS 2026 분야별 정리"):
            with self.subTest(claim=claim):
                links = claim_evidence.evidence(claim, source)
                self.assertEqual(links[0]["quote"], header)
                self.assertEqual(links[0]["measurements"][0]["unit"], "년")
        for wrong in ("ICML2026", "NeurIPS2025", "NeurIPS2026편", "NeurIPS 2026%",
                      "NeurIPS 2026분", "NeurIPS 2026개", "NeurIPS 2026.5"):
            with self.subTest(wrong=wrong):
                self.assertIsNone(claim_evidence.evidence(wrong, source))
        self.assertIsNone(claim_evidence.evidence("NeurIPS2026", {"G2": "NeurIPS 연구"}))
        self.assertIsNone(claim_evidence.evidence("소재 67편", {"G2": "소재 67"}))

    def test_explicit_identifier_aliases_do_not_hide_quantitative_changes(self):
        source = {"G2": "AlphaFold3를 이용한 3D 구조 예측."}
        self.assertTrue(claim_evidence.evidence("AlphaFold 3으로 3차원 구조를 예측했다.", source))
        for wrong in ("AlphaFold 2", "AlphaFold 3회", "AlphaFold 3%", "2차원 구조"):
            with self.subTest(wrong=wrong):
                self.assertIsNone(claim_evidence.evidence(wrong, source))
        self.assertIsNone(claim_evidence.evidence("3차원", {"G2": "3D"}, originals={"G2": "13D"}))
        source = {"G2": "CIFAR-10에서 정확도 90%."}
        self.assertTrue(claim_evidence.evidence("CIFAR 10에서 정확도 90%.", source))
        for wrong in ("CIFAR 100에서 정확도 90%.", "CIFAR 10에서 정확도 91%.",
                      "CIFAR 10에서 오류율 90%.", "CIFAR 10에서 정확도 90%p."):
            with self.subTest(wrong=wrong):
                self.assertIsNone(claim_evidence.evidence(wrong, source))

    def test_identifiers_and_editions_are_local_to_their_results(self):
        for first, second, alias in (
            ("GPT 3는", "GPT 4는", "GPT-4는"),
            ("2D는", "3D는", "3차원은"),
            ("NeurIPS 2025", "NeurIPS 2026", "2026년 NeurIPS"),
            ("NeurIPS 2026", "ICML 2026", "ICML2026"),
        ):
            with self.subTest(alias=alias):
                text = f"{first} 정확도 80%, {second} 정확도 90%."
                self.assertTrue(claim_evidence.evidence(f"{alias} 정확도 90%.", {"G2": text}))
                self.assertIsNone(claim_evidence.evidence(f"{alias} 정확도 80%.", {"G2": text}))
                self.assertIsNone(claim_evidence.evidence(
                    f"{first} 정확도 90%, {second} 정확도 80%.", {"G2": text}))
                self.assertIsNone(claim_evidence.evidence(
                    "정확도 80%", {"G2": "정확도 80%"}, originals={"G2": text}))
        for names in ("GPT 3와 GPT 4", "2D와 3D", "NeurIPS 2025와 NeurIPS 2026"):
            with self.subTest(names=names):
                text = f"{names}의 정확도는 각각 80%, 90%."
                self.assertTrue(claim_evidence.evidence(text, {"G2": text}))
                self.assertIsNone(claim_evidence.evidence(
                    f"{names}의 정확도는 각각 90%, 80%.", {"G2": text}))

    def test_benchmark_heading_connective_is_not_a_dataset_but_names_are_preserved(self):
        quote = "공개 자료로부터 95개 대상과 6개 그룹을 구성했다."
        original = "**공개 분쟁 기반 벤치마크 구축**: " + quote
        self.assertTrue(claim_evidence.evidence(quote, {"G1": quote}, originals={"G1": original}))
        self.assertIsNone(claim_evidence.evidence(quote.replace("95개", "95회"), {"G1": quote},
                                                   originals={"G1": original}))
        result = "정확도는 90%였다."
        source = "**MNIST 기반 벤치마크 구축**: " + result
        self.assertIsNone(claim_evidence.evidence(result, {"G1": result}, originals={"G1": source}))
        self.assertIsNone(claim_evidence.evidence("ImageNet 기반 벤치마크에서 " + result, {"G1": source}))
        self.assertTrue(claim_evidence.evidence("MNIST에서 " + result, {"G1": source}))
        for condition in ("야간", "실외", "훈련", "외부", "실험군"):
            full = f"**{condition} 기반 벤치마크 구축**: " + result
            self.assertIsNone(claim_evidence.evidence(result, {"G1": result}, originals={"G1": full}))

    def test_training_dataset_synonyms_preserve_split_boundaries(self):
        src = {"G1": "훈련 데이터에서 정확도는 90%였다."}
        self.assertTrue(claim_evidence.evidence("학습 데이터에서 정확도는 90%였다.", src))
        for split in ("검증", "시험", "테스트", "외부"):
            self.assertIsNone(claim_evidence.evidence(f"{split} 데이터에서 정확도는 90%였다.", src))

    def test_unit_aliases_and_korean_particles_keep_percentage_points_distinct(self):
        for alias in ("5퍼센트포인트", "5 퍼센트 포인트", "5% 포인트", "5 percentage points가"):
            with self.subTest(alias=alias):
                self.assertTrue(claim_evidence.evidence(alias, {"G2": "5%p"}))
                self.assertIsNone(claim_evidence.evidence(alias, {"G2": "5%"}))
        self.assertTrue(claim_evidence.evidence("5 percent가", {"G2": "5%"}))
        self.assertTrue(claim_evidence.evidence("5 ms로", {"G2": "5ms"}))
        self.assertIsNone(claim_evidence.evidence("5 ms로", {"G2": "5s"}))

    def test_list_labels_do_not_stand_in_for_measurements(self):
        source = {"G2": "정확도는 90%였다."}
        for prefix in ("1. ", "2) ", "(3) ", "**4.** ", "**5. 연구 결과**\n",
                       "### 12. 결과\n", "### 1.2. 검증\n"):
            with self.subTest(prefix=prefix):
                links = claim_evidence.evidence(prefix + source["G2"], source)
                self.assertEqual([f["value"] for link in links for f in link["measurements"]], ["90"])
                self.assertIsNone(claim_evidence.evidence(prefix + "정확도는 91%였다.", source))
        for prefix in ("1. ", "1) ", "(1) ", "**1.** "):
            numbered = {"G2": prefix + source["G2"]}
            self.assertIsNone(claim_evidence.evidence("정확도 1.", numbered))
            self.assertIsNone(claim_evidence.evidence("1.", numbered))
        links = claim_evidence.evidence("정확도 90%.", {"G2": "배경.\n1. 정확도 90%."})
        self.assertEqual(links[0]["sentence_id"], "G2:S3")
        for claim in ("1.", "1.5점", "2편", "2026년 연구", "**1. 99% 달성**", "연구 건수는 1. 비교 결과"):
            with self.subTest(claim=claim):
                self.assertIsNone(claim_evidence.evidence(claim, source))

    def test_quote_formatting_preserves_sentence_and_qualifiers(self):
        original = normalize("NFD", "첫 문장. MNIST에서 __정확도__가   `90`%로 증가했다.")
        quote = "MNIST에서 정확도가 90%로 증가했다."
        sources = {"G2": quote}
        links = claim_evidence.evidence(quote, sources, originals={"G2": original})
        self.assertEqual((links[0]["sentence_id"], links[0]["quote"]), ("G2:S2", quote))
        for wrong in ("ImageNet에서 정확도가 90%로 증가했다.", "MNIST에서 정확도가 90% 증가했다.",
                      "MNIST에서 오류율이 90%로 증가했다."):
            self.assertIsNone(claim_evidence.evidence(wrong, sources, originals={"G2": original}))
        negated = normalize("NFD", "MNIST에서 __정확도__가   `90`%로 증가하지 않았다.")
        self.assertIsNone(claim_evidence.evidence(quote, {"G2": quote[:-3]}, originals={"G2": negated}))

    def test_english_percentage_endpoint_is_distinct_from_delta(self):
        for verb, direction in (("increased", "증가"), ("decreased", "감소")):
            endpoint = {"G2": f"Accuracy {verb} to 90%."}
            delta = {"G2": f"Accuracy {verb} by 90%."}
            self.assertTrue(claim_evidence.evidence(f"정확도가 90%로 {direction}했다.", endpoint))
            self.assertTrue(claim_evidence.evidence(f"정확도가 90% {direction}했다.", delta))
            self.assertIsNone(claim_evidence.evidence(f"정확도가 90% {direction}했다.", endpoint))
            self.assertIsNone(claim_evidence.evidence(f"정확도가 90%로 {direction}했다.", delta))

    def test_issue_is_one_fixed_code_and_only_when_rejected(self):
        for claim, quote, issue in (
            ("정확도 91%. 98%.", "정확도 90%.", "value"),
            ("정확도 90%p.", "정확도 90%.", "unit"),
            ("정확도 90%.", "오류율 90%.", "metric"),
            ("정확도 90% 증가.", "정확도 90% 감소.", "direction"),
            ("MNIST에서 정확도 90%.", "ImageNet에서 정확도 90%.", "condition"),
            ("A 대비 정확도 90%.", "B 대비 정확도 90%.", "comparison"),
            ("모델 A와 모델 B의 정확도는 90%, 80%.", "정확도 90%.", "ambiguous"),
            ("정확도 90%와 오차 4점.", "정확도 90%. 오차 4점.", "sentence_scope"),
            ("정확도 감소.", "정확도 증가.", "trend"),
            ("정확도 90%.", "자료에 없음.", "unsupported"),
        ):
            with self.subTest(issue=issue):
                issues = []
                self.assertIsNone(claim_evidence.evidence(claim, {"G2": quote}, issues=issues))
                self.assertEqual(issues, [issue])
        issues = []
        self.assertTrue(claim_evidence.evidence("정확도 90%.", {"G2": "정확도 90%."}, issues=issues))
        self.assertEqual(issues, [])
        self.assertIsNone(claim_evidence.evidence("정확도 90%.", {"G2": "정확도 90%"},
                          originals={"G2": "정확도 90% 미만."}, issues=issues))
        self.assertEqual(issues, ["quote_boundary"])

    def test_metric_abbreviations_before_korean_particles_keep_their_identity(self):
        for label, wrong in (("MAE", "MSE"), ("MSE", "MAE"), ("AUC", "ACC"), ("ACC", "AUC")):
            with self.subTest(label=label):
                source = {"G2": f"테스트 세트에서 {label}는 0.42였다."}
                self.assertTrue(claim_evidence.evidence(f"테스트 세트에서 {label.lower()} 0.42를 기록했다.", source))
                self.assertIsNone(claim_evidence.evidence(f"테스트 세트에서 {wrong}는 0.42였다.", source))
        for name in ("MACC", "AUC2", "MAE_test", "MSEnet"):
            self.assertEqual(claim_evidence.measurements(f"{name} 0.42")[0]["metric"], "")

    def test_equal_decimals_preserve_display_precision_and_every_other_qualifier(self):
        source = {"G2": "MNIST에서 모델 A의 정확도는 90.0%였다."}
        for value in ("90", "90.000"):
            links = claim_evidence.evidence(f"MNIST에서 모델 A의 정확도는 {value}%였다.", source)
            self.assertEqual(links[0]["measurements"][0]["value"], value)
        for claim in ("MNIST에서 모델 A의 정확도는 90.0000000000000000001%였다.",
                      "MNIST에서 모델 A의 정확도는 9%였다.",
                      "MNIST에서 모델 A의 정확도는 90%p였다.",
                      "MNIST에서 모델 B의 정확도는 90%였다.",
                      "ImageNet에서 모델 A의 정확도는 90%였다.",
                      "MNIST에서 모델 A의 정확도는 90%가 아니었다.",
                      "MNIST에서 모델 A의 오류율은 90%였다."):
            with self.subTest(claim=claim):
                self.assertIsNone(claim_evidence.evidence(claim, source))

    def test_korean_percentage_endpoint_is_distinct_from_the_size_and_direction_of_change(self):
        endpoint = "MNIST에서 정확도가 90%로 증가했다."
        delta = "MNIST에서 정확도가 90% 증가했다."
        source = {"G2": endpoint}
        self.assertTrue(claim_evidence.evidence(endpoint, source))
        self.assertTrue(claim_evidence.evidence("MNIST에서 정확도가 90.0%로 상승했다.", source))
        self.assertIsNone(claim_evidence.evidence(endpoint, {"G2": delta}))
        for ending in ("로 향상됐다.", "까지 줄어들었다.", "로 하락했다."):
            target = "정확도는 90.0%" + ending
            change = "정확도는 90% " + ending.split(" ")[1]
            self.assertTrue(claim_evidence.evidence(target.replace("90.0", "90"), {"G2": target}))
            self.assertIsNone(claim_evidence.evidence(change, {"G2": target}))
            self.assertIsNone(claim_evidence.evidence(target, {"G2": change}))
        for claim in (delta, "MNIST에서 정확도가 90%로 감소했다.", "MNIST에서 정확도가 90%로 증가하지 않았다."):
            with self.subTest(claim=claim):
                self.assertIsNone(claim_evidence.evidence(claim, source))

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
