"""Synthetic KG-only checks for conference versus historical topic comparisons."""
import base64
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from kg.build_knowledge_graph import browser_views
from kg.chat import ChatService, ChatError
from kg import chat_models, field_comparison, inquiry, landscape, topic_contrast
from kg.test_chat import FakeRuntime


CURRENT = "ai4s-neurips2025"
HISTORY = "ai4s+scisci"
QUESTION = "AI for Science 논문은 과거 자료와 비교해 연구 분야 전반에 어떤 차이점이 있나요?"


class TopicContrastTests(unittest.TestCase):
    def fixture(self, *, history=True):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        kg, papers = root / "kg", root / "docs/papers"
        kg.mkdir()
        papers.mkdir(parents=True)
        (root / ".cache").mkdir()
        nodes = [dict(id="topic:" + tag, kind="topic", label=tag, topic=tag) for tag in (CURRENT, HISTORY)]
        records = []

        def paper(slug, title, topic, date, venue, *, work=None, header="", both=False):
            topics = [CURRENT, HISTORY] if both else [topic]
            nodes.append(dict(id=slug, kind="paper", label=title, slug=slug, topics=topics,
                              work_id="work:" + (work or slug)))
            kind = "conferencePaper" if topic == CURRENT else "journalArticle"
            records.append((slug, date, venue, kind))
            folder = papers / slug
            folder.mkdir()
            (folder / "text.md").write_text(header)
            (folder / "review.md").write_text(f"## Essence\n{title} 연구의 검증 방법을 제시했다.\n")

        paper("protein", "Protein structure prediction", CURRENT, "2025-11-01", "NeurIPS", both=True)
        paper("weather", "Weather forecasting", CURRENT, "2025", "NeurIPS Workshop")
        paper("weather-copy", "Weather forecasting", CURRENT, "2025", "NeurIPS Workshop", work="weather")
        paper("pending", "Crystal growth", CURRENT, "2025", "NeurIPS", header="Submitted to NeurIPS 2025")
        paper("unconfirmed", "Crystal stability", CURRENT, "2025", "")
        paper("earlier", "Protein folding", CURRENT, "2024", "NeurIPS")
        paper("unrelated", "Text translation", CURRENT, "2025", "NeurIPS")
        if history:
            paper("old-protein", "Protein dynamics", HISTORY, "2024-01-01", "Science")
            paper("old-crystal", "Crystal design", HISTORY, "2024-12-31", "Nature")
            paper("old-copy", "Crystal design", HISTORY, "2024-12-31", "Nature", work="old-crystal")
        paper("same-year", "Weather nowcasting", HISTORY, "2025-01-01", "Science")
        paper("later", "Weather extremes", HISTORY, "2026", "Science")
        paper("undated", "Weather systems", HISTORY, "", "Science")
        paper("other", "Language models", HISTORY, "2024", "Science")

        with closing(sqlite3.connect(root / ".cache/bibliography.sqlite3")) as db:
            db.execute("CREATE TABLE papers(slug, publication_date, journal_name, document_type)")
            db.executemany("INSERT INTO papers VALUES (?,?,?,?)", records)
            db.commit()
        graph = dict(nodes=nodes, edges=[], metadata=dict(schema_version=1, generated_at="test",
                     warnings=[], inputs={"paper_count": len(records)}))
        catalog, _ = browser_views(graph)
        (kg / "catalog.json").write_text(json.dumps(catalog))
        (kg / "graph.json").write_text(json.dumps(graph))
        self.runtime = FakeRuntime()
        self.service = ChatService(kg, papers, runtime=self.runtime)

    def direct(self, question, *, reverse=False):
        first, second = (HISTORY, CURRENT) if reverse else (CURRENT, HISTORY)
        body = {"question": f"#{first} #{second} {question}"}
        with patch.dict(os.environ, {"KG_LOCAL_EMBED": "0", "KG_LOCAL_RERANK": "0"}), \
                patch.object(self.runtime, "config", side_effect=AssertionError("unexpected provider access")):
            result = self.service.plan(body, inline_graph=True)
        self.assertFalse(self.runtime.calls)
        self.assertEqual((result["provider"], result["status"]), ("kg", "completed"))
        self.assertNotIn("plan_id", result)
        return result

    def test_annual_screen_reuses_only_unchanged_reviews_across_topic_scopes(self):
        self.fixture()
        corpus = self.service.corpus
        question = "2025년과 2026년 AI for Science 연구 동향은 어떻게 달라졌어?"

        def compare(prefix=""):
            return corpus.retrieve(prefix + question, [], {}, allow_embeddings=False)[2]

        first = compare()
        self.assertEqual(first["retrieval"], "year-contrast")
        self.assertEqual(first["year_counts"]["2026"], 1)
        with patch.object(landscape, "_sections", side_effect=AssertionError("duplicate review parsing")):
            self.assertEqual(first, compare())
            restricted = compare(f"#{CURRENT} ")
            self.assertEqual(restricted["year_counts"]["2026"], 0)
            self.assertLess(restricted["year_counts"]["2025"], first["year_counts"]["2025"])
            self.assertEqual(first, compare())

        path = corpus.papers_root / "later" / "review.md"
        stamp = path.stat().st_mtime_ns
        replacement = path.with_suffix(".new")
        replacement.write_text(path.read_text().replace("Essence", "Private"))
        os.utime(replacement, ns=(stamp, stamp))
        replacement.replace(path)
        self.assertEqual(compare()["year_counts"]["2026"], 0)

        with closing(sqlite3.connect(corpus.root.parent / ".cache/bibliography.sqlite3")) as db:
            db.execute("UPDATE papers SET publication_date='2026' WHERE slug='same-year'")
            db.commit()
        self.assertEqual(compare()["year_counts"]["2026"], 1)

    def test_deeper_answer_preserves_both_populations_and_uses_only_original_examples(self):
        self.fixture()
        initial = self.direct(QUESTION)
        original = f"#{CURRENT} #{HISTORY} {QUESTION}"
        question = original + "\n\n두 자료의 검증 방식과 한계를 더 깊게 조사해 줘."
        body = dict(question=question, deepen=original)
        candidates = []
        plan = self.service.plan(body, inline_graph=True, on_candidates=candidates.extend)
        self.assertEqual(plan["plan"]["route"], "topic-contrast")
        self.assertEqual(candidates[1:], initial["citations"][1:])
        self.assertFalse(self.runtime.calls)
        def compare(request):
            self.runtime.requests.append(request)
            self.assertTrue(request["inquiry"]["select_sentences"])
            self.assertEqual(request["inquiry"]["kind"], "topic-contrast")
            request["params"]["sources"] = request["sources"]
            claim = dict(axis="검증 방식", id0="A1", id1="B1")
            data = inquiry.cited(dict(status="completed", claims=[claim]), request)
            with self.assertRaises(ValueError):
                inquiry.cited(dict(status="completed", claims=[dict(claim, conclusion="99% 향상")]), request)
            with self.assertRaises((KeyError, ValueError)):
                inquiry.cited(dict(status="completed", claims=[dict(claim, id0="B1")]), request)
            return dict(status="completed", data=data)
        self.runtime.generate = compare
        result = self.service.answer(dict(body, plan_id=plan["plan_id"]))
        self.assertFalse(self.runtime.plan_requests)
        self.assertEqual(question, self.runtime.requests[0]["params"]["question"])
        self.assertEqual(result["context"]["comparison_counts"], [2, 2])
        self.assertIn("50.0%p 높습니다", result["answer"])
        row = result["presentation"]["rows"][0]
        cited = {paper["id"]: paper for paper in result["citations"]}
        for name, text, ref in zip(result["presentation"]["columns"][1:], row["cells"][1:], row["refs"]):
            self.assertEqual(cited[ref]["cohort"], name)
            self.assertIn(text, cited[ref]["excerpt"])
        self.assertNotIn("direct_answer", result["context"])
        self.assertNotIn("direct_presentation", result["context"])
        for change in ({"deepen": True}, {"deepen": "다른 질문"}, {"provider": "kg"}, {"web_search": True}):
            with self.assertRaises(ChatError):
                self.service.plan(dict(body, **change))

    def test_topic_order_does_not_change_the_cohorts_or_share_differences(self):
        self.fixture()
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                result = self.direct(QUESTION, reverse=reverse)
                self.assertEqual(result["context"]["retrieval"], "topic-contrast")
                lead = result["answer"].split("\n\n")[0]
                self.assertIn("50.0%p 높습니다", lead)
                self.assertIn("50.0%p 낮습니다", lead)
                self.assertEqual(lead.count("[G1]"), 3)
                self.assertIn("증감을 판단할 수 없습니다", lead)
                table = result["presentation"]
                self.assertEqual(table["columns"], ["연구 분야", "NeurIPS 2025", "과거 자료", "비중 차이"])
                self.assertEqual(len(table["rows"]), 3)
                cells = {row["cells"][0]: row["cells"][1:] for row in table["rows"]}
                self.assertEqual(cells["기상과 지구과학"], ["1편 (50.0%)", "0편 (0.0%)", "+50.0%p"])
                self.assertEqual(cells["재료와 화학 설계"], ["0편 (0.0%)", "1편 (50.0%)", "-50.0%p"])
                self.assertEqual(cells["분자와 생명과학"][:2], ["1편 (50.0%)", "1편 (50.0%)"])
                self.assertRegex(cells["분자와 생명과학"][2], r"^\+?0\.0%p$")
                self.assertTrue(all(row["refs"] == ["G1"] for row in table["rows"]))
                aggregate, *examples = result["citations"]
                self.assertEqual(aggregate["id"], "G1")
                self.assertIn("2편", aggregate["excerpt"])
                self.assertTrue(result["answer"])
                labels = {item["label"] for item in examples}
                recent = {"Protein structure prediction", "Weather forecasting"}
                past = {"Protein dynamics", "Crystal design"}
                self.assertTrue(labels & recent and labels & past)
                self.assertLessEqual(labels, recent | past)
                self.assertEqual(len(labels), len(examples))

    def test_no_earlier_science_papers_reports_missing_comparison(self):
        self.fixture(history=False)
        result = self.direct(QUESTION)
        self.assertEqual(result["context"]["retrieval"], "topic-contrast")
        self.assertIn("비교할 수 없습니다", result["answer"])

    def test_overlap_count_keeps_the_registry_route(self):
        self.fixture()
        result = self.direct("두 토픽의 공통 논문 수")
        self.assertEqual(result["context"]["retrieval"], "registry-count")
        self.assertEqual(result["context"]["paper_count"], 1)
        self.assertIn("1편", result["answer"])

    def test_explicit_archive_cutoff_uses_only_attached_science_links(self):
        self.fixture()
        html = """<p>A. Natural/Applied Science 1편</p><h3>Knowledge Discovery 1편</h3>
                  <a href='/papers/protein/'>Protein</a>
                  <h2>B. Robotics &amp; Computer Science</h2><h3>시스템·방법 1편</h3>
                  <a href='/papers/weather/'>Weather</a>"""
        attached = self.service.files.upload("conference.html", base64.b64encode(html.encode()).decode())
        question = (f"첨부파일에 의하면, #{CURRENT} 에서 발표된 AI for Science 연구 내용들과, "
                    f"#{HISTORY} 의 2025년 이전 논문들과의 차이점은?")
        for expression in ("2025년 이전", "2024년까지"):
            req = dict(question=question.replace("2025년 이전", expression), attachments=[attached["id"]])
            result = self.service.plan(req, inline_graph=True)
            context = result["context"]
            self.assertEqual(result["provider"], "kg")
            self.assertEqual(context["comparison_counts"], [1, 2])
            self.assertEqual(context["cutoff_year"], 2025)
            self.assertEqual(context["listed_matches"], 1)
            self.assertIn("2024년까지", result["answer"])
            self.assertNotIn("Weather forecasting", result["answer"])
        self.assertFalse(self.runtime.calls)
        files = self.service.files.get([attached["id"]])
        q = question.replace(f"#{CURRENT}", "").replace(f"#{HISTORY}", "")
        self.assertIsNone(topic_contrast._attached_scope(q, [CURRENT], files))
        self.assertIsNone(topic_contrast._attached_scope(q, [CURRENT, HISTORY], files * 2))
        self.assertIsNone(topic_contrast._attached_scope(q + " 기상 예측", [CURRENT, HISTORY], files))
        files[0]["text"] = files[0]["text"].replace("Science 1편", "Science 2편")
        self.assertIsNone(topic_contrast._attached_scope(q, [CURRENT, HISTORY], files))

    def test_attached_science_comparison_uses_past_and_complete_outline(self):
        self.fixture()
        html = ("<p>A. Natural/Applied Science 5편 · B. Robotics &amp; Computer Science 1편</p>"
                "<h3>Knowledge Discovery 5편</h3>"
                + "x" * 100_001
                + "".join(f"<a href='/papers/{slug}/'>{slug}</a>"
                          for slug in ("protein", "pending", "unconfirmed", "earlier", "unrelated", "protein"))
                + "<h2>B. Robotics &amp; Computer Science</h2><a href='/papers/weather/'>Weather</a>")
        attached = self.service.files.upload("AI4S_list.html", base64.b64encode(html.encode()).decode())
        question = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
                    "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.")
        req = dict(question=question, attachments=[attached["id"]], provider="google")
        with patch.object(self.runtime, "config", side_effect=AssertionError("unexpected provider access")):
            result = self.service.plan(req, inline_graph=True)
        self.assertEqual((result["provider"], result["status"]), ("kg", "completed"))
        self.assertFalse(self.runtime.calls)
        context = result["context"]
        self.assertEqual(context["retrieval"], "topic-contrast")
        self.assertEqual(context["cutoff_year"], 2025)
        self.assertIn("2024년까지", result["answer"])
        self.assertEqual(context["comparison_counts"], [1, 2])
        self.assertEqual(context["listed_matches"], 5)
        self.assertEqual(context["attachments"], [dict(name="AI4S_list.html", chars=attached["chars"],
                                                       partial=True, listed_count=5)])
        self.assertEqual(context["listed_exclusions"],
                         {"투고·심사": 1, "발표 미확인": 1, "학회·연도 조건 미충족": 1, "분야 미확인": 1})
        # The archive also contains an unclassified paper. Do not charge it to the meeting list.
        self.assertEqual(context["screening"]["분야 미확인"], 2)
        self.assertIn("분야 미확인 1편", result["answer"])
        exclusions = context["answer_scope"]["exclusions"]
        self.assertIn("학회 자료 · 분야 미확인 1편", exclusions)
        self.assertIn("과거 자료 · 분야 미확인 1편", exclusions)
        self.assertNotIn("분야 미확인 2편", exclusions)
        self.assertIn("투고·심사 1편", exclusions)
        self.assertNotIn("Weather forecasting", result["answer"])

    def test_emerging_examples_with_file_and_continuation_skip_the_provider(self):
        self.fixture()
        html = ("<p>Natural/Applied Science 2편 · Robotics &amp; Computer Science</p>"
                "<h2>바이오 Bio</h2><h3>Knowledge Discovery 1편</h3><h4>실험 1편</h4>"
                "<a href='/papers/protein/'>Protein</a>"
                "<h2>기상 Climate</h2><h3>Knowledge Discovery 1편</h3><h4>실험 1편</h4>"
                "<a href='/papers/weather/'>Weather</a>")
        doc = self.service.files.upload("AI4S_list.html", base64.b64encode(html.encode()).decode())
        original = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
                    "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.")
        follow = "논문 편수보다 세부 분류별로 연구 내용면에서 과거에 등장하지 않던 연구가 새롭게 등장한 사례를 정리해줘"
        body = dict(provider="google", attachments=[doc["id"]])
        with patch.object(self.runtime, "config", side_effect=AssertionError("unexpected provider access")):
            first = self.service.plan(dict(body, question=original), inline_graph=True)
            for kwargs in (dict(question=follow, continuation_id=first["continuation_id"]),
                           dict(question=original + "\n\n" + follow),
                           dict(question=follow, history=[dict(role="user", content=original),
                                                          dict(role="assistant", content="다른 주제")])):
                result = self.service.plan(dict(body, **kwargs), inline_graph=True)
                self.assertEqual(result["provider"], "kg")
                context = result["context"]
                self.assertEqual(context["comparison_counts"], [2, 2])
                self.assertEqual(context["cutoff_year"], 2025)
                self.assertNotIn("field_pairs", context)
                self.assertEqual(context["emerging"]["candidates"], ["날씨 예측"])
                self.assertEqual([c["label"] for c in result["citations"] if c["kind"] == "paper"],
                                 ["Weather forecasting"])
                self.assertIn(result["citations"][1]["excerpt"], result["answer"])
                self.assertIn("학계 최초", result["answer"])
                self.assertIn("신규 세부 연구 사례", result["presentation"]["report_title"])
                self.assertEqual(result["presentation"]["rows"][0]["refs"], ["G1", "G2"])
                self.assertEqual(result["presentation"]["rows"][0]["cells"],
                                 ["기상 › Knowledge Discovery › 실험", "날씨 예측", "Weather forecasting"])
        self.assertFalse(self.runtime.calls)

    def test_emerging_archive_veto_includes_secondary_labels_and_omits_other_topics(self):
        from kg import emergence
        view = {"nodes": {}, "adjacent": {}, "view_nodes": {"a", "b"}}

        def add(key, label, topic=HISTORY):
            sid = f"{topic}-{label}"
            view["nodes"][sid] = dict(label=label, topic=topic)
            view["adjacent"].setdefault(key, []).append(dict(relation="subcategory", target=sid))

        def paper(key):
            view["nodes"][key] = {}
            return dict(id=key, sub="다른 체계", title="Example", url="", year="2025",
                        content=("실제 리뷰에서 가져온 문장입니다.", "", "", ""))

        now, past = [paper("a")], [paper("b")]
        add("a", "shared")
        add("a", "new")
        add("a", "already known")
        add("a", "unrelated", CURRENT)
        add("b", "historical")
        add("b", "shared")
        add("c", "already known")
        add("c", "new", CURRENT)

        def compare():
            return emergence.compare(view, dict(cutoff_year=2025), now, past, ("학회", "과거"),
                                     [dict(text="비교 기준")], [dict(id="G1")], "신규 주제", HISTORY,
                                     {"b", "c"}, review_sentence=field_comparison.review_sentence)

        _, citations, result = compare()
        self.assertEqual(result["emerging"]["candidates"], ["new"])
        self.assertEqual(result["emerging"]["excluded_seen"], ["already known"])
        self.assertIn("1개", result["direct_answer"].split(".")[0])
        self.assertIn("분류 2개", result["direct_answer"])
        self.assertEqual(citations[1]["node_id"], "a")
        add("b", "new")
        _, citations, result = compare()
        self.assertEqual(result["emerging"]["candidates"], [])
        self.assertIn("0개", result["direct_answer"].split(".")[0])
        self.assertEqual(len(citations), 1)
        view["adjacent"]["b"] = []
        _, citations, result = compare()
        self.assertIn("판정하지 않았습니다", result["direct_answer"])
        self.assertEqual(len(citations), 1)

    def test_conversation_keeps_file_cutoff_and_compares_within_fields_across_turns(self):
        self.fixture()
        html = ("<p>Natural/Applied Science 1편 · Robotics &amp; Computer Science</p>"
                "<h3>Knowledge Discovery 1편</h3><a href='/papers/protein/'>Protein</a>")
        doc = self.service.files.upload("AI4S_list.html", base64.b64encode(html.encode()).decode())
        original = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
                    "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.")
        body = dict(question=original, attachments=[doc["id"]], provider="local")
        answer = self.service.plan(body, inline_graph=True)
        self.assertEqual(answer["context"]["comparison_counts"], [1, 2])
        original_token = answer["continuation_id"]
        follow = "비중보다 연구 분야별 내용면에서의 차이를 설명해줘"
        with self.assertRaisesRegex(ChatError, "다시 첨부"):
            self.service.plan(dict(question=follow, continuation_id=original_token))

        def respond(request):
            request["params"]["sources"] = request["sources"]
            request["settings"] = dict(effort="low", max_output_tokens=4096)
            request["model"] = chat_models.MODELS["local"]
            _, prompt, schema = chat_models.prompt_for(request)
            self.assertNotIn("Robotics", prompt)
            self.assertNotIn("Weather", prompt)
            self.assertNotIn("비중 차이", prompt)
            self.assertEqual(schema["required"], ["F1"])
            with patch.object(chat_models, "_local", return_value={"F1": "정확도가 99% 상승했다."}):
                return chat_models.execute(request)
        self.runtime.generate = respond
        for text, counts in ((follow, [1, 2]), ("그중 생명과학만", [1, 1]), ("다시 전체 분야로 넓혀줘", [1, 2])):
            # Only the server-issued handle is available. No fabricated chat transcript.
            request = dict(body, question=text, continuation_id=answer["continuation_id"])
            plan = self.service.plan(request, inline_graph=True)
            self.assertIn("앞선 비교", plan["plan"]["scope_note"])
            answer = self.service.answer(dict(request, plan_id=plan["plan_id"]))
            self.assertEqual(answer["context"]["comparison_counts"], counts)
            self.assertEqual(answer["context"]["listed_count"], 1)
            self.assertEqual(answer["context"]["cutoff_year"], 2025)
            self.assertNotIn("99%", str(answer))
            self.assertIn("리뷰 문장만", answer["answer"])
            row, = answer["presentation"]["rows"]
            self.assertEqual(row["refs"], ["G2", "G3"])
            self.assertIn("Protein structure prediction", row["cells"][1])
            self.assertIn("Protein dynamics", row["cells"][2])
            self.assertEqual([ref["excerpt"] for ref in answer["citations"][1:]], row["cells"][1:3])
        self.assertNotIn("continuation_id", str(answer["context"]))

    def test_pivot_resumes_saved_cohorts_after_history_rolls_over_and_restricts_planner(self):
        self.fixture()
        html = ("<p>Natural/Applied Science 1편 · Robotics &amp; Computer Science</p>"
                "<h3>Knowledge Discovery 1편</h3><a href='/papers/protein/'>Protein</a>")
        doc = self.service.files.upload("AI4S_list.html", base64.b64encode(html.encode()).decode())
        question = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
                    "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.")
        body = dict(attachments=[doc["id"]], provider="local")
        result = self.service.plan(dict(body, question=question), inline_graph=True)
        token = result["continuation_id"]
        self.assertNotIn("_comparison", result)
        pivot = "편수 말고, 분야별로 내용별로 NeurIPS2025에서의 변화 지점을 짚어줘."
        original = self.runtime.generate

        def respond(request):
            if request.get("answer_plan") or not request.get("inquiry"):
                return original(request)
            self.assertIn("field_pairs", request["inquiry"])
            request["params"]["sources"] = request["sources"]
            request["settings"] = dict(effort="low", max_output_tokens=4096)
            request["model"] = chat_models.MODELS["local"]
            with patch.object(chat_models, "_local", return_value={"F1": "정확도는 99%로 향상됐다."}):
                return chat_models.execute(request)

        self.runtime.generate = respond
        for follow in [pivot, "그중 생명과학만"] + ["분야별 연구 방법을 비교해줘"] * 21 + [pivot]:
            req = dict(body, question=follow, continuation_id=result["continuation_id"])
            result = self.service.answer(req)
            self.assertEqual(result["context"]["retrieval"], "topic-contrast")
            self.assertNotIn("99%", str(result))
            self.assertNotIn("_comparison", result)
        self.assertEqual(result["context"]["comparison_counts"], [1, 1])
        self.assertFalse(self.runtime.plan_requests)
        # A specific subject still needs a plan. Even a plan asking for the entire
        # collection cannot reintroduce excluded papers or the unfiltered file.
        for branch, sizes in ((token, [1, 2]), (result["continuation_id"], [1, 1])):
            req = dict(body, continuation_id=branch, question="편수 말고 Protein 연구에 쓰인 모델 구조를 분석해줘")
            planned = self.service.plan(req, inline_graph=True)
            self.assertIn("앞선 비교", planned["plan"]["scope_note"])
            reply = self.service.answer(dict(req, plan_id=planned["plan_id"]))
            self.assertEqual(list(reply["context"]["scope_groups"].values()), sizes)
            self.assertEqual(reply["context"]["paper_count"], sum(sizes))
            for request in (self.runtime.plan_requests[-1], self.runtime.requests[-1]):
                for word in ("Weather forecasting", "Robotics & Computer Science", "첨부파일:", "Language models"):
                    self.assertNotIn(word, str(request["sources"]))

    def test_named_attachment_subset_precedes_kg_classification_within_comparison(self):
        self.fixture()
        # The list places a paper without a KG field in 소재 and a protein paper in 화학.
        # Only one of the two 소재 entries meets the prior publication criteria.
        html = ("<p>Natural/Applied Science 3편 · Robotics &amp; Computer Science</p>"
                "<h2>소재 Materials 2편</h2><h3>Knowledge Discovery 2편</h3>"
                "<a href='/papers/unrelated/'>Text translation</a>"
                "<a href='/papers/pending/'>Crystal growth</a>"
                "<h2>화학 Chemistry 1편</h2><h3>AI Scientist 1편</h3>"
                "<a href='/papers/protein/'>Protein</a>")
        doc = self.service.files.upload("list.html", base64.b64encode(html.encode()).decode())
        original = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
                    "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.")
        history = [dict(role="user", content=x) for x in (original, "논문의 편수보다 내용면에서 NeurIPS 발표들의 발전 상황들을 정리해줘")]
        result = self.service.plan(dict(question="소재 분야만 한정해서 NeurIPS2025 이전 대비 이후 발전된 내용을 정리해봐",
                                        attachments=[doc["id"]], provider="local", history=history), inline_graph=True)
        context = result["context"]
        self.assertEqual(context["retrieval"], "topic-contrast")
        self.assertEqual(context["listed_categories"], {"소재": 2})
        self.assertEqual(context["listed_exclusions"], {"투고·심사": 1})
        self.assertEqual(context["comparison_counts"], [1, 1])
        self.assertNotIn("Protein", result["answer"])
        self.assertIn("리뷰 문장이 부족", result["answer"])
        req = dict(question="편수 말고 소재 분야에서 배터리 수명 예측에 쓰인 모델 구조를 분석해줘",
                   attachments=[doc["id"]], provider="local", history=history)
        plan = self.service.plan(req, inline_graph=True)
        self.assertIn("선택한 분야는 소재", plan["plan"]["scope_note"])
        self.assertIn("배터리 수명", self.runtime.plan_requests[-1]["answer_plan"]["question"])
        final = self.service.answer(dict(req, plan_id=plan["plan_id"]))
        self.assertEqual(list(final["context"]["scope_groups"].values()), [1, 1])
        self.assertEqual(final["status"], "insufficient-data")
        self.assertNotIn("Protein", final["answer"])

    def test_more_references_and_new_subject_reuse_comparison_without_stale_field(self):
        from kg import chat, retrieval
        for lab in ("자율실험실", "자율 실험실"):
            terms = retrieval.comparison_subject_terms(f"이번에는 {lab} 연구를 비교해줘", chat._terms)
            self.assertTrue({"자율실험실", "자율 실험실", "autonomous lab", "self-driving lab"}.issubset(terms))
            self.assertFalse({"이번", "비교", "연구", "실험실"}.intersection(terms))
        self.fixture()
        html = ("<p>Natural/Applied Science 2편 · Robotics &amp; Computer Science</p>"
                "<h2>소재 Materials 1편</h2><h3>Knowledge Discovery 1편</h3><a href='/papers/protein/'>Protein</a>"
                "<h2>기상 Weather 1편</h2><h3>Knowledge Discovery 1편</h3><a href='/papers/weather/'>Climate</a>")
        doc = self.service.files.upload("list.html", base64.b64encode(html.encode()).decode())
        turns = [f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
                 "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.",
                 "논문 편수 말고, 분야별로 어떤 변화가 있었는지 연구내용 변화를 말해줘",
                 "이 중에서 소재 분야를 집중해서 자세하게 설명해줘.",
                 "레퍼런스를 풍부하게 더 자세하게 알려줘", "이번에는 자율실험실 연구를 비교해줘"]
        for i, counts in ((3, [1, 1]), (4, [2, 2])):
            req = dict(question=turns[i], provider="local", attachments=[doc["id"]],
                       history=[dict(role="user", content=x) for x in turns[:i]])
            plan = self.service.plan(req, inline_graph=True)
            self.assertIn("앞선 비교", plan["plan"]["scope_note"])
            self.assertEqual("선택한 분야는 소재" in plan["plan"]["scope_note"], i == 3)
            self.assertIn(turns[i], self.runtime.plan_requests[-1]["answer_plan"]["question"])
            result = self.service.answer(dict(req, plan_id=plan["plan_id"]))
            self.assertEqual(list(result["context"]["scope_groups"].values()), counts)
            self.assertEqual(result["context"].get("selected_fields", []), ["소재"] if i == 3 else [])
            self.assertNotIn("첨부파일:", str(self.runtime.plan_requests[-1]["sources"]))
            if result["status"] == "completed":
                self.assertIn("각 집단에서 제공한 KG 근거만", self.runtime.requests[-1]["question"])

    def test_field_contrast_requires_evidence_for_each_sentence(self):
        pair = {"G2": "태풍을 예측했다.", "G3": "강우를 추정했다."}
        self.assertTrue(field_comparison._safe("태풍을 예측했다. 강우를 추정했다.", pair))
        for text in ("다른 결과를 보였다.", "태풍을 예측했다. 전체 연구에서 정확도가 두 배 높아졌다.",
                     "강우를 추정했다. 오차가 21% 줄었다."):
            with self.subTest(text=text):
                self.assertFalse(field_comparison._safe(text, pair))

    def test_attached_category_keeps_narrower_and_negative_requests_out(self):
        files = [dict(text="Natural/Applied Science 1편, Robotics & Computer Science",
                      outline=[dict(path=["AI Scientist 1편"], href="/papers/protein/")])]
        topics = [CURRENT, HISTORY]
        question = "첨부된 목록의 A. Natural / Applied Science 논문만 대상으로 과거 연구와 비교해 줘"
        for past, cutoff in (("과거", 2025), ("2023년까지", 2024)):
            self.assertEqual(topic_contrast._attached_scope(question.replace("과거", past), topics, files)[1], cutoff)
        for other in (question.replace("Natural / Applied Science", "Robotics & Computer Science"),
                      question.replace("과거", "최근 3년"), question.replace("과거", "2025년까지"),
                      question.replace("과거", ""), question.replace("과거", "과거 기상 예측"),
                      question.replace("만 대상으로", "으로 한정하지 말고"),
                      question.replace("비교해 줘", "비교하지 말고 요약해 줘")):
            with self.subTest(other=other):
                self.assertIsNone(topic_contrast._attached_scope(other, topics, files))

    def test_interleaved_tags_and_workshop_filter(self):
        self.fixture()
        question = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용과 "
                    f"#{HISTORY} 에 수록된 과거 논문들의 차이점은?")
        with patch.object(self.runtime, "config", side_effect=AssertionError("no model")):
            reply = self.service.plan(dict(question=question, provider="google"), inline_graph=True)
        self.assertEqual(reply["context"]["comparison_counts"], [2, 2])
        self.assertEqual(reply["provider"], "kg")
        result = self.direct("AI4S 워크숍 논문만 과거 자료와 비교해줘")
        self.assertEqual(result["context"]["comparison_counts"], [1, 2])
        self.assertNotIn("Protein structure prediction", str(result["citations"]))

    def test_specific_requests_never_receive_a_whole_field_comparison(self):
        for question in ("AI4S 기상 예측에서 과거와 차이점은?", "AI4S를 2023년 이전 논문과 비교",
                         "AI4S 본회의와 워크숍을 과거와 비교", "AI4S 연구의 차이는?",
                         "AI4S 논문의 과거 성능을 비교해 줘", "AI4S 과거 연구와 비교하지 말고 설명해"):
            self.assertIsNone(topic_contrast._scope(question, [CURRENT, HISTORY]), question)
        self.fixture()
        req = dict(question=f"#{CURRENT} #{HISTORY} " + QUESTION, provider="kg", web_search=True)
        with self.assertRaises(ChatError):
            self.service.plan(req, inline_graph=True)
