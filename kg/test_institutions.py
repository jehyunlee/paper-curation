"""Institution names can be identical across countries and across ROR records."""
import json
from pathlib import Path
import tempfile
import unittest

from kg import inquiry, research
from kg.build_knowledge_graph import browser_views
from kg.chat import ChatService
from kg.test_chat import FakeRuntime


NAME = "Northeastern University"
QUESTION = f"{NAME}의 연구 현황은?"


class InstitutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        kg = root / "kg"
        kg.mkdir()
        papers = root / "docs" / "papers"
        papers.mkdir(parents=True)
        nodes = [
            dict(id="us", kind="institution", label=NAME, country="United States",
                 institution_id=3089, ror_id="https://ror.org/04t5xt781"),
            dict(id="cn", kind="institution", label=NAME, country="China",
                 institution_id=7750, ror_id="https://ror.org/03awzbc87"),
            dict(id="parent", kind="institution_parent", label=NAME, country_hint="China"),
            dict(id="campus", kind="institution", label=NAME + " at Qinhuangdao", country="China"),
            dict(id="dept", kind="institution", label="Department"),
            dict(id="lab", kind="institution", label="Lab"),
            dict(id="x", kind="institution", label="Cycle A"),
            dict(id="y", kind="institution", label="Cycle B"),
        ]
        edges = [dict(source=a, target=b, relation="part_of") for a, b in
                 (("lab", "dept"), ("dept", "us"), ("campus", "parent"), ("x", "y"), ("y", "x"))]
        for key, org in [("boston", "lab"), ("shenyang", "cn"), ("branch", "campus"),
                         ("cycle", "x"), ("weak", "cn")]:
            nodes.append(dict(id=key, slug=key, kind="paper", label="Test " + key,
                              topics=["science"], date="2024"))
            edges.append(dict(source=key, target=org, relation="affiliated_with",
                              provenance=["scopus-unconfirmed" if key == "weak" else "pdf"]))
        graph = dict(nodes=nodes, edges=edges, metadata=dict(
            schema_version=1, generated_at="test", inputs={"paper_count": 5}, warnings=[]))
        catalog, _ = browser_views(graph)
        (kg / "catalog.json").write_text(json.dumps(catalog))
        (kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = ChatService(kg, papers, runtime=self.runtime)

    def test_ambiguous_questions_do_not_call_the_model(self):
        for question in (QUESTION, NAME + "의 2024년 연구 동향", NAME + " 기관 순위"):
            with self.subTest(question=question):
                result = self.service.answer({"question": question})
                self.assertEqual(result["status"], "insufficient-data")
                self.assertIn("ROR", result["context"]["plan_error"])
                self.assertIn("China", result["answer"])
                self.assertIn("United States", result["answer"])
                self.assertEqual(result["citations"], [])
        self.assertFalse(self.runtime.requests)

    def test_country_ror_or_selection_identifies_one_institution(self):
        for question, selection, slug in (
            ("미국 " + QUESTION, None, "boston"),
            ("중국 " + QUESTION, None, "shenyang"),
            (NAME + " (United States) 연구 동향", None, "boston"),
            (NAME + " ROR 03awzbc87 연구 동향", None, "shenyang"),
            ("https://ror.org/04t5xt781 연구 현황", None, "boston"),
            (QUESTION, "n1", "shenyang"),
            (QUESTION, "n2", "branch"),
        ):
            with self.subTest(question=question, selection=selection):
                sources, _, ctx = self.service.corpus.retrieve(question, [], {"selected_id": selection})
                self.assertEqual([s["title"] for s in sources[1:]], ["Test " + slug], ctx)

    def test_ranking_follows_all_parents_and_excludes_cycles_or_weak_evidence(self):
        view = self.service.corpus._view({})
        papers = [k for k, n in view["nodes"].items() if n["kind"] == "paper"]
        groups = inquiry._affiliations(view, papers)
        self.assertEqual(len(groups), 3)
        self.assertEqual(len({name for name, _ in groups}), 3)
        for label, keys in groups:
            self.assertIn(NAME, label)
            self.assertEqual(len(keys), 1)
            slug = view["nodes"][next(iter(keys))]["slug"]
            self.assertIn({"boston": "04t5xt781", "shenyang": "03awzbc87", "branch": "추정"}[slug], label)

    def test_same_country_distinct_rors_and_shared_ror_aliases(self):
        nodes = {
            key: dict(kind="institution", label=NAME, country="China", ror_id=ror)
            for key, ror in (("a", "03awzbc87"), ("b", "https://ror.org/03awzbc87"), ("c", "01abcde67"))
        }
        view = {"nodes": nodes}
        label, roots, *_ = research._intent(view, "중국 " + QUESTION, None)
        self.assertEqual(roots, [])
        self.assertIn("ROR", label)
        self.assertEqual(set(research._intent(view, QUESTION, "b")[1]), {"a", "b"})
        self.assertEqual(set(research._intent(view, "중국 " + QUESTION, "b")[1]), {"a", "b"})
