"""Institution-first retrieval and synthesis checks. No network or model needed."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import answer_scope, chat_models, research
from kg.build_knowledge_graph import browser_views
from kg.chat import ChatError, ChatService, MAX_SOURCE_CHARS
from kg.test_chat import FakeRuntime


QUESTION = "Google의 AI Scientist 연구 현황은?"


class ResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(chat_models, "GENERATION_ERROR_LOG", root / "generation.jsonl"))
        self.kg = root / "kg"
        self.kg.mkdir()
        self.papers = root / "docs" / "papers"
        self.papers.mkdir(parents=True)
        (root / ".cache").mkdir()
        self.db = root / ".cache" / "bibliography.sqlite3"
        db = sqlite3.connect(self.db)
        db.execute("CREATE TABLE papers(slug, publication_date, journal_name, document_type)")
        db.executemany("INSERT INTO papers VALUES (?,?,?,?)", [
            ("pre", "02/18/2025", "Lab blog", "blogPost"),
            ("journal", "2026-05-19", "Journal of Tests", "journalArticle"),
            ("extension", "2026.08", "", "preprint")])
        db.commit()
        db.close()

        def paper(slug, title, essence=""):
            return dict(id=slug, kind="paper", slug=slug, label=title, topics=["science"], essence=essence)

        def edge(src, dest, rel="affiliated_with", via="pdf"):
            return dict(source=src, target=dest, relation=rel, provenance=[via])

        self.nodes = [
            dict(id="google", kind="institution", label="Google"),
            dict(id="parent", kind="institution_parent", label="Google (United States)"),
            dict(id="child", kind="institution", label="Google DeepMind"),
            dict(id="lab", kind="institution", label="Example Lab"),
            dict(id="author", kind="author", label="Alex Doe"),
            dict(id="other", kind="topic", topic="other", label="Other topic"),
            paper("news", "Google AI Scientist research overview", "Google Google Google AI Scientist"),
            paper("journal", "Accelerating discovery with Co-Scientist", "Research result"),
            paper("pre", "Towards an AI co-scientist", "Hypotheses"),
            paper("extension", "Beyond discovery", "AI 공동 과학자 시스템의 실행 기반 평가"),
            paper("noise", "A chair designed using AI"),
            paper("weak", "AI Scientist", "Unconfirmed affiliation"),
            paper("other-paper", "Solar energy research", "Photovoltaics"),
            paper("old-job", "The AI Scientist at Another Company")]
        self.edges = [
            edge("journal", "google"), edge("journal", "child"), edge("child", "parent", "part_of"),
            edge("pre", "google"), edge("extension", "child"), edge("noise", "google"),
            edge("weak", "google", via="scopus-unconfirmed"), edge("other-paper", "lab"),
            edge("old-job", "author", "authored"), edge("author", "google", "author_affiliated_with"),
            edge("news", "journal", "related_paper")]
        (self.papers / "journal").mkdir()
        (self.papers / "journal" / "review.md").write_text(
            "---\nprivate header\n---\n## Achievement\nA measured result.\n## Limitation\nSmall sample.\n"
            "## Related Papers\nSpurious mention.")
        self._load_graph()

    def _load_graph(self):
        count = sum(node["kind"] == "paper" for node in self.nodes)
        graph = {"nodes": self.nodes, "edges": self.edges, "metadata": {"schema_version": 1,
                 "generated_at": "test", "warnings": [], "inputs": {"paper_count": count}}}
        catalog, _ = browser_views(graph)
        (self.kg / "catalog.json").write_text(json.dumps(catalog))
        (self.kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = ChatService(self.kg, self.papers, runtime=self.runtime)

    def retrieve(self, question=QUESTION, scope=None):
        return self.service.corpus.retrieve(question, [], scope or {})

    def test_uses_scoped_affiliations_across_views_and_rejects_mentions(self):
        before = self.db.read_bytes()
        sources, citations, info = self.retrieve(scope={"mode": "topic", "topic": "other", "selected_id": "n6"})
        self.assertEqual(info["retrieval"], "institution-survey")
        self.assertEqual((info["institution_papers"], info["matched_count"], info["retrieved_nodes"]), (4, 3, 3))
        self.assertEqual([s["title"] for s in sources[1:]], [self.nodes[i]["label"] for i in (8, 7, 9)])
        self.assertTrue(all(not c["in_scope"] for c in citations[1:]))
        self.assertTrue(citations[1]["label"].startswith("2025-02-18"))
        self.assertTrue(citations[2]["label"].startswith("2026-05-19"))
        self.assertTrue(citations[3]["label"].startswith("2026-08"))
        self.assertEqual(citations[2]["url"], "/papers/journal/index.html")
        self.assertIn("A measured result.", sources[2]["text"])
        self.assertIn("Small sample.", sources[2]["text"])
        self.assertNotIn("Spurious mention", sources[2]["text"])
        self.assertNotIn("private header", sources[2]["text"])
        self.assertLessEqual(sum(len(s["text"]) + len(s["title"]) + 20 for s in sources), MAX_SOURCE_CHARS)
        self.assertEqual(self.db.read_bytes(), before)

    def test_alias_child_and_independent_institution(self):
        self.assertEqual(self.retrieve("구글의 AI 과학자 연구 동향을 알려줘")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Google이 출간한 AI Scientist 연구를 시간순으로 정리해줘")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Overview of Google's AI co-scientist research")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Google의 AI Scientist 연구 동향 1,000단어")[2]["matched_count"], 3)
        self.assertEqual(self.retrieve("Google DeepMind의 AI Scientist 연구 현황")[2]["matched_count"], 2)
        s, _, info = self.retrieve("Example Lab의 solar energy 연구 현황")
        self.assertEqual(info["institution"], "Example Lab")
        self.assertEqual([p["title"] for p in s[1:]], ["Solar energy research"])
        # A request verb is not a subject; it used to filter out every paper of the institution.
        for question in ("Example Lab의 연구 현황을 정리해줘", "Example Lab의 연구 현황을 요약해 주세요",
                         "Example Lab의 solar 연구 동향을 보여줄래"):
            with self.subTest(question=question):
                s, _, info = self.retrieve(question)
                self.assertEqual(info["retrieval"], "institution-survey")
                self.assertEqual([p["title"] for p in s[1:]], ["Solar energy research"])
        self.assertEqual(research._intent(self.service.corpus._view({}), "Example Lab의 단백질 분해 연구 현황을 정리해줘",
                                          None)[2], {"단백질", "분해"})
        self.assertEqual(self.retrieve("Google의 논문은 몇 편인가요?")[2]["retrieval"], "whole-kg-keyword-and-neighbours")

    def _author_link(self, paper, org, *, proof=None, source="pdf.byline-marker"):
        self.edges.append(dict(source=paper, target="author", relation="authored"))
        self.edges.append(dict(source="author", target=org, relation="author_affiliated_with",
                               provenance=[source], papers={proof or paper: {"sources": [source]}}))

    def test_institution_authorship_overview_is_not_a_subject_filter(self):
        name = "Acceleration Consortium"
        self.nodes.append(dict(id="ac", kind="institution", label=name))
        for index in range(14):
            slug = f"ac-{index}"
            title = "배터리 수명 예측" if not index else f"결정 구조 설계 {index}"
            self.nodes.append(dict(id=slug, kind="paper", slug=slug, label=title, topics=["science"]))
            self.edges.append(dict(source=slug, target="ac", relation="affiliated_with", provenance=["pdf"]))
            self._author_link(slug, "ac")
        self._author_link("other-paper", "lab")
        for slug in ("journal", "pre", "noise"):
            self._author_link(slug, "google")
        self._author_link("extension", "child")
        self._load_graph()
        view = self.service.corpus._view({})
        for question, institution, count in (
            ("Acceleration Consortium 에서 저자로 참여한 연구 내용 정리", name, 14),
            ("Acceleration Consortium에서 저자로 참여한 연구 내용을 정리해줘", name, 14),
            ("Acceleration Consortium 소속 저자가 참여한 연구 내용 요약", name, 14),
            ("Acceleration Consortium에서 저자로 참여한 연구의 주요 내용을 분야별로 정리해줘", name, 14),
            ("Acceleration Consortium 소속 저자들이 어떤 연구를 했는지 정리해줘", name, 14),
            ("Acceleration Consortium 소속 저자의 연구 현황", name, 14),
            ("Example Lab에서 저자로 참여한 연구 내용 정리", "Example Lab", 1),
            ("구글 소속 저자가 참여한 연구 내용을 정리해 주세요", "Google", 4),
        ):
            with self.subTest(question=question):
                sources, citations, info = self.retrieve(question)
                self.assertEqual(info["retrieval"], "institution-survey")
                self.assertEqual(info["institution"], institution)
                self.assertEqual((info["institution_papers"], info["matched_count"]), (count, count))
                self.assertEqual(research._intent(view, question, None)[2], set())
                # The prompt may hold fewer examples than the complete matching population.
                self.assertEqual(len(sources), len(citations))
                self.assertEqual(len(citations) - 1 + len(info["additional_papers"]), count)
        for topic, expected in (("배터리", ["배터리 수명 예측"]), ("천문학", [])):
            for particle in (" 에서", "에서"):
                question = f"{name}{particle} 저자로 참여한 {topic} 연구 내용 정리"
                with self.subTest(question=question):
                    sources, _, info = self.retrieve(question)
                    self.assertEqual(research._intent(view, question, None)[2], {topic})
                    self.assertEqual((info["institution_papers"], info["matched_count"]), (14, len(expected)))
                    self.assertEqual([s["title"] for s in sources[1:]], expected)

    def test_authorship_requires_paper_specific_affiliation_and_preserves_supplement(self):
        self._author_link("journal", "child")
        self._author_link("pre", "google", proof="old-job")
        self._author_link("extension", "child", source="pdf.unmarked-multi")
        self._author_link("noise", "lab")
        self._load_graph()
        q = "Google 소속 연구진이 공동저자로 참여한 논문을 정리해줘"
        sources, citations, ctx = self.retrieve(q)
        self.assertEqual((ctx["institution_papers"], ctx["matched_count"], ctx["author_linked_count"]), (4, 4, 1))
        self.assertEqual([s["title"] for s in sources[1:]], [self.nodes[7]["label"]])
        self.assertEqual(citations[1]["affiliations"], ["Google DeepMind"])
        self.assertEqual(len(ctx["additional_papers"]), 3)
        self.assertTrue(all("저자 소속 미연결" in p["label"] for p in ctx["additional_papers"]))
        self.assertIn("저자 소속 미연결 3편", answer_scope.describe(ctx, citations)["exclusions"])
        self.assertEqual(len(self.retrieve("Google의 연구 현황")[0]), 5)
        self.assertEqual(len(self.retrieve("Google에서 참여한 연구 내용 정리")[0]), 5)
        # A topic filter must not introduce evidence from another subfield.
        result = self.service.answer({"question": "Google에서 저자로 참여한 chair 연구 내용 정리"})
        self.assertEqual(result["status"], "insufficient-data")
        self.assertIn("저자 소속", result["answer"])
        self.assertNotIn("해당 주제에 맞는 연구를 확인할 수 없어", result["answer"])
        self.assertFalse(self.runtime.requests)

    def test_institution_subject_alias_does_not_drop_a_qualifier(self):
        self.nodes[7]["label"] = "Self-Driving Laboratories for Chemistry"
        self._author_link("journal", "child")
        self._load_graph()
        for subject, expected in (("자율실험실", 1), ("자율 실험실", 1), ("배터리 자율실험실", 0),
                                  ("배터리 자율 실험실", 0), ("chemistry 자율 실험실", 1)):
            with self.subTest(subject=subject):
                q = f"Google 소속 저자들이 참여한 {subject} 연구 내용 정리"
                ctx = self.retrieve(q)[2]
                self.assertEqual((ctx["matched_count"], ctx["retrieved_nodes"]), (expected, expected))

    def test_authorship_keeps_year_topic_and_role_boundaries(self):
        self._author_link("journal", "google")
        self._author_link("pre", "google")
        self._load_graph()
        question = "Google에서 저자로 참여한 2025년 연구 내용 정리"
        sources, _, ctx = self.retrieve(question)
        self.assertEqual(ctx["filter_years"], ["2025"])
        self.assertEqual([s["title"] for s in sources[1:]], [self.nodes[8]["label"]])
        self.assertFalse(research.asks_authorship("Google의 저자 식별 기술 연구 현황"))
        for role in ("제1저자", "공동 1저자", "교신저자"):
            answer = self.service.answer({"question": question.replace("저자로", role+"로")})
            self.assertEqual(answer["status"], "insufficient-data")
            self.assertIn("저자 역할", answer["answer"])
        self.assertFalse(self.runtime.requests)

    def test_no_match_does_not_substitute_an_unrelated_article_or_call_model(self):
        result = self.service.answer({"question": "Example Lab의 AI Scientist 연구 현황은?"})
        self.assertEqual(result["status"], "insufficient-data")
        self.assertEqual(self.runtime.requests, [])

    def test_institution_year_uses_bibliography_date_and_excludes_undated_work(self):
        sources, citations, info = self.retrieve("Google의 2026년 연구 성과")
        self.assertEqual(info["retrieval"], "institution-survey")
        self.assertEqual(info["filter_years"], ["2026"])
        self.assertEqual(info["matched_count"], 2)
        self.assertEqual([c["date"] for c in citations[1:]], ["2026-05-19", "2026-08"])
        self.assertEqual([s["title"] for s in sources[1:]], [self.nodes[i]["label"] for i in (7, 9)])
        self.assertFalse(info["additional_papers"])

    def test_remaining_candidates_are_neither_prompt_sources_nor_citations(self):
        corpus = self.service.corpus
        sources, citations, ctx = research.survey(corpus, corpus._view({}), QUESTION, None, {}, 3, MAX_SOURCE_CHARS)
        self.assertEqual(len(sources), 3)
        extra, = ctx["additional_papers"]
        self.assertNotIn(extra["node_id"], [c["node_id"] for c in citations])
        self.assertNotIn(extra["label"], str(sources))
        self.assertTrue(extra["affiliations"])
        self.assertEqual(ctx["matched_count"], 3)

    def test_report_passages_resolve_to_exact_evidence_and_reject_bad_ids(self):
        sources, _, _ = self.retrieve()
        request = {"institution_survey": True, "provider": "local", "model": "test-model",
                   "params": {"sources": sources, "question": QUESTION}}
        _, message, schema = chat_models.prompt_for(request)
        self.assertIn("[G3.2] A measured result.", message)
        self.assertNotIn("G1", schema["properties"]["claims"]["items"]["properties"]["evidence_id"]["enum"])
        row = {"heading": "결과", "text": "질문을 검토했다.", "findings": "측정 결과가 있다.",
               "significance": "표본이 작다.", "evidence_id": "G3.2"}
        with patch.object(chat_models, "_local", return_value={"status": "completed", "claims": [row]}):
            data = chat_models.execute(request)
            claim, = data["data"]["claims"]
            self.assertEqual((claim["source_id"], claim["quote"]), ("G3", "A measured result."))
            self.assertIn("표본이 작다.", claim["text"])
            row["evidence_id"] = "G3.444"
            with self.assertRaises(chat_models.ModelError):
                chat_models.execute(request)

    def _institution_rows(self):
        rows = [
            dict(heading="분류 성능", text="분류 성능을 평가했다.", findings="정확도는 82%였다.",
                 significance="외부 검증이 필요하다.", evidence_id="G2.1"),
            dict(heading="실행 시간", text="실행 시간을 측정했다.", findings="실행 시간은 5초였다.",
                 significance="장비에 따라 달라질 수 있다.", evidence_id="G3.1"),
        ]
        sources = [dict(id="G1", title="검색 범위", text="Acceleration Consortium")]
        for row in rows:
            passage = " ".join(row[field] for field in ("text", "findings", "significance"))
            header = row["heading"] + "\n발표일 미상\n서지 소속 Acceleration Consortium\n현재 화면 표시 여부 예\n"
            sources.append(dict(id=row["evidence_id"].split(".")[0], title=row["heading"], text=header + passage))
        request = dict(provider="local", model="test-model", institution_survey=True,
                       params=dict(sources=sources, question="Acceleration Consortium의 연구내용들을 정리해줘"),
                       settings=dict(effort="low", max_output_tokens=4096))
        return request, rows[0], rows[1]

    def _run_institution_retry(self, request, initial, replacement):
        replies = [dict(status="completed", claims=initial), dict(status="completed", claims=[replacement])]
        with patch.object(chat_models, "_local", side_effect=replies) as generate:
            try:
                return chat_models.execute(request)
            finally:
                self.assertEqual(generate.call_count, 2)

    def test_institution_unit_retry_keeps_the_other_verified_row(self):
        request, first, second = self._institution_rows()
        wrong = dict(first, findings="정확도는 82%p였다.")
        result = self._run_institution_retry(request, [wrong, second], wrong)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["unverified_claims"], 1)
        self.assertEqual(result["omission_reasons"], {"unit": 1})
        self.assertEqual(result["survey_excluded_ids"], ["G2"])
        [kept] = result["data"]["claims"]
        self.assertEqual(kept["source_id"], "G3")
        self.assertIn(second["findings"], kept["text"])
        self.assertIn(second["findings"], kept["quote"])
        self.assertEqual(kept["columns"], [second["heading"], second["findings"]])
        self.assertNotIn("82%p", str(result))

    def test_institution_unit_retry_restores_original_order_and_evidence(self):
        request, first, second = self._institution_rows()
        initial = [dict(first, findings="정확도는 82%p였다."), second]
        result = self._run_institution_retry(request, initial, first)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result.get("unverified_claims", 0), 0)
        self.assertFalse(result.get("omission_reasons"))
        self.assertFalse(result.get("survey_excluded_ids"))
        self.assertEqual([claim["source_id"] for claim in result["data"]["claims"]], ["G2", "G3"])
        for row, claim in zip((first, second), result["data"]["claims"]):
            self.assertEqual(claim["columns"], [row["heading"], row["findings"]])
            self.assertIn(row["findings"], claim["text"])
            self.assertIn(row["findings"], claim["quote"])
            self.assertTrue(any(link["source_id"] == claim["source_id"] and link["measurements"]
                                for link in claim["claim_evidence"]))
        self.assertNotIn("82%p", str(result))

    def test_institution_unit_retry_cannot_substitute_another_paper(self):
        request, first, second = self._institution_rows()
        initial = [dict(first, findings="정확도는 82%p였다."), second]
        # This result is valid for the other paper but cannot repair the failed row.
        substitute = dict(second, heading="다른 논문으로 바꾼 결과")
        result = self._run_institution_retry(request, initial, substitute)
        [kept] = result["data"]["claims"]
        self.assertEqual((kept["source_id"], kept["columns"]), ("G3", [second["heading"], second["findings"]]))
        self.assertEqual(result["unverified_claims"], 1)
        self.assertNotIn(substitute["heading"], str(result))
        self.assertNotIn("82%p", str(result))

    def test_institution_unit_retry_never_displays_an_unverified_report(self):
        request, first, second = self._institution_rows()
        wrong = dict(first, findings="정확도는 82%p였다.")
        initial = [wrong, dict(second, findings="실행 시간은 5분이었다.")]
        try:
            result = self._run_institution_retry(request, initial, wrong)
        except chat_models.ModelError as error:
            visible = str(error)
        else:
            self.assertEqual(result["status"], "insufficient-data")
            self.assertEqual(result["data"]["claims"], [])
            visible = str(result)
        self.assertNotIn("82%p", visible)
        self.assertNotIn("5분이었다", visible)

    def test_gemini_survey_limits_retry_to_the_failed_passage_and_keeps_other_results(self):
        request, first, second = self._institution_rows()
        request.update(provider="google", model=chat_models.MODELS["google"], synthesis=True)
        initial = dict(status="completed", claims=[dict(first, heading="효과 82%p"), second])
        wrong = dict(status="completed", claims=[dict(first, findings="정확도는 82%p였다.")])
        with patch.object(chat_models.subscription_cli, "generate", side_effect=[initial, wrong]) as generate, \
                patch.object(chat_models, "_google") as api:
            result = chat_models.execute(request)
        api.assert_not_called()
        self.assertEqual(generate.call_count, 2)
        provider, retry, _, payload, schema = generate.call_args.args
        self.assertEqual(provider, "google")
        self.assertNotIn("82%p", payload)
        self.assertNotIn(second["findings"], payload)
        [task] = json.loads(payload)
        self.assertEqual(retry["params"]["sources"], [task])
        self.assertEqual((task["evidence_id"], task["field"], task["issue"]), ("G2.1", "heading", "단위"))
        self.assertEqual(schema["properties"]["claims"]["items"]["properties"]["evidence_id"]["enum"], ["G2.1"])
        self.assertEqual(result["generation"]["calls"], 2)
        self.assertEqual(result["generation"]["evidence_retries"], 1)
        self.assertEqual(result["survey_excluded_ids"], ["G2"])
        self.assertEqual(result["omission_reasons"], {"unit": 1})
        self.assertEqual([c["source_id"] for c in result["data"]["claims"]], ["G3"])
        events = [json.loads(line) for line in chat_models.GENERATION_ERROR_LOG.read_text().splitlines()]
        self.assertEqual([(e["attempt"], e["mismatches"][0]["field"]) for e in events],
                         [(1, "heading"), (2, "findings")])

    def test_institution_chat_distinguishes_unverified_results_from_missing_papers(self):
        from kg.test_chat import shared_runtime
        runtime = shared_runtime()
        service = ChatService(self.kg, self.papers, runtime=runtime)
        row = dict(heading="검증", text="분류 성능", findings="정확도는 82%p였다.",
                   significance="검증 필요", evidence_id="G3.2")
        with patch.object(runtime, "generate", side_effect=chat_models.execute), \
                patch.object(chat_models, "_local", return_value=dict(status="completed", claims=[row])):
            result = service.answer({"question": QUESTION})
        self.assertEqual(result["status"], "completed")
        view = result["presentation"]
        self.assertIn("관련 논문은 찾았지만", view["verification_notice"])
        self.assertNotIn("82%p", str(result))
        self.assertEqual([c["id"] for c in result["citations"]], ["G1"])
        self.assertEqual(view["rows"], [])
        self.assertEqual([c["id"] for c in view["survey_supplement"]], ["G2", "G3", "G4"])
        self.assertEqual(view["survey_supplement"][1]["reason"], "validation")
        self.assertEqual(view["survey_supplement"][1]["sections"][0]["text"], "A measured result.")

    def test_institution_retry_does_not_introduce_unsupported_wording(self):
        for field, invented in (("heading", "암 치료의 세계 최고 성능"),
                                ("text", "분류 성능은 세계 최고였다."),
                                ("significance", "외부 검증이 필요하지 않다.")):
            with self.subTest(field=field):
                request, first, second = self._institution_rows()
                wrong = dict(first, findings="정확도는 82%p였다.")
                # The corrected measurement alone cannot authorize new claims in other fields.
                result = self._run_institution_retry(request, [wrong, second], dict(first, **{field: invented}))
                self.assertEqual(result["status"], "completed")
                [original] = [c for c in result["data"]["claims"] if c["source_id"] == "G3"]
                self.assertEqual(original["columns"], [second["heading"], second["findings"]])
                log = chat_models.GENERATION_ERROR_LOG
                visible = str(result) + (log.read_text() if log.exists() else "")
                self.assertNotIn(invented, visible)
                self.assertNotIn("82%p", visible)

    def test_survey_supplement_uses_complete_public_review_lines(self):
        raw = """---
