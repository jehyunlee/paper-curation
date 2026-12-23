"""Offline checks for default KG research landscape answers."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import answer_export, chat_files, chat_models, chat_topics, insights, landscape, landscape_report as report
from kg.build_knowledge_graph import browser_views
from kg.chat import ChatService
from kg.test_chat import FakeRuntime


QUESTION = "Neurips에서 발표된 AI for Science 연구들을 정리해줘. 어떤 흐름들이 있는지 묶고 세부 연구를 정리해봐."


def structured_synthesis(ids, subject="연구 과제"):
    refs = list(ids)
    return dict(
        description=dict(text=f"자료를 분석해 {subject}의 예측과 검증에 활용함.", refs=refs),
        branches=[dict(text="자료 기반 예측", note="관측 특징 학습", refs=refs)],
        outline=dict(
            overview=dict(text="자료 기반 예측과 비교 평가가 주요 방향으로 나타남.", refs=refs),
            motivation=dict(text="관측 범위와 복잡한 변화가 직접 분석을 어렵게 함.", refs=refs),
            approach=dict(text="입력 자료의 구조를 학습해 상태를 추정함.", refs=refs),
            result=dict(text="검증 자료에서 예측 결과를 비교함.", refs=refs),
            limit=dict(text="검증 범위가 제한되어 다른 조건의 일반화는 불확실함.", refs=refs),
        ),
    )


def lead_notes(schema=None, sources=()):
    """The representative-paper notes a detail reply carries when the request asks for them."""
    if schema is not None:
        ids = list(schema["properties"].get("leads", {}).get("properties", {}))
    else:
        ids = [source["id"] for source in sources if source.get("lead")]
    notes = {sid: dict(contribution="관측 자료로 예측 오차를 줄이는 방법을 확인함.",
                       originality="물리 제약과 학습 모델을 결합한 설계를 제안함.") for sid in ids}
    return {"leads": notes} if notes else {}


class LandscapeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.error_log = root / "logs/triage.jsonl"
        self.enterContext(patch.object(chat_models, "TRIAGE_ERROR_LOG", self.error_log))
        self.enterContext(patch.object(chat_models, "GENERATION_ERROR_LOG", root / "logs/generation.jsonl"))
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
            if key in {"ab", "dup"}:
                nodes[-1]["work_id"] = "work:ab"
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

    def test_review_path_checks_each_directory_and_file_after_warmup(self):
        corpus = self.service.corpus
        node = {"slug": "ab"}
        path, _ = corpus._review_path(node)
        self.assertEqual(path, corpus.papers_root / "ab/review.md")
        path.rename(path.with_suffix(".old"))
        path.symlink_to(corpus.papers_root / "bio/review.md")
        self.assertEqual(corpus._review_path(node), (None, None))
        path.parent.rename(corpus.root / "outside")
        path.parent.symlink_to(corpus.root / "outside", target_is_directory=True)
        self.assertEqual(corpus._review_path(node), (None, None))

    def test_public_sections_keep_private_boundaries_and_exclude_links(self):
        for heading in ("### 개인 의견", "1. **내 생각**", "이 자료의 참고 문헌:", "관련 논문",
                        "Internal_Only", "Research NOTES", "**private**", "### Data Artifacts"):
            raw = ("## Essence\n메모리 사용량을 측정했다.\n"
                   "연구 정보 user.1@site.ac.kr\n/Users/myname/note\nhttps://example.org\n"
                   "별도의 [자료](file)\n" + heading + "\n공개할 수 없는 내용.\n## How\n연구 절차.")
            self.assertEqual(landscape._sections(raw), ("메모리 사용량을 측정했다.", "", "연구 절차.", "", ""), heading)

    def test_classification_keeps_missing_summary_fallback(self):
        self.assertIsNone(landscape._classify("A paper", ("Overview", "Protein", "Protein", "")))
        self.assertIsNotNone(landscape._classify("A paper", ("", "Protein", "Protein", "")))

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
                        synthesis=structured_synthesis([src["id"]]), **lead_notes(schema))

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
            data = dict(status="completed",claims=[row],synthesis=structured_synthesis([s["id"]]),
                        **lead_notes(sources=[s]))
            claims.extend(report.cited(data,[sources[0],s])["claims"])
        self.runtime.response = {"status":"completed","data":{"claims":claims}}
        response = self.service.answer({"question":QUESTION})
        self.assertTrue(self.runtime.requests[0]["landscape"])
        view = response["presentation"]
        self.assertEqual(len(view["landscape"]["sections"]),3)
        self.assertIn(sources[0]["text"], view["landscape"]["scope"])
        for section in view["landscape"]["sections"]:
            self.assertTrue(section["description"])
            self.assertEqual(set(section["outline"]), set(report._OUTLINE_FIELDS))
            self.assertTrue(1 <= len(section["branches"]) <= 3)
            self.assertEqual(section["example"]["ref"], section["representative"])
            self.assertCountEqual([paper["ref"] for paper in section["analysis"]], section["refs"])
            self.assertEqual(section["body"].count("**대표 논문 · "), 1)
            self.assertNotIn("**분석 논문 · ", section["body"])
        self.assertEqual(len(view["rows"]),3)
        self.assertEqual(view["columns"], ["연구 흐름", "논문 수와 비중", "세부 과제", "설명"])
        for group, row in zip(ctx["groups"], view["rows"]):
            expected = " · ".join(f"{key} {count}편" for key, count in group["subtopics"].items())
            self.assertEqual(row["cells"][2], expected)
            self.assertTrue(all(row["cells"]))
        self.assertEqual(view["figures"][0]["kind"],"mindmap")
        self.assertEqual(view["figures"][0]["edges"][0]["count"],1)
        self.assertEqual(sum(n["count"] for n in view["figures"][0]["nodes"]),3)
        for c in refs:
            self.assertIn("["+c["id"]+"]",response["answer"])
        work = self.db.parent
        answer_export.prepare(work,QUESTION,response,[])
        draft = json.loads((work/"draft.json").read_text())
        self.assertEqual([section["title"] for section in draft["sections"]], ["연구 흐름", "방법론별 상세"])
        self.assertEqual([sub["title"] for sub in draft["sections"][1]["subsections"]],
                         [group["name"] for group in ctx["groups"]])
        for bad in (claims[:-1], claims+[claims[0]], [dict(claims[0],quote="가짜"),*claims[1:]]):
            with self.assertRaises(ValueError):
                report.compose(sources,refs,ctx,bad)
        row = dict(source_id="G2",finding="성능을 91% 개선함.",analysis="검증함.")
        data = dict(status="completed",claims=[row],synthesis=structured_synthesis(["G2"]),
                    **lead_notes(sources=sources[:2]))
        self.assertNotIn("91%",str(report.cited(data,sources[:2])))
        row = dict(source_id="G2",finding="결정 설계 기법 제안.",analysis="검증 결과 보고. 오차를 37% 줄임.")
        kept = report.cited(dict(data,claims=[row],synthesis=structured_synthesis(["G2"])),sources[:2])["claims"][0]
        self.assertIn("결정 설계 기법 제안",kept["text"])
        self.assertIn("검증 결과 보고",kept["text"])
        self.assertNotIn("37%",kept["text"])
        self.assertEqual(kept["flow_outline"]["description"]["text"], "자료를 분석해 연구 과제의 예측과 검증에 활용함.")
        self.assertNotIn("synthesis", kept)
        with self.assertRaisesRegex(ValueError,"incomplete"):
            report.cited(data,sources)
        with self.assertRaises(ValueError):
            report.cited(dict(data,claims=[dict(row,source_id="G93")]),sources)

    def test_structured_landscape_for_a_second_topic_and_source_checked_fields(self):
        scope = dict(id="G1", title="연구 범위", text="해양 열파 연구 자료.")
        ids = ["G2", "G3"]
        papers = [dict(id=sid, title=f"해양 열파 예측 연구 {i+1}", text=(
                       "해양 관측 자료의 수온 변화를 예측함. 기준 기간과 비교해 검증함."),
                   group="해양 열파 예측", sub="해양 관측", year="2025", venue="소장 자료",
                   track="소장 자료") for i, sid in enumerate(ids)]
        request = dict(params={"question":"해양 열파 예측 연구 흐름", "sources":[scope, *papers]},
                       settings={"max_output_tokens":4096}, concise=False, axis="question")
        system, user, schema = report.prompt(request)
        synth_schema = schema["properties"]["synthesis"]["properties"]
        self.assertEqual(set(synth_schema), {"description", "branches", "outline"})
        self.assertEqual(set(synth_schema["outline"]["properties"]), set(report._OUTLINE_FIELDS))
        self.assertIn("과제→수행(action)→목적", user)
        self.assertIn("overview와 motivation을 같은 말로 반복하지", user)
        self.assertNotIn("HIGH-LEVEL aggregate", system)
        empty_outline = {field:dict(text="", refs=[]) for field in report._OUTLINE_FIELDS}
        insufficient = dict(
            status="insufficient-data", claims=[],
            synthesis=dict(description=dict(text="", refs=[]), branches=[], outline=empty_outline),
        )
        self.assertEqual(report.cited(insufficient, [scope, *papers]),
                         {"status":"insufficient-data", "claims":[]})

        bio = dict(papers[0], title="Protein design benchmark")
        bio_request = dict(request, params={**request["params"], "sources":[scope, bio]})
        bio_system, _, _ = report.prompt(bio_request)
        self.assertIn("HIGH-LEVEL aggregate benchmark interpretation only", bio_system)
        self.assertIn("프로토콜", bio_system)
        sensitive_source = dict(bio, id="G2", text="정확도 91%를 확인함. 단백질 설계 절차를 기술함.")
        sensitive_data = dict(
            status="completed", synthesis=structured_synthesis(["G2"], "생물학적 평가"),
            claims=[dict(source_id="G2", finding="정확도 99%를 달성함.",
                         analysis="구체적인 서열 설계 절차를 설명함.")],
        )
        safe_claim = report.cited(sensitive_data, [scope, sensitive_source])["claims"][0]
        self.assertEqual(safe_claim["text"], "구체 결과를 근거에서 확인하기 어려움.")
        self.assertNotIn("서열 설계 절차", safe_claim["text"])

        data = dict(status="completed", synthesis=structured_synthesis(ids, "해양 열파"), claims=[
            dict(source_id=sid, finding="해양 수온 변화를 예측함.", analysis="검증 자료와 결과를 비교함.")
            for sid in ids])
        claims = []
        for paper, subject in zip(papers, ("해양 열파", "매우 긴 해양 열파의 장기적 공간 분포")):
            batch_data = dict(status="completed", synthesis=structured_synthesis([paper["id"]], subject),
                              claims=[next(row for row in data["claims"] if row["source_id"] == paper["id"])])
            claims.extend(report.cited(batch_data, [scope, paper])["claims"])
        self.assertFalse(report.needs_korean(claims))
        non_korean = [dict(claims[0], flow_outline=dict(claims[0]["flow_outline"]))]
        non_korean[0]["flow_outline"]["outline"] = dict(claims[0]["flow_outline"]["outline"])
        non_korean[0]["flow_outline"]["outline"]["overview"] = dict(
            claims[0]["flow_outline"]["outline"]["overview"], text="English-only overview"
        )
        self.assertTrue(report.needs_korean(non_korean))
        context = dict(
            groups=[dict(name="해양 열파 예측", count=2, refs=ids, all_refs=ids,
                         subtopics={"해양 관측":2}, tracks={"소장 자료":2}, question="해양 열파")],
            matched_count=2, landscape_label="해양 열파", map_root="해양 열파 예측", axis="question",
            concise=False, corpus=[dict(year="2025", group="해양 열파 예측", secondary=[], sub="해양 관측")
                                   for _ in ids])
        citations = [dict(id="G1", kind="scope"), *[dict(id=sid, kind="paper") for sid in ids]]
        result = report.compose([scope, *papers], citations, context, claims)
        section = result["presentation"]["landscape"]["sections"][0]
        self.assertEqual(result["presentation"]["columns"], ["연구 흐름", "논문 수와 비중", "세부 과제", "설명"])
        self.assertEqual(result["presentation"]["rows"][0]["cells"][2], "해양 관측 2편")
        self.assertEqual(section["title"], "해양 열파 예측")
        self.assertEqual(section["refs"], ids)
        self.assertEqual(section["all_refs"], ids)
        self.assertEqual(section["description"], "자료를 분석해 해양 열파의 예측과 검증에 활용함.")
        self.assertNotIn("장기적 공간 분포", section["description"])
        self.assertEqual(section["example"]["ref"], section["representative"])
        self.assertCountEqual([paper["ref"] for paper in section["analysis"]], ids)
        self.assertEqual(result["answer"].count("**대표 논문 · "), 1)
        self.assertNotIn("해양 열파 예측 연구 2", result["answer"])
        self.assertEqual(set(section["outline"]), set(report._OUTLINE_FIELDS))
        self.assertTrue(all(item["refs"] for entries in section["outline"].values() for item in entries))

        numeric = dict(status="completed", claims=data["claims"], synthesis=structured_synthesis(ids, "해양 열파"))
        numeric["synthesis"]["outline"]["result"] = dict(text="정확도를 92%로 확인함.", refs=["G2"])
        papers[0]["text"] = "정확도 91%를 확인함. 해양 관측 자료의 수온 변화를 예측함."
        checked = report.cited(numeric, [scope, *papers])["claims"][0]["flow_outline"]["outline"]["result"]
        self.assertEqual(checked, {"text":"미확인", "refs":[]})
        numeric["synthesis"]["description"]["refs"] = ["G999"]
        with self.assertRaisesRegex(ValueError, "reference"):
            report.cited(numeric, [scope, *papers])

    def test_empty_technique_is_not_an_uncited_branch(self):
        sources, citations, context = self.retrieve()
        claims = []
        for paper in sources[1:]:
            sid = paper["id"]
            synthesis = structured_synthesis([sid])
            branch = synthesis["branches"][0]
            branch.update(note="미확인.", refs=[sid, sid])
            synthesis["outline"]["limit"] = dict(text=" 미확인. ", refs=[])
            reply = dict(status="completed", synthesis=synthesis, claims=[
                dict(source_id=sid, finding="관측 자료 비교.", analysis="검증 결과 확인.")],
                **lead_notes(sources=[paper]))
            batch = [sources[0], paper]
            claim, = report.cited(reply, batch)["claims"]
            flow = claim["flow_outline"]
            self.assertEqual(flow["branches"][0]["refs"], [sid])
            self.assertEqual(flow["branches"][0]["note"], "")
            self.assertEqual(flow["outline"]["limit"], dict(text="미확인", refs=[]))

            branch["refs"] = ["G999"]
            with self.assertRaisesRegex(ValueError, "unrecognized synthesis reference"):
                report.cited(reply, batch)
            synthesis["branches"] = []
            claims.extend(report.cited(reply, batch)["claims"])
        result = report.compose(sources, citations, context, claims)
        sections = result["presentation"]["landscape"]["sections"]
        self.assertTrue(sections)
        for section in sections:
            self.assertEqual(section["branches"], [])
            self.assertTrue(section["outline"]["result"][0]["refs"])
            self.assertEqual(section["outline"]["limit"], [dict(text="미확인", refs=[])])
            self.assertNotIn("**세부 접근**", section["body"])
            self.assertNotIn("갈래", section["body"])
        self.assertEqual({c["source_id"] for c in claims}, {s["id"] for s in sources[1:]})

    def test_representative_contribution_and_originality_are_grounded_and_shown(self):
        scope = dict(id="G1", title="연구 범위", text="")
        lead = dict(id="G2", title="Staged Search", text="후보 공간을 단계별로 좁힘. 오차를 12% 줄임.",
                    group="탐색", sub="예측", year="2026", venue="NeurIPS", track="본회의", lead=True,
                    originality="가지치기와 불확실성 추정을 처음 결합한 점이 독창적임.")
        other = dict(lead, id="G3", title="Other", lead=False, originality="")
        batch = [scope, lead, other]
        system, user, schema = report.prompt(dict(params={"question": "탐색 동향", "sources": batch},
                                                  settings={}, concise=False, axis="method"))
        self.assertEqual(list(schema["properties"]["leads"]["properties"]), ["G2"])
        self.assertIn("source_id=G2 (대표 논문)", user)
        self.assertIn("독창성 근거: 가지치기와", user)
        self.assertNotIn("source_id=G3 (대표 논문)", user)
        self.assertIn("contribution", user)
        reply = dict(status="completed", synthesis=structured_synthesis(["G2", "G3"]), claims=[
            dict(source_id=sid, finding="후보를 좁힘.", analysis="오차를 줄임.") for sid in ("G2", "G3")],
            leads={"G2": dict(contribution="이 배치의 문제인 후보 폭증을 줄여 오차를 12% 낮춤. 성능을 40% 높임.",
                               originality="가지치기와 불확실성 추정을 처음 결합함. 세계 최고 수준의 설계임.")})
        claims = report.cited(reply, batch)["claims"]
        # Numbers, superlatives and batch references the evidence does not carry are dropped by sentence.
        self.assertEqual(claims[0]["contribution"], "문제인 후보 폭증을 줄여 오차를 12% 낮춤.")
        self.assertEqual(claims[0]["originality"], "가지치기와 불확실성 추정을 처음 결합함.")
        self.assertNotIn("contribution", claims[1])
        for broken in ({}, {"G3": dict(contribution="a", originality="b")},
                       {"G2": dict(contribution="a")}):
            with self.subTest(leads=broken), self.assertRaises(report.DetailValidationError) as caught:
                report.cited({**reply, "leads": broken}, batch)
            self.assertEqual(caught.exception.reason, "lead_structure")
        unconfirmed = report.cited({**reply, "leads": {"G2": dict(contribution="미확인", originality="미확인")}}, batch)
        self.assertEqual((unconfirmed["claims"][0]["contribution"], unconfirmed["claims"][0]["originality"]), ("", ""))

        context = dict(groups=[dict(name="탐색", count=2, refs=["G2", "G3"], all_refs=["G2", "G3"], subtopics={"예측": 2},
                                    tracks={"본회의": 2}, question="탐색")],
                       matched_count=2, landscape_label="탐색", map_root="탐색", axis="method", concise=False,
                       corpus=[dict(year="2026", group="탐색", secondary=[], sub="예측") for _ in range(2)])
        citations = [dict(id="G1", kind="scope"), dict(id="G2", kind="paper"), dict(id="G3", kind="paper")]
        result = report.compose(batch, citations, context, claims)
        section = result["presentation"]["landscape"]["sections"][0]
        self.assertEqual(section["example"]["contribution"], claims[0]["contribution"])
        self.assertEqual(section["example"]["originality"], claims[0]["originality"])
        self.assertIn("> **대표 논문 · Staged Search**\n> (기여점) 문제인", section["body"])
        self.assertIn("\n> (독창성) 가지치기와", section["body"])
        self.assertIn("**세부 접근**", section["body"])
        excerpt = next(c["excerpt"] for c in result["citations"] if c["id"] == "G2")
        self.assertIn("독창성 근거: 가지치기와", excerpt)
        self.assertNotIn("독창성 근거", next(c["excerpt"] for c in result["citations"] if c["id"] == "G3"))

    def test_prompts_and_report_never_name_batches_or_branches(self):
        scope = dict(id="G1", title="연구 범위", text="")
        papers = [dict(id=sid, title=sid, text="로프 경로 배치를 최적화함.", group="탐색", sub="예측", year="2026",
                       venue="NeurIPS", track="본회의") for sid in ("G2", "G3")]
        system, user, _ = report.prompt(dict(params={"question": "동향", "sources": [scope, *papers]},
                                             settings={}, concise=False, axis="method"))
        instructions = user.split("\nsource_id=")[0]
        # The only mention of the words is the rule that forbids them.
        self.assertEqual(instructions.count("배치"), 1)
        self.assertEqual(instructions.count("갈래"), 1)
        self.assertNotIn("갈래", system)
        synthesis = structured_synthesis(["G2", "G3"])
        synthesis["outline"]["overview"] = dict(text="이 배치의 방법론은 세 갈래로 나눼.", refs=["G2"])
        synthesis["outline"]["approach"] = dict(text="이 배치에서는 로프 경로 배치를 최적화함.", refs=["G3"])
        reply = dict(status="completed", synthesis=synthesis, claims=[
            dict(source_id=sid, finding="이번 배치 논문들은 경로를 비교함.", analysis="결과를 확인함.")
            for sid in ("G2", "G3")])
        claims = report.cited(reply, [scope, *papers])["claims"]
        outline = claims[0]["flow_outline"]["outline"]
        self.assertEqual(outline["overview"]["text"], "방법론은 세 범주로 나눼.")
        self.assertEqual(outline["approach"]["text"], "로프 경로 배치를 최적화함.")
        self.assertEqual(claims[0]["text"], "경로를 비교함. 결과를 확인함.")
        for message in report.TRIAGE_REASONS.values():
            self.assertNotIn("배치", message)
        self.assertNotIn("배치", str(report.TriageValidationError("coverage", ["G2"])))

    def test_absent_field_does_not_hide_grounded_evidence_from_another_batch(self):
        first = structured_synthesis(["G2"])
        first["outline"]["result"] = dict(text="미확인", refs=[])
        second = structured_synthesis(["G3"])
        merged = report._merge_syntheses([first, second])
        self.assertEqual(merged["outline"]["result"], [second["outline"]["result"]])

    def test_source_ids_in_prose_drop_only_those_sentences(self):
        scope = dict(id="G1", title="연구 범위", text="")
        papers = [dict(id=sid, title=f"효율화 연구 {sid}", text="정확도 91%를 확인함. 계산 비용을 줄임.",
                       group="효율화", sub="예측", year="2026", venue="NeurIPS", track="본회의")
                  for sid in ("G2", "G3")]
        batch = [scope, *papers]
        system, _, _ = report.prompt(dict(params={"question": "효율화 동향", "sources": batch},
                                          settings={}, concise=False, axis="method"))
        self.assertIn("G 번호", system)
        synthesis = structured_synthesis(["G2", "G3"])
        outline = synthesis["outline"]
        # Claude contrasted papers with their IDs as subjects; one such sentence used to reject the batch.
        outline["approach"] = dict(text="공통적으로 기준 모델과 비교한다. 차이는 G2가 구조를 단순화하고 G3은 증류한다는 점이다.",
                                   refs=["G2", "G3"])
        outline["result"] = dict(text="G2는 정확도 91%를 보고한다. [G3] 계산 비용을 줄였다.", refs=["G2", "G3"])
        outline["limit"] = dict(text="검증 범위가 특정 조건에 한정된다.", refs=[])
        synthesis["branches"][0]["note"] = "G2의 구조 단순화."
        reply = dict(status="completed", synthesis=synthesis, claims=[
            dict(source_id="G2", finding="구조를 단순화함. G2는 정확도 91%를 보고함.", analysis="계산 비용을 줄임…"),
            dict(source_id="G3", finding="[G3] 증류 기법을 제안함.", analysis="")])
        claims = report.cited(reply, batch)["claims"]
        flow = claims[0]["flow_outline"]
        self.assertEqual(flow["outline"]["approach"], dict(text="공통적으로 기준 모델과 비교함.", refs=["G2", "G3"]))
        self.assertEqual(flow["outline"]["result"], dict(text="미확인", refs=[]))
        self.assertEqual(flow["outline"]["limit"], dict(text="미확인", refs=[]))
        self.assertEqual(flow["branches"][0]["note"], "")
        self.assertEqual(flow["description"]["refs"], ["G2", "G3"])
        self.assertEqual([claim["text"] for claim in claims], ["구조를 단순화함.", "구체 결과를 확인할 근거가 부족함."])
        self.assertFalse(report.needs_korean(claims))

        for change, reason in (
                (lambda data: data.update(claims=data["claims"][:1]), "batch_incomplete"),
                (lambda data: data["synthesis"]["outline"]["overview"].update(refs=["G999"]), "synthesis_reference"),
                (lambda data: data["synthesis"].update(
                    description=dict(text="G2와 G3은 효율을 높인다.", refs=["G2"]), branches=[],
                    outline={field: dict(text="G2는 비용을 줄인다.", refs=["G2"]) for field in report._OUTLINE_FIELDS}),
                 "synthesis_ungrounded")):
            with self.subTest(reason=reason):
                broken = json.loads(json.dumps(reply))
                change(broken)
                with self.assertRaises(report.DetailValidationError) as caught:
                    report.cited(broken, batch)
                self.assertEqual(caught.exception.reason, reason)

    LIST_PAGE = ("<dl><dt>Knowledge Discovery</dt><dd>분야 데이터로 예측·생성·해석을 해서 과학적 지식을 내놓는 모델.</dd></dl>"
                 "<h2>바이오 Bio 3편</h2><h3>Knowledge Discovery 2편</h3><h4>계산 2편</h4>"
                 "<a href='http://localhost:8000/papers/a%62/index.html?topic=x'>Crystal design with proteins</a>"
                 "<a href='https://openreview.net/forum?id=1'>원문</a>"
                 "<a href='/papers/renamed/index.html'>Protein structure</a>"
                 "<a href='/papers/gone/index.html'>Missing paper</a>"
                 "<h3>Agent System 1편</h3><a href='/papers/weather/index.html'>Weather forecasts</a>")

    def test_attached_list_defines_population_and_method_axis(self):
        record = chat_files._extract("list.html", self.LIST_PAGE.encode())
        self.assertEqual(record["outline"][0]["path"], ["바이오 Bio 3편", "Knowledge Discovery 2편", "계산 2편"])
        question = "첫부한 페이지의 분류에서 Knowledge Discovery 연구 동향을 방법론 중심으로 정리해줘."
        sources, refs, ctx = self.service.corpus.retrieve(question, [], {}, specialized=False, files=[record])
        self.assertEqual(ctx["retrieval"], "research-landscape")
        self.assertEqual(ctx["axis"], "method")
        # Percent-encoded slugs and title-only matches are resolved; other categories stay out.
        self.assertEqual({p["label"] for p in ctx["corpus"]}, {"Crystal design with proteins", "Protein structure"})
        scope = sources[0]["text"]
        self.assertIn("'Knowledge Discovery'(으)로 분류한 논문 3편", scope)
        self.assertIn("1편은 KG에서 찾지 못함", scope)
        self.assertIn("과학적 지식을 내놓는 모델", scope)
        self.assertIn("주된 방법론", scope)
        self.assertTrue(all(s["id"].startswith("G") for s in sources))
        self.assertEqual(len(refs), 3)
        self.assertLessEqual({g["name"] for g in ctx["groups"]}, {*landscape.METHODS, "기타 방법"})
        # A question that names no heading of the page keeps the ordinary attachment answer.
        self.assertIsNone(landscape.listed(self.service.corpus, self.service.corpus._view({}), "Agent 연구 동향",
                                           {}, [record]))
        _, _, ctx = self.service.corpus.retrieve("Knowledge Discovery 분야별 동향 정리", [], {}, specialized=False,
                                                 files=[record])
        self.assertEqual(ctx["axis"], "domain")
        for label, text, expected in [("실험", "실험 결과 중심 정리", False), ("실험", "실험 연구만 정리", True),
                                      ("바이오 Bio", "바이오 분야 동향", True), ("바이오 Bio", "biology 동향", False),
                                      ("Knowledge Discovery", "knowledge discovery로 분류된", True),
                                      ("AI Scientist", "ai scientists 동향", True), ("AI Scientist", "ai scientistic", False)]:
            self.assertEqual(landscape._named(label, text), expected, (label, text))

    def test_attached_list_answer_uses_reviews_not_page_text(self):
        meta = self.service.files.upload("list.html", __import__("base64").b64encode(self.LIST_PAGE.encode()).decode())
        question = "첫부 페이지에서 Knowledge Discovery로 분류된 논문의 동향을 상세히 정리해. 방법론, 새로운 시도와 결과 중심."
        record = self.service.files.get([meta["id"]])[0]
        sources, _, _ = self.service.corpus.retrieve(question, [], {}, specialized=False, files=[record])
        claims = []
        for s in sources[1:]:
            data = dict(status="completed", synthesis=structured_synthesis([s["id"]]),
                        claims=[dict(source_id=s["id"], finding="기법 분석.", analysis="결과 검증.")],
                        **lead_notes(sources=[s]))
            claims.extend(report.cited(data, [sources[0], s])["claims"])
        self.runtime.response = {"status": "completed", "data": {"claims": claims}}
        response = self.service.answer({"question": question, "attachments": [meta["id"]]})
        self.assertEqual(response["status"], "completed")
        self.assertIn("주된 방법론", response["answer"])
        self.assertEqual(response["presentation"]["figures"][0]["title"], "방법론별 분포와 대표 논문")
        request = self.runtime.requests[0]
        self.assertTrue(request["landscape"])
        self.assertEqual(request["axis"], "method")
        self.assertEqual([s["id"] for s in request["sources"]], ["G1", "G2", "G3"])
        self.assertNotIn("Weather", str(request["sources"]))
        system, user, _ = report.prompt(dict(request, params=dict(question=question, sources=request["sources"]),
                                             settings={}, concise=False))
        self.assertIn("기법의 고유 이름과 표준 약어", user)
        self.assertIn("같은 수치와 맥락", user)

    def test_method_families_and_review_budget(self):
        content = ("", "", "", "")
        self.assertEqual(landscape._method("Score-based diffusion for crystals", content)[0], "생성 모델 기반 설계")
        self.assertEqual(landscape._method("A benchmark of neural operators", content)[0], "물리 법칙과 대칭 반영 학습")
        self.assertEqual(landscape._method("A benchmark for protein folding", content)[0], "데이터셋·벤치마크와 검증 체계")
        self.assertEqual(landscape._method("Protein language models for binding", content)[0], "파운데이션 모델과 표현 학습")
        self.assertEqual(landscape._method("Social norms", content)[:2], ("기타 방법", "방법 미분류"))
        groups = {"a": list(range(100)), "b": list(range(30)), "c": list(range(3)), "d": [0]}
        detailed = landscape._budget(groups, 134, False, True)
        self.assertEqual(sum(detailed.values()), landscape.REVIEW_BUDGET)
        self.assertTrue(all(1 <= detailed[k] <= len(v) for k, v in groups.items()))
        self.assertGreater(detailed["a"], detailed["b"])
        self.assertEqual(sum(landscape._budget(groups, 134, False, False).values()), 20)
        self.assertEqual(set(landscape._budget(groups, 134, True, True).values()), {1})
        self.assertEqual(landscape._budget({"a": [1, 2]}, 2, True, False), {"a": 2})

    def test_many_method_flows_use_two_chapters_with_every_flow_subsection(self):
        titles = ["Foundation model for cells", "Diffusion model for crystals", "Neural operators for PDEs",
                  "Interatomic potentials", "Active learning loops", "Interpretable causal discovery",
                  "Multimodal omics integration", "Graph transformer networks", "Benchmark dataset for chemistry",
                  "Social norms in science"]
        rows = [dict(id=f"{i}-{k}", title=f"{t} {k}", year="2026", venue="소장 자료", group="", sub="", secondary=[],
                     track="소장 자료", content=("방법 비교.", "결과 확인.", "", ""), url="test")
                for i, t in enumerate(titles) for k in range(2)]
        with patch.object(landscape, "_select", return_value=(rows, {"candidates": 20})), \
                patch.object(landscape, "_vectors", return_value={}):
            sources, refs, ctx = self.retrieve("AI for Science 연구 동향을 방법론 중심으로 정리해줘")
        self.assertEqual(ctx["axis"], "method")
        self.assertEqual(len(ctx["groups"]), 10)
        claims = [dict(source_id=s["id"], text="기법과 결과 비교.", quote=s["text"],
                       flow_outline=structured_synthesis([s["id"]])) for s in sources[1:]]
        result = report.compose(sources, refs, ctx, claims)
        self.assertEqual(result["answer"].count("**대표 논문 · "), 10)
        self.assertNotIn("**분석 논문 · ", result["answer"])
        answer_export.prepare(self.db.parent, "방법론 동향", dict(result, context=ctx), [])
        draft = json.loads((self.db.parent / "draft.json").read_text())
        self.assertEqual([section["title"] for section in draft["sections"]], ["연구 흐름", "방법론별 상세"])
        self.assertEqual([sub["title"] for sub in draft["sections"][1]["subsections"]],
                         [group["name"] for group in ctx["groups"]])

    def triage_request(self, sizes, quota):
        scope = dict(id="G1", title="범위", text="전체 범위.")
        papers, n = [], 2
        for name, size in sizes.items():
            for _ in range(size):
                papers.append(dict(id=f"G{n}", title=f"Paper {n}", text=f"방법 {n}. 결과 0.{n}.", group=name, sub="s",
                                   track="본회의", year="2026", venue="NeurIPS", card=f"s · Paper {n}\n방법 {n}. 결과 0.{n}."))
                n += 1
        return dict(params={"question": "동향", "sources": [scope, *papers]}, settings={"effort": "xhigh"},
                    landscape=True, concise=False, provider="codex", model="test", triage={"quota": quota})

    @staticmethod
    def triage_reply(part, *, skip=0, picks=None):
        _, *papers = part["params"]["sources"]
        ids = [p["id"] for p in papers]
        notes = {p["id"]: f"방법 {p['id'][1:]} 제안과 결과 확인" for p in papers[skip:]}
        return dict(status="completed", notes=notes,
                    picks=[dict(source_id=i, reason="결과 구체적") for i in (picks or ids[::-1])[:part["picks"]]])

    def test_full_review_batches_cover_every_paper_once(self):
        request = self.triage_request({"A": 100, "B": 7}, {"A": 9, "B": 2})
        parts = list(report.triage_sections(request))
        seen = [p["id"] for part in parts for p in part["params"]["sources"][1:]]
        self.assertEqual(sorted(seen), sorted(p["id"] for p in request["params"]["sources"][1:]))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertTrue(all(len(part["params"]["sources"]) - 1 <= report.TRIAGE_BATCH for part in parts))
        self.assertEqual([(part["group"], len(part["params"]["sources"]) - 1, part["picks"]) for part in parts],
                         [("A", 34, 3), ("A", 34, 3), ("A", 32, 3), ("B", 7, 2)])
        system, user, schema = report.triage_prompt(parts[0])
        self.assertIn("정확히 3편", user)
        self.assertIn("하나도 빠짐없이", user)
        self.assertEqual(set(schema["properties"]), {"status", "notes", "picks"})
        self.assertEqual(set(schema["required"]), set(schema["properties"]))
        self.assertNotIn("overview", system + user)
        note_schema = schema["properties"]["notes"]
        batch_ids = [paper["id"] for paper in parts[0]["params"]["sources"][1:]]
        self.assertEqual(note_schema["type"], "object")
        self.assertEqual(note_schema["required"], batch_ids)
        self.assertEqual(set(note_schema["properties"]), set(batch_ids))
        self.assertFalse(note_schema["additionalProperties"])
        item = report.triaged(self.triage_reply(parts[0]), parts[0])
        self.assertEqual(len(item["notes"]), 34)
        self.assertEqual(len(item["picks"]), 3)
        self.assertEqual((item["overview"], item["overview_refs"]), ("", []))
        # Direct readers of older records still validate their optional preview.
        legacy = dict(self.triage_reply(parts[0]), overview="이 배치의 그래프 방법은 탐색 갈래를 비교함.",
                      overview_refs=batch_ids[:3])
        item = report.triaged(legacy, parts[0])
        self.assertEqual(item["overview"], "그래프 방법은 탐색 범주를 비교함.")
        missing = self.triage_reply(parts[0], skip=1)
        missing_id = parts[0]["params"]["sources"][1]["id"]
        incomplete = report.triaged(missing, parts[0])
        self.assertNotIn(missing_id, incomplete["notes"])
        cards = {paper["id"]: paper["card"] for paper in parts[0]["params"]["sources"][1:]}
        self.assertEqual(report.validate_paper_notes(missing["notes"], cards, {}),
                         {missing_id: ["note_missing"]})
        for bad, category in ((self.triage_reply(parts[0], picks=["G2", "G2"]), "picks"),
                              ({**self.triage_reply(parts[0]), "status": "insufficient-data"}, "coverage")):
            with self.assertRaises(report.TriageValidationError) as caught:
                report.triaged(bad, parts[0])
            self.assertEqual(caught.exception.category, category)
        malformed = self.triage_reply(parts[0])
        malformed["unexpected"] = "PRIVATE_MODEL_OUTPUT"
        with self.assertRaises(report.TriageValidationError) as caught:
            report.triaged(malformed, parts[0])
        self.assertEqual(caught.exception.category, "schema")
        self.assertNotIn("PRIVATE_MODEL_OUTPUT", str(caught.exception))
        unsupported = dict(legacy)
        unsupported["overview"] = "그래프 방법은 99% 개선을 확인함."
        with self.assertRaises(report.TriageValidationError) as caught:
            report.triaged(unsupported, parts[0])
        self.assertEqual(caught.exception.category, "overview")
        unfinished = dict(legacy)
        unfinished["overview"] = "그래프 방법을 비교하며…"
        with self.assertRaises(report.TriageValidationError) as caught:
            report.triaged(unfinished, parts[0])
        self.assertEqual(caught.exception.code, "overview_incomplete")
        # A selection reason is discarded after the pick, so its wording never fails the batch.
        loose = self.triage_reply(parts[0])
        for row, reason in zip(loose["picks"], ("G35는 정확도 99%로 대표적", "[G2] representative", "")):
            row["reason"] = reason
        self.assertEqual(report.triaged(loose, parts[0])["picks"], [row["source_id"] for row in loose["picks"]])
        loose["picks"][0]["reason"] = None
        with self.assertRaises(report.TriageValidationError) as caught:
            report.triaged(loose, parts[0])
        self.assertEqual(caught.exception.code, "pick_reason_type")
        noisy = self.triage_reply(parts[0])
        noisy["notes"]["G2"] = "정확도 97% 달성"
        self.assertEqual(report.validate_paper_notes(noisy["notes"], cards, {}), {"G2": ["note_ungrounded_number"]})
        self.assertEqual(set(report.triaged(noisy, parts[0])["notes"]), set(cards) - {"G2"})

    def test_overview_numbers_use_only_cited_bodies_and_keep_metric_conditions(self):
        request = self.triage_request({"A": 4}, {"A": 2})
        part = next(report.triage_sections(request))
        papers = part["params"]["sources"][1:]
        papers[0]["card"] = "정확도 99%\n검증 자료에서 정확도 91.0%를 확인함."
        papers[3]["card"] = "다른 논문\n검증 자료에서 정확도 95%를 확인함."
        data = dict(self.triage_reply(part), overview_refs=["G2", "G3", "G4"],
                    overview="1. 예측 방법을 비교함.\n2. 검증 자료에서 정확도 91%를 확인함.")
        checked = report.triaged(data, part)
        self.assertEqual(checked["overview"], "예측 방법을 비교함. 검증 자료에서 정확도 91%를 확인함.")
        for claim in ("검증 자료에서 정확도 95%를 확인함.", "정확도 99%를 확인함.",
                      "훈련 자료에서 정확도 91%를 확인함.", "검증 자료에서 오류율 91%를 확인함.",
                      "검증 자료에서 정확도 91% 향상.", "검증 자료에서 정확도 91%p를 확인함."):
            with self.subTest(claim=claim), self.assertRaises(report.TriageValidationError) as caught:
                report.triaged(dict(data, overview=claim), part)
            self.assertEqual(caught.exception.code, "overview_ungrounded_number")
            self.assertEqual(caught.exception.affected_ids, ())

    def test_unused_legacy_overview_cannot_abort_or_contaminate_detail(self):
        request = self.triage_request({"A": 59, "B": 5}, {"A": 4, "B": 2})
        calls = []

        def generate(part, system, user, schema):
            self.assertNotIn("PRIVATE_PREVIEW", system + user)
            sources = part["params"]["sources"][1:]
            ids = [p["id"] for p in sources]
            if part.get("triage_pass"):
                calls.append(tuple(ids))
                data = self.triage_reply(part)
                if ids[0] == "G61":
                    data.update(overview="PRIVATE_PREVIEW 정확도 99% 향상.", overview_refs=ids)
                return data
            synthesis = structured_synthesis(ids)
            synthesis["outline"]["overview"]["text"] = "방법을 비교함. 정확도 88% 개선."
            return dict(status="completed", synthesis=synthesis,
                        claims=[dict(source_id=sid, finding="방법 제안.", analysis="결과 검증.") for sid in ids],
                        **lead_notes(schema))

        with patch.object(chat_models, "_triage_effort", return_value="medium"):
            claims, info = chat_models._remote(request, generate)
        self.assertEqual(calls.count(("G61", "G62", "G63", "G64", "G65")), 1)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(info["review"]["notes"]), 64)
        self.assertEqual(len(claims), 6)
        self.assertNotIn("PRIVATE_PREVIEW", str((claims, info)))
        self.assertNotIn("99%", str((claims, info)))
        self.assertNotIn("88%", str(claims))
        self.assertIn("방법을 비교함.", str(claims))
        self.assertFalse(self.error_log.exists())

    def test_388_papers_are_reviewed_before_at_most_40_detailed_cases(self):
        request = self.triage_request({"A": 388}, {"A": 40})
        papers = request["params"]["sources"][1:]
        all_ids = {paper["id"] for paper in papers}
        retried = set()
        retry_users = []
        detail_ids = []
        calls = []

        def generate(part, system, user, schema):
            batch = part["params"]["sources"][1:]
            ids = [paper["id"] for paper in batch]
            calls.append("triage" if part.get("triage_pass") else "detail")
            if part.get("triage_pass"):
                if ids[0] == papers[0]["id"] and ids[0] in retried:
                    retry_users.append(user)
                if ids[0] == papers[0]["id"] and ids[0] not in retried:
                    retried.add(ids[0])
                    bad = self.triage_reply(part)
                    bad["picks"][0]["source_id"] = "PRIVATE_MODEL_OUTPUT"
                    return bad
                return self.triage_reply(part)
            detail_ids.extend(ids)
            return dict(status="completed", synthesis=structured_synthesis(ids),
                        claims=[dict(source_id=paper["id"], finding="기법 분석.", analysis="결과 검증.")
                                for paper in batch], **lead_notes(schema))

        with patch.object(chat_models, "_triage_effort", return_value="medium"):
            claims, info = chat_models._remote(request, generate)

        review = info["review"]
        picks = review["groups"]["A"]["picks"]
        self.assertEqual(set(review["notes"]), all_ids)
        self.assertEqual(len(review["notes"]), 388)
        self.assertEqual(len(picks), 40)
        self.assertEqual(len(set(picks)), 40)
        self.assertTrue(set(picks) <= all_ids)
        self.assertLessEqual(len(detail_ids), 40)
        self.assertEqual(len(set(detail_ids)), len(detail_ids))
        self.assertEqual(set(detail_ids), set(picks))
        self.assertEqual([claim["source_id"] for claim in claims], picks)
        self.assertLessEqual(len(claims), 40)
        self.assertEqual(len(retry_users), 1)
        self.assertIn("상세 논문 선정이", retry_users[0])
        self.assertNotIn("PRIVATE_MODEL_OUTPUT", retry_users[0])
        self.assertGreaterEqual(calls.count("triage"), len(list(report.triage_sections(request))) + 1)
        self.assertGreaterEqual(calls.count("detail"), 1)

    def test_missing_triage_item_is_reported_for_selective_repair(self):
        request = self.triage_request({"A": 4}, {"A": 2})
        part = next(report.triage_sections(request))
        batch_ids = tuple(paper["id"] for paper in part["params"]["sources"][1:])
        missing = self.triage_reply(part)
        invalid_id = batch_ids[0]
        missing["notes"].pop(invalid_id)
        extra = self.triage_reply(part)
        extra["notes"]["G999"] = "PRIVATE_MODEL_OUTPUT"

        cards = {paper["id"]: paper["card"] for paper in part["params"]["sources"][1:]}
        errors = report.validate_paper_notes(missing["notes"], cards, {})
        self.assertEqual(errors, {invalid_id: ["note_missing"]})
        reviewed = report.triaged(missing, part)
        self.assertEqual(set(reviewed["notes"]), set(batch_ids) - {invalid_id})
        self.assertEqual(set(reviewed), {"group", "notes", "picks", "overview", "overview_refs"})

        with self.assertRaises(report.TriageValidationError) as extra_caught:
            report.triaged(extra, part)
        self.assertEqual(extra_caught.exception.category, "coverage")
        self.assertEqual(extra_caught.exception.batch_ids, batch_ids)
        self.assertNotIn("PRIVATE_MODEL_OUTPUT", str(extra_caught.exception))

        repair_user = report.build_paper_note_repair_prompt(
            [invalid_id], {invalid_id: cards[invalid_id]}, {}, errors)
        self.assertIn(invalid_id, repair_user)
        for sid in set(batch_ids) - {invalid_id}:
            self.assertNotIn(sid, repair_user)
        self.assertNotIn("PRIVATE_MODEL_OUTPUT", repair_user)

    def test_multi_note_repair_preserves_good_notes_and_uses_only_own_card_fallbacks(self):
        request = self.triage_request({"A": 5}, {"A": 2})
        papers = {paper["id"]: paper for paper in request["params"]["sources"][1:]}
        good_ids = ("G2", "G6")
        invalid_ids = ("G3", "G4", "G5")
        papers["G2"]["card"] = "논문 2\n새 방법을 제안하고 결과를 확인함."
        papers["G3"]["card"] = "성능 비교 실험\n정확도 91%를 달성함."
        papers["G4"]["card"] = "제목에 수치 88%가 있는 연구.\n조건은 7회"
        papers["G5"]["card"] = "수치 실험\nF1 점수 85%를 확인함."
        papers["G6"]["card"] = "논문 6\n다른 방법을 비교하고 결과를 확인함."
        calls = []
        original_notes = {"G2": "새 방법을 제안하고 결과를 확인함.",
                          "G3": "정확도 99%를 달성함.",
                          "G5": "F1 점수 80%를 확인함.",
                          "G6": "다른 방법을 비교하고 결과를 확인함."}

        def generate(part, system, user, schema):
            if part.get("triage_note_repair"):
                calls.append("repair")
                repair_papers = part["params"]["sources"][1:]
                self.assertEqual([paper["id"] for paper in repair_papers], list(invalid_ids))
                self.assertEqual(schema["required"], list(invalid_ids))
                self.assertEqual(set(schema["properties"]), set(invalid_ids))
                self.assertFalse(schema["additionalProperties"])
                self.assertIn("정확도 99%를 달성함.", user)
                self.assertIn("G4", user)
                for sid in good_ids:
                    self.assertNotIn(sid, user)
                return {"G3": "정확도 91%를 달성함.", "G4": "Unverified result.",
                        "G5": "F1 점수 85% 확인함."}
            if part.get("triage_pass"):
                calls.append("triage")
                data = self.triage_reply(part, picks=list(good_ids))
                data["notes"] = dict(original_notes)
                return data
            calls.append("detail")
            batch = part["params"]["sources"][1:]
            return dict(status="completed", synthesis=structured_synthesis([paper["id"] for paper in batch]),
                        claims=[dict(source_id=paper["id"], finding="새 방법을 검토함.", analysis="결과를 확인함.")
                                for paper in batch], **lead_notes(schema))

        with patch.object(chat_models, "_triage_effort", return_value="medium"):
            claims, info = chat_models._remote(request, generate)

        review = info["review"]
        self.assertEqual(calls, ["triage", "repair", "detail"])
        self.assertEqual(info["calls"], len(calls))
        self.assertEqual(review["notes"]["G2"], original_notes["G2"])
        self.assertEqual(review["notes"]["G6"], original_notes["G6"])
        self.assertEqual(review["notes"]["G3"], "정확도 91%를 달성함.")
        self.assertEqual(review["notes"]["G4"], "근거 부족")
        self.assertEqual(review["notes"]["G5"], "카드 원문: F1 점수 85%를 확인함.")
        self.assertEqual({claim["source_id"] for claim in claims}, set(good_ids))

        events = [json.loads(line) for line in self.error_log.read_text().splitlines()]
        repair_event = next(event for event in events if event.get("stage") == "note_repair")
        validation_event = next(event for event in events if event.get("stage") == "note_repair_validation")
        self.assertEqual(set(repair_event["affected_ids"]), set(invalid_ids))
        self.assertEqual(set(repair_event["note_errors_by_id"]), set(invalid_ids))
        self.assertEqual(set(validation_event["affected_ids"]), {"G4", "G5"})
        self.assertEqual(set(validation_event["note_errors_by_id"]), {"G4", "G5"})
        log_text = self.error_log.read_text()
        for secret in ("정확도 99%를 달성함.", "Unverified result.", "F1 점수 85% 확인함."):
            self.assertNotIn(secret, log_text)
        self.assertEqual(self.error_log.stat().st_mode & 0o777, 0o600)

    def test_full_review_runs_before_detail_and_selects_it(self):
        request = self.triage_request({"A": 50, "B": 3}, {"A": 4, "B": 1})
        calls = []

        def generate(part, system, user, schema):
            calls.append(("triage" if part.get("triage_pass") else "detail", part["settings"]["effort"]))
            if part.get("triage_pass"):
                return self.triage_reply(part)
            batch = part["params"]["sources"][1:]
            return dict(status="completed", synthesis=structured_synthesis([s["id"] for s in batch]),
                        claims=[dict(source_id=s["id"], finding="기법 분석.", analysis="결과 검증.") for s in batch],
                        **lead_notes(schema))

        with patch.object(chat_models, "_triage_effort", return_value="medium"):
            claims, info = chat_models._remote(request, generate)
        kinds = [k for k, _ in calls]
        self.assertEqual(kinds[:3], ["triage"] * 3)
        self.assertNotIn("triage", kinds[3:])
        self.assertEqual({e for k, e in calls if k == "triage"}, {"medium"})
        self.assertEqual({e for k, e in calls if k == "detail"}, {"xhigh"})
        review = info["review"]
        self.assertEqual(len(review["notes"]), 53)
        self.assertEqual(len(review["groups"]["A"]["picks"]), 4)
        self.assertEqual([c["source_id"] for c in claims], review["groups"]["A"]["picks"] + review["groups"]["B"]["picks"])
        self.assertEqual(info["calls"], len(calls))

        def broken(part, system, user, schema):
            if part.get("triage_pass"):
                bad = self.triage_reply(part)
                bad["picks"][0]["source_id"] = "PRIVATE_MODEL_OUTPUT"
                return bad
            return generate(part, system, user, schema)

        with patch.object(chat_models, "_triage_effort", return_value="medium"), self.assertRaises(chat_models.ModelError) as caught:
            chat_models._remote(request, broken)
        events = [json.loads(line) for line in self.error_log.read_text().splitlines()]
        self.assertIn(events[0]["run_id"], str(caught.exception))
        self.assertEqual({e["run_id"] for e in events}, {events[0]["run_id"]})
        self.assertEqual({e["attempt"] for e in events}, {1, 2})
        for event in events:
            self.assertEqual(event["affected_ids"], [])
            self.assertEqual(event["category"], "picks")
            self.assertEqual(event["code"], "pick_unknown_id")
        self.assertNotIn("Paper", self.error_log.read_text())
        self.assertEqual(self.error_log.stat().st_mode & 0o777, 0o600)

    def test_landscape_sections_run_concurrently_in_order(self):
        sources, _, _ = self.retrieve()
        request = dict(params={"question": QUESTION, "sources": sources}, settings={"effort": "medium"}, landscape=True,
                       concise=False, provider="codex", model="test")
        active, peak = [], []

        def generate(part, system, user, schema):
            batch = part["params"]["sources"][1:]
            active.append(1)
            peak.append(len(active))
            __import__("time").sleep(0.05)
            active.pop()
            return dict(status="completed", synthesis=structured_synthesis([s["id"] for s in batch]),
                        claims=[dict(source_id=s["id"], finding="과제 분석.", analysis="결과 검증.") for s in batch],
                        **lead_notes(schema))

        claims, info = chat_models._remote(request, generate)
        self.assertEqual([c["source_id"] for c in claims], [s["id"] for s in sources[1:]])
        self.assertEqual(info["calls"], 3)
        self.assertGreater(max(peak), 1)

    def test_topic_spelling_and_particle(self):
        for tag in ("#ai4s-neurips2026","#ai4s-neurtips2026","ai4s-neurtips2026","ai4s-neurips2026"):
            self.assertEqual(chat_topics.resolve(tag+"의 AI Scientist 동향", [{"id":"ai4s-neurips2026"}]),
                             ("AI Scientist 동향", ["ai4s-neurips2026"]))

    def test_bibliography_survives_sampling(self):
        rows = [dict(id=str(i),title="Audit AI Scientist "+str(i),year="2026",venue="소장 자료",
                     group="과학 연구 자동화",sub="연구 에이전트와 평가",secondary=[],track="소장 자료",
                     content=("감사 방법 비교.","서로 다른 관측 결과를 확인함.","",""),url="test")
                for i in range(53)]
        with patch.object(landscape,"_select",return_value=(rows,{"candidates":53})), patch.object(landscape,"_vectors",return_value={}):
            sources,refs,ctx=self.retrieve("AI for Science AI Scientist 동향")
        # Every paper goes to the full review; the detailed comparison is chosen afterwards.
        self.assertEqual(len(sources),54)
        self.assertTrue(all(s["card"] for s in sources[1:]))
        self.assertEqual(list(ctx["triage"]["quota"].values()),[5])
        name=ctx["groups"][0]["name"]
        picks=[s["id"] for s in sources[-5:]]
        review={"groups":{name:{"picks":picks,"overview":"감사 방법의 차이 확인.",
                                       "overview_refs":picks[:2]+["G999"]}},
                "notes":{s["id"]:"감사 방법 비교" for s in sources[1:]}}
        with self.assertRaises(ValueError):
            landscape.reviewed(sources,json.loads(json.dumps(refs)),json.loads(json.dumps(ctx)),
                               {**review,"notes":dict(list(review["notes"].items())[1:])})
        sources,refs=landscape.reviewed(sources,refs,ctx,review)
        self.assertEqual([s["id"] for s in sources[1:]],picks)
        self.assertNotIn("card",sources[1])
        self.assertEqual([c["id"] for c in refs if c.get("representative")],picks[:1])
        self.assertEqual(ctx["groups"][0]["overview_refs"],picks[:2])
        self.assertEqual(sum(row["detail"] for row in ctx["corpus"]),5)
        self.assertTrue(all(row["note"] for row in ctx["corpus"]))
        claims=[dict(source_id=s["id"],text="검증 결과 비교.",quote=s["text"],
                     flow_outline=structured_synthesis([s["id"]])) for s in sources[1:]]
        result=report.compose(sources,refs,ctx,claims)
        self.assertEqual(len(result["citations"]),54)
        self.assertIn("리뷰 비교 5편",result["answer"])
        self.assertIn("53편의 리뷰 요약을 모두 검토",result["answer"])
        self.assertIn("**"+name+" · 53편**",result["answer"])
        self.assertEqual(result["answer"].count("**대표 논문 · "),1)
        self.assertNotIn("**분석 논문 · ",result["answer"])
        answer_export.prepare(self.db.parent,"AI Scientist 동향",dict(result,context=ctx),[])
        draft=(self.db.parent/"draft.json").read_text()
        self.assertIn("S54]",draft)

    def test_single_subject_full_coverage_and_map(self):
        tasks = ["Audit", "Evaluation", "Autonomous", "Database", "Search strategies"]
        rows = [dict(id=str(i),title=tasks[i%5]+" AI Scientist "+str(i),year="2026",venue="소장 자료",
                     group="과학 연구 자동화",sub="연구 에이전트와 평가",secondary=[],track="소장 자료",
                     content=("연구 과제를 비교함.","예상과 다른 관측 결과를 확인함.","",""),url="test")
                for i in range(25)]
        rows[-1]["title"]="Audit AI Scientist final"
        with patch.object(landscape,"_select",return_value=(rows,{"candidates":25})), patch.object(landscape,"_vectors",return_value={}):
            sources,refs,ctx=self.retrieve("AI for Science AI Scientist 동향")
        request=dict(landscape=True,params=dict(sources=sources,question="동향"),settings=dict(max_output_tokens=2048),
                     synthesis=dict(question="동향",papers=[s["id"] for s in sources[1:]]),concise=False)
        claims=[]
        for part in report.sections(request):
            batch=part["params"]["sources"]
            data=dict(status="completed",synthesis=structured_synthesis([p["id"] for p in batch[1:]]),claims=[
                dict(source_id=p["id"],finding="검증 결과 비교.",analysis="상반된 결과 확인.") for p in batch[1:]],
                **lead_notes(sources=batch[1:]))
            claims.extend(report.cited(data,batch)["claims"])
        self.assertEqual(len(claims),25)
        self.assertEqual(len(insights.prompt(request,claims)[-1]),25)
        result=report.compose(sources,refs,ctx,claims)
        self.assertEqual(len(result["citations"]),26)
        view=result["presentation"]
        chart=view["figures"][0]
        self.assertEqual(chart["root"],"AI Scientist")
        self.assertEqual([n["count"] for n in chart["nodes"]],[6,5,5,5,4])
        self.assertCountEqual([ref for n in chart["nodes"] for ref in n["refs"]],[c["id"] for c in refs[1:]])
        self.assertEqual({n["representative"] for n in chart["nodes"]},{c["id"] for c in refs if c.get("representative")})
        self.assertEqual(result["answer"].count("**대표 논문 · "),5)
        for s in view["landscape"]["sections"]:
            src=next(row for row in sources if row["id"]==s["representative"])
            self.assertIn("대표 논문 · "+src["title"],s["body"])
        self.assertIn("[G1]",result["answer"])
        for section in view["landscape"]["sections"]:
            for sid in section["refs"]:
                self.assertIn("["+sid+"]",result["answer"])
        with self.assertRaises(ValueError):
            report.compose(sources,refs,ctx,claims[:-1])
        with self.assertRaises(ValueError):
            report.compose(sources,refs[:-1],ctx,claims)
        insights.attach(result,ctx,[])
        self.assertIn("대조 사례",result["answer"])
