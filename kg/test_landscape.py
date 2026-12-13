"""Offline checks for default KG research landscape answers."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import answer_export, chat_models, landscape, landscape_report as report
from kg.build_knowledge_graph import browser_views
from kg.chat import ChatService
from kg.test_chat import FakeRuntime


QUESTION = "Neurips에서 발표된 AI for Science 연구들을 정리해줘. 어떤 흐름들이 있는지 묶고 세부 연구를 정리해봐."


class LandscapeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        kg = root / "kg"
        papers = root / "docs/papers"
        kg.mkdir()
        papers.mkdir(parents=True)
        (root / ".cache").mkdir()
        self.db = root / ".cache/bibliography.sqlite3"
        db = sqlite3.connect(self.db)
        db.execute("CREATE TABLE papers(slug, publication_date, journal_name, document_type)")
        nodes = [dict(id="org", kind="institution", label="Google"),
                 dict(id="else", kind="topic", topic="else", label="Unrelated")]

        def paper(key, name, venue="", first="", year=2025, doi="", summary=None, kind="conferencePaper"):
            nodes.append(dict(id=key, kind="paper", label=name, slug=key, topics=["neurips"], doi=doi))
            db.execute("INSERT INTO papers VALUES (?,?,?,?)", (key, str(year), venue, kind))
            folder = papers / key
            folder.mkdir()
            (folder / "text.md").write_text(first)
            if summary is not False:
                (folder / "review.md").write_text(
                    "private metadata\n## Essence\n"+(summary or name)+"\n## Achievement\n검증 결과를 보고함.\n"
                    "## Limitation\n재현 범위가 좁음.\n## Related Papers\n다른 물질 언급.")

        paper("ab", "Crystal design with proteins", "NeurIPS", doi="10.52/dup")
        paper("dup", "Crystal design", "NeurIPS Workshop", doi="https://doi.org/10.52/DUP")
        paper("bio", "Protein structure", first="Published as a paper at NIPS 2024")
        paper("weather", "Weather forecasts", first="NeurIPS 2025 Workshop on Forecasting")
        paper("tag", "Protein models", first="Introduction\n# References\nPublished at NeurIPS 2024")
        paper("pending", "Protein sequences", "NeurIPS", "Submitted to NeurIPS 2025")
        paper("pre", "Weather models", "NeurIPS", kind="preprint")
        paper("none", "Weather learning", "NeurIPS", summary=False)
        paper("other", "Language models", "NeurIPS", summary="에이전트 강화학습 방법.")
        paper("photo", "Physics-Inspired Image Editing", "NeurIPS")
        paper("journal", "Crystal design study", "Science", kind="journalArticle")
        paper("icml", "PDE solvers", "ICML")
        db.commit()
        db.close()
        edges = [dict(source="weather", target="org", relation="affiliated_with", provenance=["pdf"])]
        graph = {"nodes":nodes, "edges":edges, "metadata":{"schema_version":1, "generated_at":"test",
                 "warnings":[], "inputs":{"paper_count":len(nodes)-2}}}
        catalog, _ = browser_views(graph)
        (kg / "catalog.json").write_text(json.dumps(catalog))
        (kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = ChatService(kg, papers, runtime=self.runtime)

    def retrieve(self, question=QUESTION, scope=None):
        return self.service.corpus.retrieve(question, [], scope or {})

    def test_whole_corpus_reference_rejection_deduplication_and_exclusions(self):
        before = self.db.read_bytes()
        sources, refs, ctx = self.retrieve(scope={"mode":"topic","topic":"else"})
        self.assertEqual(ctx["retrieval"], "research-landscape")
        self.assertEqual(ctx["matched_count"], 3)
        self.assertEqual({s["title"] for s in sources[1:]},
                         {"Crystal design with proteins", "Protein structure", "Weather forecasts"})
        self.assertTrue(all(not r["in_scope"] for r in refs[1:]))
        self.assertEqual(ctx["screening"], {"candidates":12, "중복":1, "투고·심사":1, "리뷰 미확인":1,
                                            "발표 미확인":4, "분야 미확인":2})
        self.assertEqual(sum(g["count"] for g in ctx["groups"]),3)
        self.assertNotIn("private metadata", str(sources))
        self.assertNotIn("다른 물질", str(sources))
        self.assertEqual(before,self.db.read_bytes())

    def test_venue_year_track_subject_and_institution(self):
        for q, expected in [
            ("NIPS 2024 AI4S 동향", {"Protein structure"}),
            ("NeurIPS 2024~2025 워크숍 AI for Science 연구 정리", {"Crystal design","Weather forecasts"}),
            ("NeurIPS 2025 본회의 AI4S 동향", {"Crystal design with proteins"}),
            ("NeurIPS 결정 구조 연구 정리", {"Crystal design with proteins"}),
            ("ICML의 AI-for-Science 동향", {"PDE solvers"}),
            ("Science에서 AI for Science 연구 흐름", {"Crystal design study"}),
            ("Google의 NeurIPS AI4S 연구 동향", {"Weather forecasts"}),
        ]:
            with self.subTest(q=q):
                self.assertEqual({p["label"] for p in self.retrieve(q)[2]["corpus"]}, expected)
        self.assertIsNone(landscape.intent("Co-Scientist와 ScientistTwo의 관계는?"))
        self.assertEqual(self.retrieve("Google의 AI Scientist 연구 현황은?")[2]["retrieval"],"institution-survey")

    def test_year_comparison_does_not_expand_the_conference_corpus(self):
        sources,_,ctx=self.retrieve("NeurIPS 2024년 AI4S 동향")
        self.assertEqual(ctx["year_counts"],{"2024":1,"2025":2})
        self.assertEqual([p["year"] for p in ctx["corpus"]],["2024"])
        self.assertIn("2025년 2편",sources[0]["text"])
        self.assertNotIn("year_counts",self.retrieve("NeurIPS 2024년만 AI4S 동향")[2])

    def test_empty_does_not_call_model(self):
        r = self.service.answer({"question":"2022년 NeurIPS AI4S 동향"})
        self.assertEqual(r["status"],"insufficient-data")
        self.assertFalse(self.runtime.requests)

    def test_unspecified_venue_scans_all_science_and_language_retry_is_local(self):
        _, _, scope = self.retrieve("AI for Science 연구 정리해줘")
        self.assertEqual(scope["landscape_label"], "전체 KG")
        sources, _, _ = self.retrieve()
        request = dict(params={"question":QUESTION,"sources":sources},settings={"max_output_tokens":4096},
                       landscape=True,concise=False,provider="local",model="test")
        calls = []

        def generate(part,system,user,schema):
            src = part["params"]["sources"][1]
            calls.append(src["id"])
            text = "The study reports results." if len(calls)==2 else "결과를 보고함."
            return dict(status="completed",claims=[dict(source_id=src["id"],finding=text,analysis=text)],
                        synthesis=text)

        with patch.object(chat_models,"_local", generate):
            result = chat_models.execute(request)
        self.assertEqual(calls,["G2","G3","G3","G4"])
        self.assertEqual(result["status"],"completed")
        self.assertNotIn("study reports", str(result))

    def test_group_boundaries_representatives_and_concise_mode(self):
        rows = [dict(id=str(i), sub="A" if i<7 else "B", title=str(i), year=2025, track="본회의",
                     content=("First", "", "", "")) for i in range(8)]
        picks = landscape._representatives(rows, {}, {}, 5)
        self.assertEqual(len(picks), 5)
        self.assertEqual({p["sub"] for p in picks},{"A","B"})
        self.assertTrue(self.retrieve(QUESTION+" 짧게")[2]["concise"])
        sources, _, ctx = self.retrieve()
        request = dict(params={"question":QUESTION,"sources":sources},settings={},concise=False)
        parts = list(report.sections(request))
        self.assertEqual(len(parts),len(ctx["groups"]))
        for part in parts:
            self.assertEqual(len({s["group"] for s in part["params"]["sources"][1:]}),1)
            self.assertIn("검증", report.prompt(part)[1])

    def test_verified_report_graph_and_document(self):
        sources, refs, ctx = self.retrieve()
        claims = []
        for s in sources[1:]:
            row = dict(source_id=s["id"],finding="과제를 분석함.",analysis="결과를 검증함.")
            data = dict(status="completed",claims=[row],synthesis="접근법을 대조함.")
            claims.extend(report.cited(data,[sources[0],s])["claims"])
        self.runtime.response = {"status":"completed","data":{"claims":claims}}
        response = self.service.answer({"question":QUESTION})
        self.assertTrue(self.runtime.requests[0]["landscape"])
        view = response["presentation"]
        self.assertEqual(len(view["landscape"]["sections"]),3)
        self.assertEqual(len(view["rows"]),3)
        self.assertEqual(view["figures"][0]["kind"],"undirected")
        self.assertEqual(view["figures"][0]["edges"][0]["count"],1)
        self.assertEqual(sum(n["count"] for n in view["figures"][0]["nodes"]),3)
        for c in refs:
            self.assertIn("["+c["id"]+"]",response["answer"])
        work = self.db.parent
        answer_export.prepare(work,QUESTION,response,[])
        draft = json.loads((work/"draft.json").read_text())
        self.assertTrue({g["name"] for g in ctx["groups"]} <= {s["title"] for s in draft["sections"]})
        for bad in (claims[:-1], claims+[claims[0]], [dict(claims[0],quote="가짜"),*claims[1:]]):
            with self.assertRaises(ValueError):
                report.compose(sources,refs,ctx,bad)
        row = dict(source_id="G2",finding="성능을 91% 개선함.",analysis="검증함.")
        data = dict(status="completed",claims=[row],synthesis="")
        self.assertNotIn("91%",str(report.cited(data,sources)))
        with self.assertRaises(ValueError):
            report.cited(dict(data,claims=[dict(row,source_id="G93")]),sources)