## Overview
private header
---
## Overview
![figure](image.png)
*Figure 1: caption*
기존 방법의 문제점을 분석했다.
## Originality
<!-- hidden -->
- **차별점**: 기준선을 동일한 조건에서 처음 비교했다.
## How (Method)
~~~txt
excluded source code
~~~
- 독립된 대조군을 두었다.
## Achievement
1. **측정**: 성공률은 82%였다. 다만 표본이 작았다. 2. **비용**: 비용은 줄지 않았다.
## Limitations
- **추가 검증**:
- 외부 검증은 성공하지 않았다.
## Related Papers
excluded paper
"""
        rows = research.review_extracts(raw)
        self.assertEqual([r["label"].split(" · ")[0] for r in rows],
                         ["개요", "독창성", "연구 방법", "주요 성과", "한계"])
        for row in rows:
            self.assertIn(row["text"], raw.splitlines()[row["line"] - 1])
        self.assertEqual(rows[3]["text"], "성공률은 82%였다. 다만 표본이 작았다.")
        self.assertEqual(rows[-1]["text"], "외부 검증은 성공하지 않았다.")
        self.assertEqual(research.review_extracts(
            "## Overview\n제외 [G2] 문장\n## How\nhttps://example.com\n## Originality\n### 개인 메모\n"
            "비공개 내용입니다.\n## Results\n이메일 abc@example.com\n## Limitations\n..."), [])
        self.assertEqual(research.review_extracts("## Overview\n" + "굉장히 긴 본문" * 100), [])
        for block in ("<details>\n<summary>비공개</summary>\n## How\nHIDDEN_TOKEN\n</details>",
                      "### Internal\nHIDDEN_TOKEN", "<div hidden>\nHIDDEN_TOKEN\n</div>",
                      "정확도는 99%로 검증에\n실패했다.", "[G1, G2] 잘못된 인용입니다.",
                      "[1] 잘못된 인용입니다.", "/private/tmp/hidden-test 파일에 기록"):
            with self.subTest(block=block):
                self.assertEqual(research.review_extracts("## Overview\n"+block), [])

    def test_empty_institution_response_retains_selected_papers_without_reporting_failed_verification(self):
        from kg.test_chat import shared_runtime
        runtime = shared_runtime()
        service = ChatService(self.kg, self.papers, runtime=runtime)
        with patch.object(runtime, "generate", side_effect=chat_models.execute), \
                patch.object(chat_models, "_local", return_value=dict(status="insufficient-data", claims=[])):
            result = service.answer({"question": QUESTION})
        self.assertTrue(result["context"]["survey_supplement_only"])
        self.assertEqual([r["reason"] for r in result["presentation"]["survey_supplement"]], ["not_cited"]*3)
        self.assertNotIn("제외", result["presentation"]["verification_notice"])
        self.assertNotIn("unverified_claims",result["settings"])
        self.assertFalse(result["presentation"].get("insights"))

    def test_survey_distinguishes_excluded_from_skipped_and_search_only(self):
        from kg.test_chat import shared_runtime
        from kg import paper_refs
        runtime = shared_runtime()
        service = ChatService(self.kg, self.papers, runtime=runtime)
        valid = dict(heading="연구 소개", text="문제 정의", findings="연구 과제", significance="해석 범위",
                     evidence_id="G2.1")
        bad = dict(valid, evidence_id="G3.2", findings="확인되지 않은 수치 43%")
        with patch.object(runtime, "generate", side_effect=chat_models.execute), \
                patch.object(chat_models, "_local", side_effect=[
                    dict(status="completed", claims=[bad, valid, bad]),
                ]) as provider:
            # Two invalid paragraphs from the same passage are one excluded paper.
            result = service.answer({"question": QUESTION})
            self.assertEqual(provider.call_count, 1)
        paper_refs.enrich(self.papers, result)
        self.assertNotIn("43%", str(result))
        self.assertEqual(result["settings"]["unverified_claims"], 2)
        self.assertEqual([c["id"] for c in result["citations"]], ["G1", "G2"])
        supplementary = result["presentation"]["survey_supplement"]
        self.assertEqual([(s["id"],s["reason"]) for s in supplementary],
                         [("G3", "validation"), ("G4", "not_cited")])
        self.assertIn("bibliography", supplementary[0])
        self.assertEqual([s["text"] for s in supplementary[0]["sections"]], ["A measured result.", "Small sample."])
        self.assertFalse(supplementary[1]["sections"])
        self.assertNotIn("A measured result.", result["answer"])
        self.assertEqual(result["context"]["evidence_quality"]["cited_papers"], 1)
        self.assertEqual(len(result["presentation"]["rows"]), 1)
        self.assertFalse(result["context"]["additional_papers"])

    def test_survey_correction_cannot_cut_a_negation_from_a_heading(self):
        request, first, second = self._institution_rows()
        first = dict(first, significance="외부 검증은 성공하지 않았다.")
        source = request["params"]["sources"][1]
        source["text"] = source["text"].replace("외부 검증이 필요하다.", first["significance"])
        bad = dict(first, findings="정확도는 82%p였다.")
        result = self._run_institution_retry(request, [bad, second], dict(first, heading="외부 검증은 성공"))
        self.assertNotIn("**외부 검증은 성공**", str(result))
        self.assertEqual(result["data"]["claims"][-1]["source_id"], "G3")

    def test_survey_correction_handles_invalid_and_duplicate_ids_independently(self):
        request, first, second = self._institution_rows()
        bad = [dict(first, findings="정확도는 82%p였다."), dict(second, findings="실행 시간은 5분이었다.")]
        for other in (dict(second, evidence_id="G2.90"), dict(second, heading=""), None,
                      dict(first, heading="")):
            replies = [dict(status="completed", claims=bad), dict(status="completed", claims=[other, first])]
            with self.subTest(other=other), patch.object(chat_models, "_local", side_effect=replies):
                result = chat_models.execute(request)
                duplicate = other and other["evidence_id"] == "G2.1"
                self.assertEqual([c["source_id"] for c in result["data"]["claims"]], [] if duplicate else ["G2"])
                self.assertEqual(result["unverified_claims"], 2 if duplicate else 1)

    def test_institution_malformed_row_does_not_discard_a_verified_sibling(self):
        for field, value in (("evidence_id", "G2.404"), ("text", "분류 성능을 평가했다. [G2]"),
                             ("heading", ""), ("findings", ""), ("significance", "  ")):
            for position in (0, 1):
                request, first, second = self._institution_rows()
                rows = [second]
                rows.insert(position, dict(first, **{field: value}))
                with self.subTest(field=field, position=position), \
                        patch.object(chat_models, "_local", return_value=dict(status="completed", claims=rows)):
                    result = chat_models.execute(request)
                    self.assertEqual(result["status"], "completed")
                    [kept] = result["data"]["claims"]
                    self.assertEqual(kept["source_id"], "G3")
                    self.assertIn(second["findings"], kept["text"])
                    self.assertNotIn(first["findings"], str(result))
                    self.assertEqual(result["unverified_claims"], 1)

    def test_institution_all_unknown_passage_ids_still_raise(self):
        request, first, second = self._institution_rows()
        rows = [dict(first, evidence_id="G2.404"), dict(second, evidence_id="G9.1")]
        with patch.object(chat_models, "_local", return_value=dict(status="completed", claims=rows)), \
                self.assertRaises(chat_models.ModelError):
            chat_models.execute(request)

    def _split_institution_rows(self, provider):
        request, first, second = self._institution_rows()
        request["provider"] = provider
        if provider == "codex":
            request["settings"] = dict(effort="medium", max_output_tokens=None)
        scope, *papers = request["params"]["sources"]
        request["params"]["sources"] = [scope] + [
            dict(papers[i % 2], id=f"G{i+2}") for i in range(6)]
        return request, [dict((first, second)[i % 2], evidence_id=f"G{i+2}.1") for i in range(6)]

    def test_institution_split_retains_the_verified_section_in_either_position(self):
        for provider in ("local", "codex"):
            for missing in (0, 1):
                for failure in ("insufficient-data", "completed", "invalid"):
                    with self.subTest(provider=provider, missing=missing, failure=failure):
                        request, rows = self._split_institution_rows(provider)
                        parts = [rows[:3], rows[3:]]
                        good = dict(status="completed", claims=parts[1 - missing])
                        if failure != "invalid":
                            skipped = [dict(status=failure, claims=[])]
                        else:
                            bad = [dict(row, findings=row["findings"].replace("82%", "82%p").replace("5초", "5분"))
                                   for row in parts[missing]]
                            # Both the initial section and its single repair fail.
                            skipped = [dict(status="completed", claims=bad)] * 2
                        replies = skipped + [good] if missing == 0 else [good] + skipped
                        with patch.object(chat_models, "_" + provider, side_effect=replies) as adapter:
                            result = chat_models.execute(request)
                        self.assertEqual(adapter.call_count, len(replies))
                        self.assertEqual(result["status"], "completed")
                        self.assertEqual([c["source_id"] for c in result["data"]["claims"]],
                                         [row["evidence_id"].split(".")[0] for row in good["claims"]])
                        if failure == "invalid":
                            self.assertEqual(result["unverified_claims"], 3)
                            self.assertEqual(result["omission_reasons"], {"unit": 3})
                            self.assertNotIn("82%p", str(result))
                            self.assertNotIn("5분이었다", str(result))

    def test_institution_local_split_sums_omissions_across_sections(self):
        request, rows = self._split_institution_rows("local")
        rows[0] = dict(rows[0], findings="정확도는 82%p였다.")
        rows[1] = dict(rows[1], findings="실행 시간은 9초였다.")
        rows[4] = dict(rows[4], findings="정확도는 82%p였다.")
        replies = [dict(status="completed", claims=part)
                   for part in (rows[:3], rows[:2], rows[3:], rows[4:5])]
        with patch.object(chat_models, "_local", side_effect=replies) as adapter:
            result = chat_models.execute(request)
        self.assertEqual(adapter.call_count, 4)
        self.assertEqual([c["source_id"] for c in result["data"]["claims"]], ["G4", "G5", "G7"])
        self.assertEqual(result["unverified_claims"], 3)
        self.assertEqual(result["omission_reasons"], {"unit": 2, "value": 1})
        self.assertEqual(result["survey_excluded_ids"], ["G2", "G3", "G6"])
        self.assertNotIn("82%p", str(result))
        self.assertNotIn("9초였다", str(result))

    def test_report_in_chat_includes_dates_links_and_verified_excerpts(self):
        from kg.test_chat import shared_runtime
        runtime = shared_runtime()
        service = ChatService(self.kg, self.papers, runtime=runtime)
        rows = [dict(heading="검증", text="연구 질문", findings="결과", significance="한계",
                     evidence_id=ident) for ident in ("G2.1", "G3.2", "G4.1")]
        with patch.object(runtime, "generate", side_effect=chat_models.execute), \
                patch.object(chat_models, "_local", return_value={"status": "completed", "claims": rows}):
            result = service.answer({"question": QUESTION})
        self.assertIn("2025-02-18 · Lab blog · 소개 글", result["answer"])
        self.assertIn("2026-05-19 · Journal of Tests · 학술지 논문", result["answer"])
        self.assertIn("2026-08 · 프리프린트", result["answer"])
        self.assertEqual(result["citations"][2]["excerpt"], "A measured result.")
        self.assertEqual(result["citations"][2]["affiliations"], ["Google", "Google DeepMind"])
        self.assertEqual(result["citations"][2]["url"], "/papers/journal/index.html")
        self.assertEqual(result["answer"].count("[G1]"), 1)

    def test_partitioned_generation_keeps_local_budget_and_codex_source_boundaries(self):
        sources, _, _ = self.retrieve()
        extra = [dict(s, id=f"G{i}") for i, s in enumerate(sources[1:], 5)]
        request = dict(provider="local", model="test", institution_survey=True,
                       params=dict(sources=sources + extra, question=QUESTION),
                       settings=dict(effort="low", max_output_tokens=4096))
        calls = []

        def generate(part, system, user, schema):
            calls.append(part["settings"]["max_output_tokens"])
            rows = [dict(evidence_id=s["id"] + ".1", heading="근거", text="연구", findings="결과",
                         significance="설명") for s in part["params"]["sources"][1:]]
            return dict(status="completed", claims=rows)

        with patch.object(chat_models, "_local", side_effect=generate):
            result = chat_models.execute(request)
        self.assertEqual(calls, [2048, 2048])
        self.assertEqual([r["source_id"] for r in result["data"]["claims"]], [f"G{i}" for i in range(2, 8)])
        for provider in ("google", "anthropic", "codex"):
            remote = dict(request, provider=provider)
            self.assertEqual(list(research.sections(remote)), [remote])
        calls.clear()
        remote["settings"] = dict(effort="medium", max_output_tokens=None)
        with patch.object(chat_models, "_codex", side_effect=generate) as adapter:
            result = chat_models.execute(remote)
        self.assertEqual(calls, [None, None])
        self.assertEqual(result["generation"]["sections"], 2)
        self.assertEqual([r["source_id"] for r in result["data"]["claims"]], [f"G{i}" for i in range(2, 8)])
        groups = [[s["id"] for s in c.args[0]["params"]["sources"]] for c in adapter.call_args_list]
        self.assertEqual(groups, [["G1","G2","G3","G4"],["G1","G5","G6","G7"]])

    def test_short_request_and_small_output_caps_keep_the_regular_format(self):
        self.assertFalse(research.long_form(QUESTION + " 짧게", 10, 4096))
        self.assertFalse(research.long_form(QUESTION + " 200단어", 10, 4096))
        self.assertTrue(research.long_form(QUESTION + " 1,000단어", 10, 4096))
        self.assertFalse(research.long_form(QUESTION, 10, 1024))
        self.assertTrue(research.long_form(QUESTION, 10, None))
        self.assertFalse(research.long_form(QUESTION, 1, 8192))
        self.runtime.response = {"status": "completed", "data": {"claims": [
            {"text": "요약", "source_id": "G3", "quote": "A measured result."}]}}
        answer = self.service.answer({"question": QUESTION, "max_output_tokens": 1024})
        self.assertNotIn("institution_survey", self.runtime.requests[0])
        self.assertIn("[G3]", answer["answer"])
        self.assertIn("검색 범위", answer["answer"])

    def test_review_paths_remain_confined_and_absent_database_is_ok(self):
        self.db.unlink()
        (self.papers / "pre").symlink_to(self.kg)
        (self.kg / "review.md").write_text("## Achievement\nDo not serve")
        sources, citations, info = self.retrieve()
        self.assertEqual(info["matched_count"], 3)
        self.assertNotIn("Do not serve", str(sources))
        self.assertNotIn("url", next(c for c in citations if c["node_id"] == "n8"))

    def test_refuses_invented_citations(self):
        self.runtime.response = {"status": "completed", "data": {"claims": [
            {"source_id": "G2", "text": "A", "quote": "unsupported"}]}}
        with self.assertRaises(ChatError):
            self.service.answer({"question": QUESTION})
        self.assertIn("1,000", self.runtime.requests[0]["question"])
        self.assertEqual(len(self.runtime.requests), 1)
