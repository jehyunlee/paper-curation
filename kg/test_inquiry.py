"""Scenario-level retrieval, source partition and rendering regressions."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kg import chat, chat_models, inquiry
from kg.build_knowledge_graph import browser_views
from kg.test_chat import FakeRuntime


class InquiryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        kg = root / "kg"
        kg.mkdir()
        papers = root / "docs/papers"
        nodes = [
            dict(id="i", kind="institution", label="Example Lab"),
            dict(id="j", kind="institution", label="Other Lab"),
        ]
        edges = []
        for slug, title, year, org in [
            ("a", "단백질 구조 예측 모델", 2023, "i"),
            ("b", "단백질 구조 예측 검증", 2024, "i"),
            ("c", "단백질 구조 예측 개선", 2025, "i"),
            ("d", "단백질 구조 예측 한계", 2025, "j"),
            ("e", "날씨 예측 모델", 2025, "j"),
            ("f", "단백질 서열 생성", 2020, "j"),
        ]:
            nodes.append(
                dict(
                    id=slug,
                    kind="paper",
                    slug=slug,
                    label=title,
                    date=str(year),
                    topics=["science"],
                    essence=title,
                )
            )
            provenance = ["scopus-unconfirmed" if slug == "d" else "pdf"]
            edges.append(dict(source=slug, target=org, relation="affiliated_with", provenance=provenance))
            folder = papers / slug
            folder.mkdir(parents=True)
            (folder / "review.md").write_text(
                "## Essence\n" + title + "\n## How\n기준선과 비교함.\n"
                "## Achievement\n결과가 개선됨.\n## Limitation\n새 환경에서 실패함.\n## Related Papers\n비공개 내용."
            )
        graph = dict(
            nodes=nodes,
            edges=edges,
            metadata=dict(schema_version=1, generated_at="test", warnings=[], inputs={"paper_count": 6}),
        )
        catalog, _ = browser_views(graph)
        (kg / "catalog.json").write_text(json.dumps(catalog))
        (kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = chat.ChatService(kg, papers, runtime=self.runtime)

    def search(self, q):
        return self.service.corpus.retrieve(q, [], {})

    def test_year_groups_and_missing_year(self):
        q = "단백질의 2024년도 동향을 다른 연도와 비교해줘"
        sources, refs, ctx = self.search(q)
        self.assertEqual(ctx["year_counts"], {"2023": 1, "2024": 1, "2025": 2})
        self.assertEqual(set(c["date"] for c in refs[1:]), {"2023", "2024", "2025"})
        missing = self.service.answer({"question": "단백질의 2017년도 동향"})
        self.assertEqual(missing["status"], "insufficient-data")
        self.assertFalse(self.runtime.requests)

    def test_method_and_transfer(self):
        s, _, ctx = self.search("단백질 구조 예측을 하기 위한 최선의 방법")
        self.assertEqual(ctx["retrieval"], "method")
        self.assertIn("실패함", s[1]["text"])
        self.assertNotIn("비공개", str(s))
        s, refs, ctx = self.search(
            "단백질 구조 예측을 해결하기 위해 다른 분야에서 활용할 수 있는 아이디어는?"
        )
        ids = ctx["evidence_groups"]["타 분야"]
        self.assertEqual([c["label"] for c in refs if c["id"] in ids], ["날씨 예측 모델"])
        self.assertIn("검증 전", s[0]["text"])

    def test_rank_by_unique_affiliated_papers_and_recent_survey(self):
        sources, _, ctx = self.search("단백질 분야에서 가장 영향력 있는 기관은?")
        self.assertEqual(ctx["ranking"], [["1", "Example Lab", "3"], ["2", "Other Lab", "1"]])
        self.assertIn("확정할 수 없어", sources[0]["text"])
        s, refs, ctx = self.search("Example Lab의 최근 2년간 연구 동향은?")
        self.assertEqual(ctx["retrieval"], "institution-survey")
        self.assertEqual([r["date"] for r in refs[1:]], ["2024", "2025"])

    def test_ranking_filters_papers_before_grouping_by_institution(self):
        for period, years in (
            ("2024년", ["2024"]),
            ("2023~2025년", ["2023", "2024", "2025"]),
            ("2023년부터 2025년까지", ["2023", "2024", "2025"]),
            ("2023년과 2025년", ["2023", "2025"]),
            ("최근 2년", ["2024", "2025"]),
        ):
            # An unrelated, newer weather paper must not anchor the recent window.
            with self.subTest(period=period), patch.object(
                inquiry.research, "_metadata", return_value={"e": ("2030", "", "")}
            ):
                _, refs, ctx = self.search(period + " 단백질 분야에서 가장 활발한 기관은?")
                self.assertEqual(ctx["retrieval"], "ranking")
                self.assertEqual(ctx["filter_years"], years)
                self.assertEqual(ctx["ranking"], [["1", "Example Lab", str(len(years))]])
                self.assertCountEqual([r["date"] for r in refs[1:]], years)

    def test_year_scopes_institution_survey_and_method_recommendations(self):
        for question, route in (
            ("Example Lab의 2024년 연구 성과", "institution-survey"),
            ("2024년 단백질 구조 예측을 하기 위한 최선의 방법", "method"),
        ):
            with self.subTest(question=question):
                _, refs, ctx = self.search(question)
                self.assertEqual(ctx["retrieval"], route)
                self.assertEqual(ctx["filter_years"], ["2024"])
                self.assertEqual(ctx["matched_count"], 1)
                self.assertEqual([r["date"] for r in refs[1:]], ["2024"])

    def test_transfer_requires_donor_papers_from_the_same_period(self):
        subject = "단백질 구조 예측을 해결하기 위해 다른 분야에서 활용할 수 있는 아이디어는?"
        _, refs, ctx = self.search("2025년 " + subject)
        self.assertEqual(ctx["retrieval"], "transfer")
        self.assertEqual({r["date"] for r in refs[1:]}, {"2025"})
        self.assertTrue(ctx["evidence_groups"]["타 분야"])
        # There is a 2024 target paper, but the weather example is from 2025.
        result = self.service.answer({"question": "2024년 " + subject})
        self.assertEqual(result["status"], "insufficient-data")
        self.assertFalse(self.runtime.calls)

    def test_missing_year_never_falls_back_to_all_years_or_calls_model(self):
        for question in (
            "2017년 단백질 분야에서 가장 활발한 기관은?",
            "2017년 단백질 구조 예측을 하기 위한 최선의 방법",
            "Example Lab의 2017년 연구 성과",
        ):
            with self.subTest(question=question):
                calls_before = len(self.runtime.calls)
                result = self.service.answer({"question": question})
                self.assertEqual(result["status"], "insufficient-data")
                self.assertFalse(result["citations"])
                self.assertEqual(len(self.runtime.calls), calls_before)

    def test_grouped_evidence_is_not_interchangeable(self):
        question = "단백질과 날씨의 비교/대조 분석"
        s, refs, ctx = self.search(question)
        request = dict(
            inquiry=dict(kind="contrast", groups=ctx["evidence_groups"]),
            params=dict(question=question, sources=s),
        )
        _, _, schema = chat_models.prompt_for(request)
        row = dict(
            axis="평가",
            id0="A1",
            id1="B1",
            finding0="구조 예측을 검증함.",
            finding1="날씨를 예측함.",
            conclusion="대상이 다름.",
        )
        checked = chat_models._validated(dict(status="completed", claims=[row]), schema, request)
        self.runtime.response = dict(status="completed", data=dict(claims=checked))
        result = self.service.answer(dict(question=question))
        self.assertEqual(result["presentation"]["columns"][1:3], ["단백질", "날씨"])
        self.assertEqual(len(result["presentation"]["rows"][0]["refs"]), 2)
        self.assertEqual(len(result["citations"]), 3)
        with self.assertRaises(KeyError):
            inquiry.cited(dict(status="completed", claims=[dict(row, id1="A1")]), request)
        checked[0]["support"][checked[0]["source_id"]] = "거짓 근거"
        with self.assertRaises(chat.ChatError):
            self.service.answer(dict(question=question))


class FocusedInquiryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        kg, papers = root / "kg", root / "docs/papers"
        kg.mkdir()
        nodes = [dict(id="topic:" + tag, label=tag, kind="topic", topic=tag) for tag in ("science", "other")]

        def paper(slug, title, year, method, result, *, topic="science", work=None):
            nodes.append(dict(id=slug, kind="paper", slug=slug, label=title, essence=title,
                              date=str(year), topics=[topic], work_id="work:" + (work or slug)))
            folder = papers / slug
            folder.mkdir(parents=True)
            (folder / "review.md").write_text(
                f"## Essence\n{title}\n## How\n{method}\n## Achievement\n{result}\n"
                "## Limitation\n외부 검증에 실패함.\n## Related Papers\n비공개 문구와 소량 데이터."
            )

        paper("direct", "Material property prediction", 2024, "측정 장비를 점검했다. " * 50
              + "소량의 실험 데이터로 가우시안 프로세스를 학습했다.", "오차를 줄였다.")
        paper("indirect", "물성 예측", 2024, "전이학습을 적용했다.", "적은 라벨 데이터로 오차가 감소했다.")
        paper("large", "물성 예측 대규모 실험", 2024, "실험 데이터가 부족하지 않았다.", "분석이 부족했다.")
        paper("not-small", "물성 예측과 규모", 2024, "소량의 실험 데이터가 아니라 대규모 데이터를 사용했다.",
              "We did not use a small experimental dataset.")
        paper("old", "물성 예측 과거 연구", 2023, "소량 실험 데이터로 학습했다.", "비용이 줄었다.")
        paper("outside", "물성 예측 다른 토픽", 2024, "적은 실험 데이터로 평가했다.", "검증했다.", topic="other")
        paper("drug", "Drug discovery", 2024, "능동학습을 사용했다.", "정확도는 80%였다.")
        paper("copy", "Drug discovery", 2024, "능동학습을 사용했다.", "정확도는 80%였다.", work="drug")
        paper("drug-last", "신약 개발 연구", 2023, "확산 모델을 사용했다.", "후보를 선별했다.")
        paper("cell", "Battery materials design", 2024, "Active learning을 적용했다.", "정확도는 90%였다.")
        paper("charge", "Battery charging", 2024, "능동학습을 사용했다.", "충전 시간만 평가했다.")
        paper("noise", "배터리 소재 실험", 2024, "확산 모델은 사용하지 않았다.", "재현성이 낮았다.")
        paper("protein", "Protein structure prediction", 2024, "전이학습을 사용했다.", "검증했다.")
        paper("weather", "Weather forecasting", 2024, "전이학습을 사용했다.", "검증했다.")
        graph = dict(nodes=nodes, edges=[], metadata=dict(schema_version=1, generated_at="test",
                     warnings=[], inputs={"paper_count": len(nodes)-2}))
        catalog, _ = browser_views(graph)
        (kg / "catalog.json").write_text(json.dumps(catalog))
        (kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = chat.ChatService(kg, papers, runtime=self.runtime)

    def search(self, q):
        return self.service.corpus.retrieve(q, [], {}, allow_embeddings=False)

    def test_scarce_data_requires_the_condition_in_visible_evidence(self):
        question = "#science 2024년 소량의 실험 자료로 물성을 예측하려면 어떤 방법이 가장 좋을까?"
        sources, refs, context = self.search(question)
        self.assertEqual(context["retrieval"], "method")
        self.assertEqual(context["filter_years"], ["2024"])
        self.assertEqual([r["label"] for r in refs[1:]], ["Material property prediction", "물성 예측"])
        self.assertIn("소량의 실험 데이터로 가우시안 프로세스를 학습했다.", sources[1]["text"])
        self.assertIn("간접 근거", sources[2]["text"])
        self.assertIn("외부 검증에 실패함", sources[1]["text"])
        self.assertNotIn("비공개", str(sources))
        self.assertIn("조건별 권고", inquiry.GOALS["method"][1])

    def test_transfer_groups_have_independent_sources_and_measurements(self):
        question = "#science 2024년 신약 개발에서 사용한 기법을 배터리 소재 설계에 적용할 수 있을까?"
        sources, refs, context = self.search(question)
        self.assertEqual(context["retrieval"], "transfer")
        self.assertEqual(context["filter_years"], ["2024"])
        self.assertEqual(context["shared_methods"], ["능동학습"])
        self.assertIn("검증 전 가설", sources[0]["text"])
        groups = context["evidence_groups"]
        self.assertEqual(len(groups), 2)
        by_id = {r["id"]: r["label"] for r in refs}
        left, right = [[by_id[sid] for sid in ids] for ids in groups.values()]
        self.assertEqual(left, ["Drug discovery"])
        self.assertEqual(right[0], "Battery materials design")
        self.assertNotIn("Battery charging", right)
        request = dict(params=dict(question=question, sources=sources), inquiry=dict(kind="transfer", groups=groups))
        row = dict(axis="조건", id0="A1", finding0="정확도는 80%였다.", id1="B1",
                   finding1="정확도는 90%였다.", conclusion="독립 검증이 필요하다.")
        result = inquiry.cited(dict(status="completed", claims=[row]), request)
        self.assertEqual(result["claims"][0]["column_refs"], ["G2", "G3"])
        with self.assertRaises(inquiry.claim_evidence.UnsupportedMeasurement):
            inquiry.cited(dict(status="completed", claims=[dict(row, finding0="정확도는 90%였다.")]), request)

    def test_transfer_respects_direction_and_missing_target_period(self):
        sources, refs, context = self.search("날씨 예측의 연구 방법을 단백질 구조 예측에도 활용할 수 있을까?")
        self.assertEqual(context["shared_methods"], ["전이학습"])
        self.assertEqual([r["label"] for r in refs[1:]], ["Weather forecasting", "Protein structure prediction"])
        self.assertIn("날씨 예측", sources[1]["text"])
        answer = self.service.answer(dict(question="2023년 신약 개발의 방법을 배터리 소재 개발에 응용할 수 있을까?"))
        self.assertEqual(answer["status"], "insufficient-data")
        self.assertFalse(self.runtime.calls)

    def test_brief_mentions_of_excluded_methods_are_not_a_shared_method(self):
        sources, refs, context = self.search("신약개발에서 쓰는 방법을 배터리소재 개발에 적용할 수 있나?")
        self.assertEqual(context["shared_methods"], ["능동학습"])
        self.assertNotIn("확산 모델", sources[0]["text"])
        self.assertNotIn("Battery charging", {ref.get("label") for ref in refs})
        self.assertIn("확산 모델은 사용하지 않았다.", str(sources))

    def test_negative_evidence_stays_local_to_the_sentence(self):
        focus = inquiry.inquiry_focus
        self.assertTrue(focus.limited_data("제약을 반영하지 않은 모델과 비교하고, 적은 라벨 데이터로 학습했다."))
        for text in ("소량의 실험 데이터가 아니라 대규모 데이터를 사용했다.",
                     "소량의 실험 데이터 대신 전체 자료를 이용했다.",
                     "We did not use a small experimental dataset.",
                     "We didn't train on a limited experimental dataset.",
                     "We used all samples rather than a small experimental dataset."):
            with self.subTest(text=text):
                self.assertFalse(focus.limited_data(text))
                self.assertFalse(focus.limited_data(text, experiment=True))
                self.assertTrue(focus.limited_data(text + " 별도 과제에서는 소량의 실험 자료로 평가했다.",
                                                   experiment=True))
        for text in ("능동학습은 배제했다.", "능동학습이 아닌 다른 방법을 선택했다.",
                     "Active learning was excluded.", "We chose another method instead of active learning."):
            with self.subTest(text=text):
                self.assertEqual(focus.method_mentions(text), set())
                self.assertEqual(focus.method_mentions(text + " 전이학습을 사용했다."), {"전이학습"})

    def test_scope_keeps_both_citations_for_shared_methods_outside_the_selected_pair(self):
        groups = {"출발 분야": ["G2", "G4"], "적용 분야": ["G3", "G5"]}
        source = ["두 분야에서 능동학습과 전이학습이 언급됨.",
                  "첫째\n방법 · 능동학습을 사용했다.", "둘째\n방법 · 능동학습을 적용했다.",
                  "셋째\n방법 · 전이학습을 적용했다.", "넷째\n방법 · 전이학습을 사용했다."]
        sources = [dict(id=f"G{i}", text=text) for i, text in enumerate(source, 1)]
        citations = [dict(id=s["id"]) for s in sources]
        request = dict(params=dict(sources=sources), inquiry=dict(kind="transfer", groups=groups))
        context = dict(retrieval="transfer", evidence_groups=groups, answer_plan="검토",
                       shared_methods=["능동학습", "전이학습"])
        row = dict(axis="비교", id0="A1", id1="B1", finding0="능동학습을 사용했다.",
                   finding1="능동학습을 적용했다.", conclusion="추가 검증이 필요하다.")
        claims = inquiry.cited(dict(status="completed", claims=[row]), request)["claims"]
        view = inquiry.compose(sources, citations, context, claims)
        self.assertEqual(view["presentation"]["rows"][0]["refs"], ["G2", "G3"])
        self.assertIn("전이학습 [G4] [G5]", view["answer"])
        self.assertEqual([r["excerpt"] for r in view["citations"]], source)
        sources[4]["text"] = "넷째\n방법 · 전이학습은 배제했다."
        with self.assertRaises(ValueError):
            inquiry.compose(sources, citations, context, claims)

    def test_selected_findings_are_verbatim_and_bound_to_the_right_column(self):
        groups = {"출발": ["G2"], "적용": ["G3"]}
        left = "결과 · 시험 자료의 정확도는 90.0%였다."
        right = "결과 · 시험 자료의 정확도는 72%였다."
        sources = [dict(id="G1", text="두 분야"), dict(id="G2", text="정확도는 99%였다.\n"+left),
                   dict(id="G3", text="둘째\n"+right)]
        request = dict(params=dict(sources=sources, question="분야 간 전용"),
                       inquiry=dict(kind="transfer", groups=groups, select_sentences=True))
        _, _, schema = chat_models.prompt_for(request)
        props = schema["properties"]["claims"]["items"]["properties"]
        self.assertNotIn("finding0", props)
        self.assertEqual(props["id1"]["enum"], ["B1"])
        row = dict(axis="결과", id0="A1", id1="B1", conclusion="과제별로 재검증이 필요함")
        data = dict(status="completed",claims=[row])
        claims = chat_models._validated(data, schema, request)
        self.assertEqual(claims[0]["columns"][1:3], [left, right])
        context = dict(retrieval="transfer", evidence_groups=groups, answer_plan="분석", select_sentences=True)
        view = inquiry.compose(sources, [], context, claims)
        self.assertEqual(view["presentation"]["rows"][0]["cells"][1:3], [left, right])
        with self.assertRaises(KeyError):
            inquiry.cited(dict(data,claims=[dict(row, id1="A1")]), request)
        with self.assertRaises(inquiry.claim_evidence.UnsupportedMeasurement):
            inquiry.cited(dict(data,claims=[dict(row, conclusion="정확도는 99%였다.")]), request)
        claims[0]["columns"][1] = "측정값이 보고됐다."
        claims[0]["text"] = inquiry._statement(claims[0]["columns"], groups)
        with self.assertRaises(ValueError):
            inquiry.compose(sources, [], context, claims)

    def test_year_and_named_system_questions_use_the_comparison_routes(self):
        self.assertEqual(inquiry.classify("2023년과 2024년의 AI4S 연구는 어떻게 달라졌지?"), "year")
        self.assertEqual(inquiry.classify("A의 System One과 B의 System Two는 무엇이 다르지?"), "contrast")
