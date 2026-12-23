"""Offline checks for set and time constraints before and after answer planning."""
import base64
from datetime import date
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kg import chat, test_chat, test_topic_contrast


MEETING = "ai4s-icml2026"
ARCHIVE = "ai4s+scisci"
QUESTION = f"#{MEETING}의 단백질 예측 방법은 #{ARCHIVE}의 과거 연구와 어떻게 달라졌어?"


class PlannedScopeTests(unittest.TestCase):
    set_graph = test_chat.ChatTests.set_graph

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"KG_LOCAL_EMBED": "0", "KG_LOCAL_RERANK": "0"}))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.kg, self.papers = root / "kg", root / "papers"
        self.papers.mkdir()
        self.runtime = test_chat.FakeRuntime()

    def build(self, *, version=False):
        def paper(slug, year, topics, work=None):
            return dict(kind="paper", id=slug, slug=slug, label=f"단백질 예측 {slug}",
                        work_id=work or slug, topics=topics, date=str(year))

        nodes = [dict(kind="topic", id=tag, label=tag, topic=tag)
                 for tag in (MEETING, ARCHIVE, "robotics", "robots-lab")]
        nodes.extend([
            paper("meeting", 2026, [MEETING, ARCHIVE]),
            paper("earlier", 2024, [ARCHIVE]),
            paper("previous", 2025, [ARCHIVE]),
            paper("contemporary", 2026, [ARCHIVE]),
            paper("undated", "", [ARCHIVE]),
            paper("lab", 2023, ["robots-lab", "robotics"]),
            paper("robot", 2026, ["robotics"]),
        ])
        if version:
            nodes.append(paper("preprint", 2024, [ARCHIVE], work="meeting"))
        self.set_graph(nodes, [dict(source="meeting", target="contemporary", relation="related_paper")])
        self.service = chat.ChatService(self.kg, self.papers, runtime=self.runtime)
        self.nodes = self.service.corpus._view({})["nodes"]

    def slugs(self, resolution):
        return {name: {self.nodes[k]["slug"] for k in ids} for name, ids in resolution.groups.items()}

    def test_historical_comparison_survives_refinement_and_excludes_other_versions(self):
        self.build(version=True)
        # Even explicit search terms from the planner cannot expand the comparison population.
        original = self.runtime.generate

        def generate(request):
            response = original(request)
            if request.get("answer_plan"):
                response["plan"]["queries"] = ["contemporary", "undated", "preprint", "robot"]
            else:
                response["data"]["claims"] = [
                    dict(source_id=s["id"], text=s["title"], quote=s["title"])
                    for s in request["sources"] if s["title"].startswith("단백질 예측 ")]
            return response

        self.runtime.generate = generate
        body = dict(question=QUESTION)
        planned = self.service.plan(body)
        result = self.service.answer(dict(body, plan_id=planned["plan_id"]))
        self.assertEqual(result["status"], "completed")
        note = planned["plan"]["scope_note"]
        self.assertIn("2025년까지", note)
        self.assertEqual(result["context"]["scope_note"], note)
        [planning], [answering] = self.runtime.plan_requests, self.runtime.requests
        self.assertIn("2025년까지", planning["answer_plan"]["scope"])
        expected = {"단백질 예측 meeting", "단백질 예측 earlier", "단백질 예측 previous"}
        for request in (planning, answering):
            sources = request["sources"]
            self.assertEqual({s["title"] for s in sources if s["title"].startswith("단백질 예측 ")}, expected)
            self.assertNotIn("단백질 예측 contemporary", str(sources))
        groups = {c["label"]: c["cohort"] for c in result["citations"] if c["kind"] == "paper"}
        self.assertEqual(groups.keys(), expected)
        self.assertNotEqual(groups["단백질 예측 meeting"], groups["단백질 예측 earlier"])
        self.assertEqual(groups["단백질 예측 earlier"], groups["단백질 예측 previous"])

    def test_reversed_order_and_explicit_archive_cutoff_keep_the_conference(self):
        self.build()
        q = f"#{ARCHIVE}의 2024년까지 논문과 #{MEETING}의 단백질 예측 방법을 비교해 줘"
        _, refs, context = self.service.corpus.retrieve(q, [], {})
        self.assertIn("2024년까지", context["scope_note"])
        self.assertCountEqual([r["label"] for r in refs if r["kind"] == "paper"],
                              ["단백질 예측 meeting", "단백질 예측 earlier"])

    def test_containment_without_a_time_anchor_is_not_a_history_filter(self):
        self.build()
        for first, second in (("robotics", "robots-lab"), ("robots-lab", "robotics")):
            q = f"#{first}와 #{second}의 단백질 예측 방법을 비교해 줘"
            _, refs, _ = self.service.corpus.retrieve(q, [], {})
            groups = {r["label"]: r["cohort"] for r in refs if r["kind"] == "paper"}
            self.assertEqual(set(groups), {"단백질 예측 lab", "단백질 예측 robot"})
            self.assertEqual(len(set(groups.values())), 2)

    def test_broad_comparison_does_not_need_keyword_matches_in_titles(self):
        self.build(version=True)
        for q in (f"#{MEETING} vs #{ARCHIVE} 과거", "#robots-lab와 #robotics 연구를 비교해줘"):
            with self.subTest(question=q):
                result = self.service.answer(dict(question=q))
                self.assertEqual(result["status"], "completed")
                self.assertEqual(len(result["context"]["scope_groups"]), 2)
                for call in self.runtime.calls[-2:]:
                    self.assertGreaterEqual(sum("비교 집단" in s["text"] for s in call["sources"][1:]), 2)

    def test_directional_counts_and_explicit_set_operators(self):
        self.build()
        difference = f"#{ARCHIVE} 중 #{MEETING}에 속하지 않는"
        both = f"#{ARCHIVE} #{MEETING}"
        for query, total in (
            (f"{difference} 논문은 몇 편?", 4),  # includes the undated and contemporary papers
            (f"{difference} 2024년까지 논문은 몇 편?", 1),
            (f"#{MEETING} 중 #{ARCHIVE}에 속하지 않는 논문은 몇 편?", 0),
            (f"{both} 논문 수", 5),
            (f"{both} 교집합 논문 수", 1),
            (f"{both} 두 토픽 중 하나만 속한 논문 수", 4),
        ):
            with self.subTest(query=query):
                result = self.service.plan(dict(question=query), inline_graph=True)
                self.assertEqual(result["provider"], "kg")
                self.assertEqual(result["context"]["paper_count"], total)
                self.assertIn(f"{total}편", result["answer"])
        self.assertFalse(self.runtime.calls)

    def test_explicit_followups_can_extend_and_replace_the_previous_scope(self):
        self.build(version=True)

        def count(question, *turns):
            history = [dict(role="user", content=q) for q in turns]
            history.append(dict(role="assistant", content="#robotics 2026년 논문만 조회합니다."))
            reply = self.service.plan(dict(question=question, history=history), inline_graph=True)
            self.assertEqual(reply["provider"], "kg")
            return reply["context"]["paper_count"]

        previous = f"#{ARCHIVE} #{MEETING} 논문 수"
        self.assertEqual(count("그중 교집합 논문 수", previous), 1)
        self.assertEqual(count("같은 범위에서 합집합 논문 수", previous, "그중 교집합 논문 수"), 6)
        prior = f"#{ARCHIVE}의 2025년 논문 수"
        self.assertEqual(count("그중 논문 수", prior, "그중 단백질 예측 방법은?"), 1)
        self.assertEqual(count("그중 2024년 논문 수", prior), 2)
        self.assertEqual(count("그중 2025년 논문 수", QUESTION), 1)
        self.assertEqual(count("그중 2026년 논문 수", QUESTION), 1)
        self.assertEqual(count("논문 수", prior), 8)
        self.assertEqual(count("#robotics 논문 수", prior), 2)
        self.assertEqual(count("그중 논문 수", f"#{ARCHIVE} 중 #{MEETING}에 없는 논문 수"), 5)
        self.assertFalse(self.runtime.calls)

    def test_past_cutoff_is_exclusive_even_for_single_topic_counts(self):
        self.build()
        # The archive contains one 2025 and two 2026 registrations.
        for phrase, n in (("2025년 이전", 1), ("2025년까지", 2), ("2025년 이후", 3)):
            result = self.service.plan(dict(question=f"#{ARCHIVE} {phrase} 논문 수"), inline_graph=True)
            self.assertEqual(result["context"]["paper_count"], n)

    def test_calendar_scope_without_tags_also_precedes_retrieval(self):
        self.build()
        with patch("kg.scope_context.date") as calendar:
            calendar.today.return_value = date(2026, 1, 1)
            result = self.service.plan(dict(question="작년 논문 수"), inline_graph=True)
        self.assertEqual(result["context"]["paper_count"], 1)
        self.assertIn("2025년", result["context"]["scope_note"])

    def test_plain_attachment_does_not_erase_period_in_either_pass(self):
        self.build(version=True)
        file = self.service.files.upload("context.txt", base64.b64encode(b"methods").decode())
        body = dict(question=f"#{ARCHIVE}의 2025년 단백질 예측 방법을 설명해줘", attachments=[file["id"]])
        planned = self.service.plan(body)
        answer = self.service.answer(dict(body, plan_id=planned["plan_id"]))
        self.assertEqual(answer["context"]["paper_count"], 1)
        for request in self.runtime.calls:
            self.assertEqual([s["title"] for s in request["sources"] if s["title"].startswith("단백질")],
                             ["단백질 예측 previous"])

    def test_focus_year_does_not_become_global_even_in_a_specific_question(self):
        self.build(version=True)
        for q in (f"#{MEETING}의 2026년 연구를 #{ARCHIVE}의 과거 단백질 예측 방법과 비교해 줘",
                  f"#{ARCHIVE} 2025년까지 연구와 #{MEETING} 2026년 이후 단백질 예측 방법의 차이점은?",
                  f"#{MEETING}에서 발표된 2026년 논문과 #{ARCHIVE} 2025년까지 논문의 단백질 예측 방법을 비교해 줘",
                  f"#{MEETING}의 2026년에 발표된 연구와 #{ARCHIVE}의 과거 논문 비교",
                  f"#{MEETING} vs #{ARCHIVE} 과거"):
            with self.subTest(q=q):
                resolved = self.service.corpus.resolve_scope(q, [], {}, ())
                self.assertEqual(self.slugs(resolved), {MEETING: {"meeting"}, ARCHIVE: {"earlier", "previous"}})
                _, refs, context = self.service.corpus.retrieve(q, [], {})
                self.assertEqual(context["scope_groups"], {"#" + MEETING: 1, "#" + ARCHIVE: 2})
                self.assertEqual({self.nodes[r["node_id"]]["slug"] for r in refs if r["kind"] == "paper"},
                                 {"meeting", "earlier", "previous"})

    def test_conference_year_is_independent_of_later_publication(self):
        self.build(version=True)
        with patch.object(chat.research, "_metadata", return_value={"meeting": ("2027", "ICML 2026", "conferencePaper")}):
            resolved = self.service.corpus.resolve_scope(QUESTION, [], {}, ())
            self.assertEqual(resolved.cutoff, 2026)
            self.assertEqual(self.slugs(resolved), {MEETING: {"meeting"}, ARCHIVE: {"earlier", "previous"}})

    def test_followup_may_select_only_one_side(self):
        self.build(version=True)
        for year, slug in ((2025, "previous"), (2026, "meeting")):
            query = f"그중 {year}년 단백질 예측 논문 찾아줘"
            for plan in (None, {"queries": ["preprint", "contemporary"]}):
                _, refs, context = self.service.corpus.retrieve(query, [dict(role="user", content=QUESTION)], {},
                                                               specialized=False, plan=plan)
                self.assertNotIn("plan_error", context)
                self.assertEqual([self.nodes[r["node_id"]]["slug"] for r in refs if r["kind"] == "paper"], [slug])

    def test_publication_can_follow_conference_but_venue_must_agree(self):
        case = test_topic_contrast.TopicContrastTests()
        self.addCleanup(case.doCleanups)
        case.fixture()
        original = chat.research._metadata
        for venue, expected in (("NeurIPS", 2), ("NeurIPS 2026", 1)):
            def later(root, slugs):
                return {**original(root, slugs), "protein": ("2026-01-01", venue, "conferencePaper")}
            with patch.object(chat.research, "_metadata", later):
                reply = case.direct(test_topic_contrast.QUESTION)
                self.assertEqual(reply["context"]["comparison_counts"], [expected, 2])

    def test_one_sided_planning_cannot_produce_a_comparison(self):
        self.build()
        self.runtime.plan_response = dict(status="completed", plan={**test_chat.DEFAULT_PLAN, "keep": ["G2"]})
        result = self.service.answer(dict(question=QUESTION))
        self.assertEqual(result["status"], "insufficient-data")
        self.assertIn("비교할 수 없습니다", result["answer"])
        self.assertFalse(self.runtime.requests)
