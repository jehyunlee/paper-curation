"""Synthetic opportunity screening without a model, service, or corpus writes."""
from collections import defaultdict
from pathlib import Path
import unittest
from unittest.mock import patch

from kg import opportunities


QUESTION = "아직 충분히 연구되지 않았으면서 KIST가 잘할 수 있는 분야는 무엇일까?"
KIST = "Korea Institute of Science and Technology"
KAIST = "Korea Advanced Institute of Science and Technology"
LIMIT = "학습에 포함되지 않은 조건에서의 일반화 성능은 추가 검증이 필요하다."


class Corpus:
    root = Path("kg")

    def _review(self, node, terms, *, field, limit):
        assert field == "limitation"
        return node["caveat"], f"/papers/{node['slug']}/index.html"


class OpportunitiesTests(unittest.TestCase):
    def setUp(self):
        self.metadata = {}
        self.enterContext(patch.object(opportunities.research, "_metadata", return_value=self.metadata))
        self.nodes = {
            "k": dict(kind="institution", label=KIST, country="South Korea", ror_id="https://ror.org/05kzfa883"),
            "a": dict(kind="institution", label=KAIST, country="South Korea", ror_id="05apxxy63"),
        }
        self.adjacent = defaultdict(list)
        self.view = {"nodes": self.nodes, "adjacent": self.adjacent, "view_nodes": {"ion"}}
        self.paper("ion", "Ion transport by molecular dynamics", "k")
        self.paper("protein", "Protein multi-state evaluation", "a")
        for i in range(3):
            self.paper(f"chem{i}", "배터리 소재")
            self.paper(f"bio{i}", "단백질의 기능")

    def paper(self, key, title, org=None, *, work=None, provenance="scopus+pdf", caveat=LIMIT):
        self.nodes[key] = dict(kind="paper", label=title, work_id=work or key, slug=key, caveat=caveat)
        if org:
            edge = dict(source=key, target=org, relation="affiliated_with", provenance=[provenance])
            self.adjacent[key].append(edge)
            self.adjacent[org].append(edge)

    def run_query(self, question=QUESTION, context=None):
        return opportunities.retrieve(Corpus(), self.view, question, context or {})

    def test_kist_and_kaist_use_distinct_institutions_and_cited_caveats(self):
        for alias in ("KIST", "kist", "한국과학기술연구원", "한국과학기술연구원(KIST)", KIST,
                      "KAIST", "한국과학기술원", KAIST):
            with self.subTest(alias=alias):
                sources, citations, ctx = self.run_query(QUESTION.replace("KIST", alias))
                target = "protein" if alias in ("KAIST", "한국과학기술원", KAIST) else "ion"
                self.assertEqual(ctx["retrieval"], "opportunities")
                self.assertEqual([x["node_id"] for x in citations], [None, target])
                self.assertEqual(citations[1]["in_scope"], target == "ion")
                self.assertIn(LIMIT, sources[1]["text"])
                self.assertIn(LIMIT, ctx["direct_answer"])
                self.assertIn("검증할 가설", ctx["direct_answer"])
                self.assertIn("확인 방법", ctx["direct_answer"])
                self.assertIn("세계적으로", ctx["direct_answer"])
                row, = ctx["direct_presentation"]["rows"]
                self.assertEqual(row["cells"][2:], ["1 / 4편 (25.0%)", "1 / 8편", "1 / 1편"])
                self.assertEqual(row["refs"], ["G1", "G2"])
                self.assertTrue(all(cell in citations[0]["excerpt"] for cell in row["cells"]))

    def test_direct_evidence_cannot_transfer_between_records_or_institutions(self):
        self.adjacent["k"][0]["provenance"] = ["scopus-unconfirmed", "pdf.unmarked-multi", "pdf"]
        self.paper("other-version", "A separate account", "k", work="ion")
        self.paper("false", "Protein multi-state evaluation", "k", provenance="pdf.unmarked-multi")
        self.paper("noise", "Multi-state memory model", "k")
        self.paper("blog", "Lithium battery ionic transport", "k")
        self.metadata["blog"] = ("2025", "blog", "blogPost")
        _, citations, ctx = self.run_query()
        self.assertEqual(ctx["matched_count"], 2)
        self.assertEqual(ctx["work_count"], 10)
        self.assertEqual(len(citations), 1)
        self.assertNotIn("direct_presentation", ctx)
        self.assertNotIn("검증할 가설", ctx["direct_answer"])

    def test_no_unverified_or_missing_evidence(self):
        self.adjacent["k"][0]["provenance"] = ["scopus-unconfirmed"]
        for _ in range(2):
            _, citations, ctx = self.run_query()
            self.assertEqual(ctx["matched_count"], 0)
            self.assertIn("후보를 제시하지 않습니다", ctx["direct_answer"])
            self.assertEqual(len(citations), 1)
            self.nodes.pop("k", None)

    def test_foreign_acronym_ambiguous_legacy_and_conflicting_identity_are_not_evidence(self):
        self.nodes["k"] = dict(kind="institution", label="KIST")
        self.assertEqual(self.run_query()[2]["matched_count"], 0)
        self.nodes["k"]["country"] = "Japan"
        self.assertEqual(self.run_query()[2]["matched_count"], 0)
        self.nodes["k"] = dict(kind="institution", label=KIST)
        self.assertEqual(self.run_query()[2]["matched_count"], 1)
        self.nodes["ambiguous"] = dict(kind="institution", label=KIST)
        self.assertEqual(self.run_query()[2]["matched_count"], 0)
        self.nodes.pop("ambiguous")
        self.nodes["k"]["ror_id"] = "05apxxy63"
        self.assertEqual(self.run_query()[2]["matched_count"], 0)

    def test_matching_same_work_twice_never_inflates_a_count(self):
        self.paper("ion-copy", "배터리 이온 전도", "k", work="ion")
        _, _, ctx = self.run_query()
        self.assertEqual(ctx["work_count"], 8)
        self.assertEqual(ctx["direct_presentation"]["rows"][0]["cells"][2:], ["1 / 4편 (25.0%)", "1 / 8편", "1 / 1편"])
        self.paper("second", "Molecular dynamics for ion transport")
        _, _, ctx = self.run_query()
        self.assertEqual(ctx["opportunity_count"], 0)

    def test_review_is_required_and_a_perspective_is_marked_as_indirect(self):
        self.nodes["ion"]["caveat"] = ""
        self.assertEqual(self.run_query()[2]["opportunity_count"], 0)
        self.nodes["ion"].update(caveat=LIMIT, essence="이 논문은 perspective 논문이다.")
        self.assertIn("실제 수행 경험은 별도로 확인", self.run_query()[2]["direct_answer"])

    def test_other_named_institution_and_filtered_context(self):
        self.nodes["k"]["label"] = "Example University"
        self.nodes["k"]["ror_id"] = "00example"
        context = dict(filter_years=["2024"], filter_topics=["chem"], filter_label="#chem")
        _, _, ctx = self.run_query("2024년 Example University의 연구 공백을 찾아줘", context)
        self.assertIn("#chem", ctx["direct_answer"])
        self.assertIn("2024년", ctx["direct_answer"])
        self.assertEqual(ctx["institution"], "Example University")
        self.assertNotIn("direct_answer", context)

    def test_unspecified_scope_is_not_silently_widened(self):
        for question in ("아직 충분히 연구되지 않은 분야는?", "KIST 연구 현황은?", "KIST와 KAIST의 연구 공백을 비교해줘",
                         "KIST가 많이 연구한 분야는?", "KIST가 충분히 연구한 주제는?",
                         "KIST의 기후 변화 연구 공백은?", "KIST의 연구 공백을 10개 추천해줘",
                         "연구 공백을 제안하지 말고 KIST의 역량을 정리해줘", "2024년 KIST 연구 기회는?"):
            with self.subTest(question=question):
                self.assertIsNone(self.run_query(question))


if __name__ == "__main__":
    unittest.main()
