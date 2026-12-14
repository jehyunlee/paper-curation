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
