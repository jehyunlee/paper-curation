"""Offline regressions for query constraints, institution evidence and paper references."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kg import affiliations, inquiry, paper_refs, period
from kg import test_inquiry


class EvidenceTests(unittest.TestCase):
    def test_weak_source_is_not_a_veto_or_proof_on_its_own(self):
        for source in ("openalex", "llm.byline", "link:scopus", "scopus+pdf", "pdf.sole-author"):
            self.assertTrue(affiliations.confirmed({"provenance": ["scopus-unconfirmed", source]}))
        for source in (None, [], ["pdf.unmarked-multi"], ["scopus-unconfirmed"], ["untrusted"]):
            self.assertFalse(affiliations.confirmed({"provenance": source}))
        self.assertFalse(affiliations.confirmed({"provenance": ["pdf"]}, strict=True))

    def test_weak_links_do_not_inflate_country_and_work_counts(self):
        nodes = {p: dict(kind="paper", work_id=w) for p, w in zip("abc", "112")}
        nodes.update(i=dict(kind="institution"), ctry=dict(kind="country"))
        edges = [dict(source=p, target="i", relation="affiliated_with", provenance=[src])
                 for p, src in zip("abc", ["openalex", "pdf", "scopus-unconfirmed"])]
        edges.append(dict(source="i", target="ctry", relation="located_in"))
        counts = affiliations.paper_members(nodes, edges)
        self.assertEqual(counts["i"], {"1"})
        self.assertEqual(counts["ctry"], {"1"})

    def test_never_use_conflicting_doi_from_a_stale_source(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "text.md").write_text("DOI: 10.1111/example")
            (folder / "review.md").write_text("---\ntitle: Test\ndoi: 10.2222/other\n---\n")
            ref = paper_refs.bibliography(folder, {"label": "Test"}, {}, None)
            self.assertEqual(ref["url"], "")

    def test_range_and_discontinuous_years(self):
        self.assertEqual(period.explicit("2023년부터 2025년까지"), ["2023", "2024", "2025"])
        self.assertEqual(period.explicit("2023년과 2025년"), ["2023", "2025"])
        self.assertEqual(period.resolve("최근 2년", ["", "2025-10"], {}), ("2024", "2025"))
        self.assertEqual(period.resolve("최근 2년", [""], {}), ())

    def test_general_and_second_pass_preserve_year_scope(self):
        case = test_inquiry.InquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        for plan in (None, {"queries": ["단백질 구조"]}):
            sources, refs, context = case.service.corpus.retrieve("2024년 단백질", [], {}, plan=plan)
            self.assertEqual(context["paper_count"], 1)
            self.assertIn("2024년", sources[0]["text"])
            self.assertEqual([r["label"] for r in refs if r["kind"] == "paper"], ["단백질 구조 예측 검증"])
        with patch("kg.research._metadata", return_value={"b": ("2019-01", "", "")}):
            _, refs, _ = case.search("2019년 단백질")
            self.assertEqual([r["date"] for r in refs if r["kind"] == "paper"], ["2019-01"])
        result = case.service.answer({"question": "2017년 단백질"})
        self.assertEqual(result["status"], "insufficient-data")
        self.assertFalse(case.runtime.calls)

    def test_track_and_year_applied_together(self):
        case = test_inquiry.InquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        records = {"a": ("2023", "NeurIPS", "conferencePaper"),
                   "b": ("2024", "NeurIPS", "conferencePaper"),
                   "c": ("2024", "NeurIPS Workshop", "conferencePaper")}
        with patch("kg.research._metadata", return_value=records):
            for track, expected in (("본회의", "검증"), ("워크숍", "개선"), ("워크숍 제외", "검증")):
                _, refs, ctx = case.search(f"2024년 NeurIPS {track} 단백질 분야에서 가장 활발한 기관은?")
                self.assertEqual(ctx["matched_count"], 1)
                self.assertIn(expected, refs[1]["label"])

    def test_doi_and_size_are_not_year_filters(self):
        self.assertEqual(period.explicit("DOI 10.2023/good 논문 2000자 요약"), [])
        self.assertNotEqual(inquiry.classify("단백질 분야에서 연구 동향을 2000자로 알려줘"), "year")

    def test_first_year_of_range_may_be_empty_and_single_year_is_exact(self):
        case = test_inquiry.InquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        _, refs, ctx = case.search("2022~2024년 단백질 연구 동향")
        self.assertEqual(ctx["year_counts"], {"2022": 0, "2023": 1, "2024": 1})
        self.assertCountEqual([r["date"] for r in refs[1:]], ["2023", "2024"])
        _, refs, ctx = case.search("Example Lab의 2024년 단백질 연구 동향")
        self.assertEqual(ctx["filter_years"], ["2024"])
        self.assertEqual([r["date"] for r in refs[1:]], ["2024"])

    def test_country_ranking_uses_location(self):
        case = test_inquiry.InquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        for node in case.service.corpus._view({})["nodes"].values():
            if node["kind"] == "institution":
                node["country"] = "South Korea" if node["label"] == "Example Lab" else "China"
        _, _, ctx = case.search("한국 단백질 분야에서 가장 활발한 기관은?")
        self.assertEqual(ctx["filter_countries"], ["South Korea"])
        self.assertEqual(ctx["ranking"], [["1", "Example Lab", "3"]])
        self.assertEqual(case.search("단백질 분야에서 가장 활발한 한국 기관은?")[2]["ranking"], ctx["ranking"])

    def test_multiple_venues_are_a_union(self):
        case = test_inquiry.InquiryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        records = {"a": ("2024", "ICML", "conferencePaper"), "b": ("2024", "NeurIPS", "conferencePaper")}
        with patch("kg.research._metadata", return_value=records):
            _, refs, ctx = case.search("2024년 NeurIPS와 ICML 본회의 기관 순위")
            self.assertEqual(ctx["ranking"], [["1", "Example Lab", "2"]])
