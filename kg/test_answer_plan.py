"""Plan-first answers: schema, validation, retrieval, service flow, the plan endpoint and the worker branch.

Nothing here calls a model, the network or a production log."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kg import answer_plan, chat, chat_models as models
from kg.chat import ChatError, ChatService, GraphCorpus
from kg.test_chat import ChatTests, FakeRuntime, RecordingChat, fake_config


def plan_of(**overrides):
    plan = {"goal": "센서 연구의 현황을 답한다.", "answer_form": "현황·목록", "keep": [], "checks": ["정의와 범위"],
            "queries": ["bolometer array"], "outline": [{"heading": "핵심 답", "focus": "확인한 연구를 요약한다."}]}
    return {**plan, **overrides}


PLAN_HEADER = "답변 계획(서버가 근거를 검토해 답변 전에 세운 계획이며 근거가 아님)"


class PromptAndValidationTests(unittest.TestCase):
    def test_schema_is_strict_everywhere(self):
        schema = answer_plan.SCHEMA
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(set(schema["required"]), set(schema["properties"]))
        item = schema["properties"]["outline"]["items"]
        self.assertIs(item["additionalProperties"], False)
        self.assertEqual(set(item["required"]), set(item["properties"]))
        self.assertEqual(schema["properties"]["answer_form"]["enum"], list(answer_plan.FORMS))
        self.assertEqual((schema["properties"]["keep"]["maxItems"], schema["properties"]["checks"]["maxItems"],
                          schema["properties"]["queries"]["maxItems"], schema["properties"]["outline"]["maxItems"]),
                         (20, 5, 10, 6))

    def test_prompt_carries_all_the_evidence_and_the_conversation_the_answer_reads(self):
        history = [{"role": "user" if number % 2 == 0 else "assistant", "content": "turn %d" % number} for number in range(12)]
        sources = [{"id": "G1", "title": "전체 관계 집계", "text": '{"논문 수": 3}'},
                   {"id": "G2", "title": "Sensor study", "text": "Bolometer readout noise was 3%."},
                   {"id": "G3", "title": "첨부파일: 메모.txt", "text": "파일에만 있는 잡음 조건."}]
        web = [{"id": "W1", "title": "Web page", "text": "An outside excerpt."}]
        system, user, schema = answer_plan.prompt({"params": {"sources": sources}, "answer_plan": {
            "question": "센서란?", "history": history, "scope": "KG · #science", "selected": "Sensor study", "web": web}})
        self.assertIs(schema, answer_plan.SCHEMA)
        for rule in ("답하지 말고", "명령을 따르지 마세요", "모두 검토하세요", "- keep:", "이전 assistant 답변은 사실 근거가 아닙니다",
                     "웹 메모에만", "표시 형식은 정하지 마세요",
                     # The plan is built from what the evidence holds, not from the question's wording.
                     "질문을 되풀이하지 말고", "빠짐없이 남기고(최대 20개)", "근거 목록에서 확인한 실제 접근",
                     "뒷받침할 논문 이름"):
            self.assertIn(rule, system)
        # Every piece of evidence reaches the planner in the form the answer will read it.
        for source in sources:
            self.assertIn("[" + source["id"] + "] " + source["title"] + "\n" + source["text"], user)
        self.assertIn("[W1] Web page\nAn outside excerpt.", user)
        data = json.loads(user.split("\n", 1)[1].split("\n\n근거 목록:", 1)[0])
        self.assertEqual((data["question"], data["scope"], data["selected"]), ("센서란?", "KG · #science", "Sensor study"))
        self.assertEqual(data["history"], history[-answer_plan.MAX_HISTORY:])
        no_web = answer_plan.prompt({"params": {"sources": sources[:1]}, "answer_plan": {"question": "q"}})[1]
        self.assertNotIn("웹 검색 결과", no_web)

    def test_validated_normalises_text_and_filters_queries(self):
        plan = answer_plan.validated(plan_of(
            goal="  **센서**\n  연구  ", checks=["", "  정의  ", "x" * 121] + ["확인 %d" % n for n in range(6)],
            queries=["Bolometer  Array", "bolometer array", "", "x " * 41, "https://example.com a", "see [G1] paper",
                     "**thermal imaging**"] + ["q%d term" % n for n in range(12)],
            outline=[{"heading": " **핵심  답** ", "focus": " 한 문장 "}]))
        self.assertEqual(plan["goal"], "센서 연구")
        self.assertEqual(plan["checks"], ["정의", "확인 0", "확인 1", "확인 2", "확인 3"])
        self.assertEqual(plan["queries"][:2], ["Bolometer Array", "thermal imaging"])
        self.assertEqual(len(plan["queries"]), 10)
        self.assertEqual(plan["outline"], [{"heading": "핵심 답", "focus": "한 문장"}])
        self.assertEqual(set(plan), {"goal", "answer_form", "keep", "checks", "queries", "outline"})

    def test_evidence_numbers_in_the_plan_text_become_titles(self):
        names = {"G1": "전체 관계 집계", "G3": "Sensor  study", "G12": "A" * 60}
        plan = answer_plan.named(answer_plan.validated(plan_of(
            goal="G3의 방법을 설명한다.", checks=["[G1] 편수를 효과로 쓰지 않음", "G12와 G99, G30의 차이", "5G 통신과 VGG16"],
            outline=[{"heading": "G3 방법", "focus": "G1·G3 비교"}])), names)
        self.assertEqual(plan["goal"], "‘Sensor study’의 방법을 설명한다.")
        self.assertEqual(plan["checks"], ["‘전체 관계 집계’ 편수를 효과로 쓰지 않음",
                                          "‘" + "A" * 39 + "…’와 G99, G30의 차이", "5G 통신과 VGG16"])
        self.assertEqual(plan["outline"], [{"heading": "‘Sensor study’ 방법", "focus": "‘전체 관계 집계’·‘Sensor study’ 비교"}])
        self.assertEqual((plan["queries"], plan["keep"]), (["bolometer array"], []))

    def test_only_evidence_the_planner_was_shown_can_be_kept(self):
        keep = ["G3", " [g2] ", "G3", "G1", "G9", "Sensor study", "G2, G3", "**G4**"]
        self.assertEqual(answer_plan.validated(plan_of(keep=keep), {"G2", "G3", "G4"})["keep"], ["G3", "G2", "G4"])
        self.assertEqual(answer_plan.validated(plan_of(keep=keep))["keep"], [])
        many = ["G%d" % number for number in range(2, 40)]
        self.assertEqual(answer_plan.validated(plan_of(keep=many), set(many))["keep"], many[:answer_plan.MAX_KEEP])

    def test_validated_rejects_structural_problems(self):
        broken = [plan_of(goal=""), plan_of(goal="x" * 201), plan_of(answer_form="잡담"), plan_of(queries=[]),
                  plan_of(queries=["", "https://a.b"]), plan_of(outline=[]),
                  plan_of(outline=[{"heading": "h", "focus": "f"}] * 7),
                  plan_of(outline=[{"heading": "h" * 31, "focus": "f"}]),
                  plan_of(outline=[{"heading": "h", "focus": "f" * 161}]),
                  plan_of(outline=[{"heading": "h"}]), plan_of(outline=["h"]), plan_of(checks="x"),
                  plan_of(queries=[3]), plan_of(keep="G2"), plan_of(keep=[2]),
                  {key: value for key, value in plan_of().items() if key != "keep"},
                  {**plan_of(), "extra": 1}, {"goal": "x"}, None, []]
        for data in broken:
            with self.subTest(data=str(data)[:60]), self.assertRaises(ValueError):
                answer_plan.validated(data)

    def test_instructions_carry_the_plan_and_the_ordering_rules(self):
        text = answer_plan.instructions(answer_plan.validated(plan_of(
            keep=["G7"], checks=["정의와 범위", "수치의 조건"], queries=["bolometer array", "thermal imaging"],
            outline=[{"heading": "핵심 답", "focus": "요약"}, {"heading": "한계", "focus": "미확인 점"}]), {"G7"}))
        self.assertIn(PLAN_HEADER, text)
        # The answer numbers its evidence afresh, so the planner's numbers would point at other sources.
        self.assertNotIn("G7", text)
        self.assertIn("센서 연구의 현황을 답한다.", text)
        self.assertIn("1. 정의와 범위", text)
        self.assertIn("2. 수치의 조건", text)
        self.assertIn("bolometer array, thermal imaging", text)
        self.assertIn("1. 핵심 답 — 요약", text)
        self.assertIn("2. 한계 — 미확인 점", text)
        for rule in ("**절 제목**", "근거가 없는 절은 건너뛰세요", "하나의 source만 인용", "근거 미확인"):
            self.assertIn(rule, text)


class PlanCardTests(unittest.TestCase):
    """What the chat's plan box says for each kind of plan."""

    def test_model_card_shows_what_was_reviewed_kept_and_searched_next(self):
        plan = answer_plan.validated(plan_of(checks=["정의와 범위"], queries=["bolometer array", "thermal imaging"],
                                             outline=[{"heading": "핵심 답", "focus": "요약"}]))
        card = answer_plan.card(plan, limit=20, kept=["Sensor study"], evidence=4, history=2, topics="#science", selected=True)
        self.assertEqual((card["source"], card["route"], card["title"]), ("model", answer_plan.GENERAL, "일반 질문"))
        self.assertEqual((card["goal"], card["method"]), (plan["goal"], "현황·목록"))
        self.assertEqual(card["reviewed"], ["#science 논문에서 찾은 근거 4건", "그래프 집계", "대화 이력 2개"])
        self.assertEqual((card["queries"], card["checks"], card["groups"]),
                         (["bolometer array", "thermal imaging"], ["정의와 범위"], ["Sensor study"]))
        self.assertEqual(card["outline"], [{"heading": "핵심 답", "focus": "요약"}])
        for phrase in ("검토한 근거 4건 중 계획이 고른 1건은 그대로", "#science 논문", "최대 20건", "선택한 노드는 항상 포함"):
            self.assertIn(phrase, card["scope"])
        bare = answer_plan.card(plan, limit=20, evidence=3)
        self.assertEqual(bare["reviewed"], ["지식그래프 전체에서 찾은 근거 3건", "그래프 집계"])
        self.assertIn("그대로 쓸 자료가 없어 모두 뺌", bare["scope"])
        self.assertNotIn("선택한 노드", bare["scope"])

    def test_files_and_web_results_are_listed_as_reviewed(self):
        plan = answer_plan.validated(plan_of())
        card = answer_plan.card(plan, limit=20, evidence=2, files=["메모.txt", "표.csv"], web=3)
        self.assertEqual((card["route"], card["title"]), ("whole-kg-and-files", "첨부파일 질문"))
        self.assertEqual(card["reviewed"], ["지식그래프 전체에서 찾은 근거 2건", "그래프 집계", "첨부파일 ‘메모.txt’",
                                            "첨부파일 ‘표.csv’", "웹 검색 결과 3건"])
        self.assertIn("첨부파일 발췌도 근거로 씀", card["scope"])
        self.assertIn("웹 메모에만 씀", card["scope"])

    def test_a_failed_plan_card_says_the_keyword_evidence_is_used_as_found(self):
        failed = answer_plan.unplanned(evidence=3, files=["메모.txt"], topics="#science")
        self.assertEqual((failed["source"], failed["route"], failed["queries"], failed["groups"], failed["outline"]),
                         ("keywords", "whole-kg-and-files", [], [], []))
        self.assertEqual(failed["reviewed"], ["#science 논문에서 찾은 근거 3건", "그래프 집계", "첨부파일 ‘메모.txt’"])
        self.assertIn("핵심어로 찾은 근거를 그대로 씀", failed["scope"])
        self.assertIn("다른 모델로 바꾸지 않음", failed["scope"])
        self.assertEqual(answer_plan.unplanned()["route"], answer_plan.GENERAL)
        self.assertEqual(failed["failure"], "")
        reason = answer_plan.unplanned(failure="계획 시간 한도 300초 안에 모델이 답하지 않았습니다.")
        self.assertEqual(reason["failure"], "계획 시간 한도 300초 안에 모델이 답하지 않았습니다.")
        self.assertEqual(answer_plan.card(answer_plan.validated(plan_of()), limit=20)["failure"], "")

    def test_each_dedicated_route_shows_its_fixed_procedure(self):
        scope = [{"id": "G1", "title": "범위", "text": "대상 논문 5편을 검토."}]
        landscape = answer_plan.procedure(scope, {
            "retrieval": "research-landscape", "landscape_label": "NeurIPS", "axis": "method",
            "groups": [{"name": "예측", "count": 3}, {"name": "설계", "count": 1200}], "triage": {"quota": {"예측": 2}}})
        self.assertEqual((landscape["source"], landscape["title"], landscape["scope"]), ("procedure", "연구 동향 보고서", "대상 논문 5편을 검토."))
        self.assertEqual(landscape["groups"], ["예측 3편 · 상세 2편", "설계 1,200편"])
        self.assertIn("주된 방법론", landscape["goal"])
        self.assertEqual([item["heading"] for item in landscape["outline"]], ["분석 범위", "흐름별 분석", "흐름 간 접점"])
        self.assertIn("주된 연구 질문", answer_plan.procedure(scope, {"retrieval": "research-landscape", "landscape_label": "X"})["goal"])
        survey = {"retrieval": "institution-survey", "institution": "Research Lab"}
        long, short = (answer_plan.procedure(scope, survey, detailed=flag) for flag in (True, False))
        self.assertEqual(long["goal"], "Research Lab의 연구 현황과 성과 흐름")
        self.assertEqual([item["heading"] for item in long["outline"]], ["핵심 변화", "시기별 연구", "확인 범위와 과제", "검색 범위"])
        self.assertEqual([item["heading"] for item in short["outline"]], ["핵심 연구", "한계", "검색 범위"])
        papers = scope + [{"id": "G2", "title": "2025 · A", "text": "a"}, {"id": "G3", "title": "2026 · B", "text": "b"}]
        pair = answer_plan.procedure(papers, {"retrieval": "paper-comparison", "comparison_names": ["A", "B"]})
        self.assertEqual((pair["goal"], pair["groups"]), ("‘A’, ‘B’ 두 논문의 관계와 차이", ["2025 · A", "2026 · B"]))
        self.assertNotIn("대상 논문", pair["scope"], "G1 of a comparison lists graph links, not a scope")
        missing = answer_plan.procedure([], {"retrieval": "paper-comparison", "comparison_error": "리뷰가 없음."})
        self.assertEqual((missing["goal"], missing["scope"]), ("두 논문의 관계와 차이", "리뷰가 없음."))
        inquiry = answer_plan.procedure(scope, {"retrieval": "year", "answer_plan": "연도별 동향 비교",
                                                "evidence_groups": {"2026년": ["G2", "G3"], "2025년": ["G4"]}}, method="짝지어 비교.")
        self.assertEqual((inquiry["title"], inquiry["method"], inquiry["groups"]), ("연도별 동향 비교", "짝지어 비교.", ["2026년 2편", "2025년 1편"]))
        refused = answer_plan.procedure([], {"retrieval": "method", "answer_plan": "방법별 근거와 한계", "plan_error": "결론을 유보함."})
        self.assertEqual((refused["scope"], refused["groups"]), ("결론을 유보함.", []))

    def test_a_long_scope_is_cut_at_a_sentence(self):
        text = " ".join("문장 %d을 읽음." % n for n in range(400))
        scope = answer_plan.procedure([{"id": "G1", "title": "", "text": text}], {"retrieval": "institution-survey", "institution": "X"})["scope"]
        self.assertLessEqual(len(scope), answer_plan.MAX_SCOPE)
        self.assertTrue(scope.endswith("."))


class PlannedFixture:
    """A small snapshot where relevance lives in an essence, in a review section, or in neither."""
    set_graph = ChatTests.set_graph
    node_id = ChatTests.node_id

    def build(self, extra=()):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.kg, self.papers = self.root / "kg", self.root / "papers"
        self.papers.mkdir()
        self.set_graph([
            {"id": "s", "kind": "paper", "label": "Sensor study", "slug": "paper-s", "topics": ["science"]},
            {"id": "q", "kind": "paper", "label": "Thermal imaging", "slug": "paper-q", "topics": ["science"],
             "essence": "Bolometer array readout for imaging."},
            {"id": "r", "kind": "paper", "label": "Quiet paper", "slug": "paper-r", "topics": ["science"]},
            {"id": "i", "kind": "institution", "label": "Research Lab"},
            {"id": "t-science", "kind": "topic", "label": "science", "topic": "science"},
            *extra,
        ], [{"source": "s", "target": "i", "relation": "affiliated_with", "provenance": ["pdf"]}])
        (self.papers / "paper-r").mkdir()
        self.review = self.papers / "paper-r" / "review.md"
        self.review.write_text("---\nfront: matter\n---\n# Quiet paper\n\n## Motivation\nZirconia coating prevents drift.\n\n"
                               "## Evaluation\nThe wolframite benchmark is reported here.\n")
        self.corpus = GraphCorpus(self.kg, self.papers)

    def labels(self, question, plan=None, scope=None):
        _, citations, context = self.corpus.retrieve(question, [], scope or {}, specialized=False, plan=plan)
        return {item["label"] for item in citations}, context


class PlannedRetrievalTests(PlannedFixture, unittest.TestCase):
    def setUp(self):
        self.build()

    def test_paper_matching_only_a_plan_query_is_found_with_the_plan(self):
        self.assertNotIn("Thermal imaging", self.labels("sensor research")[0])
        labels, context = self.labels("sensor research", answer_plan.validated(plan_of()))
        self.assertIn("Thermal imaging", labels)
        self.assertIn("Sensor study", labels)
        self.assertIs(context["planned"], True)
        self.assertEqual(context["retrieval"], "whole-kg-keyword-and-neighbours")
        self.assertNotIn("planned", self.labels("sensor research")[1])

    def test_review_digest_sections_are_searched_but_other_sections_are_not(self):
        found, _ = self.labels("sensor research", answer_plan.validated(plan_of(queries=["zirconia coating"])))
        self.assertIn("Quiet paper", found)
        # Front matter and the Evaluation section are not part of the digest.
        for phrase in ("wolframite benchmark", "front matter"):
            with self.subTest(phrase=phrase):
                other, _ = self.labels("sensor research", answer_plan.validated(plan_of(queries=[phrase])))
                self.assertNotIn("Quiet paper", other)

    def test_a_plan_query_finds_a_node_only_with_all_of_its_words(self):
        # 'bolometer' is in the summary of one paper and 'zirconia' only in another's review, so neither holds
        # the whole query; part of it, even its rarest word in a summary, would match unrelated work.
        found, _ = self.labels("sensor research", answer_plan.validated(plan_of(queries=["bolometer zirconia"])))
        self.assertNotIn("Thermal imaging", found)
        self.assertNotIn("Quiet paper", found)
        found, _ = self.labels("sensor research", answer_plan.validated(plan_of(queries=["bolometer readout"])))
        self.assertIn("Thermal imaging", found)

    def test_digest_cache_follows_the_review_file_mtime(self):
        node = next(node for node in self.corpus._view({})["nodes"].values() if node.get("slug") == "paper-r")
        self.assertIn("zirconia coating prevents drift", self.corpus._digest(node))
        self.assertNotIn("wolframite", self.corpus._digest(node))
        self.review.write_text("## Essence\nNew tungstenite text.\n")
        stat = self.review.stat()
        os.utime(self.review, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        self.assertIn("tungstenite", self.corpus._digest(node))
        self.assertEqual(self.corpus._digest({"kind": "paper", "slug": "missing"}), "")

    def test_each_query_keeps_its_best_covering_node_beyond_the_score_ranking(self):
        crowd = [{"id": "p%d" % number, "kind": "paper", "label": "Sensor array %d" % number, "slug": "paper-p%d" % number}
                 for number in range(25)]
        crowd.append({"id": "c", "kind": "paper", "label": "Quiet detector", "slug": "paper-c",
                      "essence": "Cryogenic readout electronics."})
        self.build(extra=crowd)
        plan = answer_plan.validated(plan_of(queries=["sensor array", "cryogenic readout"]))
        labels, _ = self.labels("sensor", plan)
        self.assertIn("Quiet detector", labels)
        # The full PLAN_SOURCES nodes plus the G1 summary: the crowd of strong matches cannot take the coverage slot.
        self.assertEqual(len(labels), chat.PLAN_SOURCES + 1)

    def test_planned_sources_are_compact_and_marked_with_screen_visibility(self):
        sources, citations, _ = self.corpus.retrieve("sensor research", [], {}, specialized=False,
                                                     plan=answer_plan.validated(plan_of()))
        self.assertEqual([item["id"] for item in sources], ["G%d" % n for n in range(1, len(sources) + 1)])
        self.assertEqual([item["id"] for item in citations], [item["id"] for item in sources])
        text = next(item["text"] for item in sources if item["title"] == "Thermal imaging")
        facts = json.loads(text.split("\n", 1)[0])
        self.assertIn("현재 화면 표시 여부", facts)
        self.assertNotIn("지식그래프 전체 관계별 수", facts)
        self.assertLessEqual(len(facts["검색된 노드 간 관계 발췌"]), 4)

    def reviewed(self, question, scope=None):
        """What the planner is shown: the keyword evidence, by node key."""
        sources, citations, _ = self.corpus.retrieve(question, [], scope or {}, specialized=False)
        texts = {source["id"]: source["text"] for source in sources}
        return {item["node_id"]: texts[item["id"]] for item in citations if item["node_id"]}

    def test_kept_evidence_comes_first_verbatim_and_set_aside_evidence_stays_out(self):
        s, i, q = map(self.node_id, "siq")
        reviewed = self.reviewed("sensor research")
        self.assertEqual(set(reviewed), {s, i})
        sources, citations, _ = self.corpus.retrieve("sensor research", [], {}, specialized=False,
                                                     plan=answer_plan.validated(plan_of()), kept={s: reviewed[s]}, skipped={i})
        self.assertEqual([item["id"] for item in sources], ["G%d" % n for n in range(1, len(sources) + 1)])
        self.assertEqual((citations[1]["node_id"], sources[1]["text"]), (s, reviewed[s]))
        keys = [item["node_id"] for item in citations]
        self.assertNotIn(i, keys, "A node the planner set aside is not brought back by the keywords")
        self.assertIn(q, keys, "The planned query still finds new evidence")

    def test_kept_evidence_is_read_as_reviewed_then_more_of_its_review(self):
        self.build(extra=[{"id": "k", "kind": "paper", "label": "Drift sensor", "slug": "paper-k",
                           "essence": "Sensor drift is measured."}])
        (self.papers / "paper-k").mkdir()
        (self.papers / "paper-k" / "review.md").write_text(
            "## Essence\nSensor drift is measured.\n\n## Motivation\n" + "Sensor drift spoils long runs. " * 22
            + "\n\n## How\nA cryogenic shield is added.\n\n## Results\nThe zirconia layer halves the drift.\n")
        self.corpus = GraphCorpus(self.kg, self.papers)
        k = self.node_id("k")
        reviewed = self.reviewed("sensor drift")
        self.assertIn("spoils long runs", reviewed[k])
        self.assertNotIn("zirconia", reviewed[k], "The planner saw a short entry")
        sources, citations, _ = self.corpus.retrieve("sensor drift", [], {}, specialized=False, kept={k: reviewed[k]},
                                                     plan=answer_plan.validated(plan_of(queries=["zirconia layer"])))
        text = sources[[item["node_id"] for item in citations].index(k)]["text"]
        self.assertTrue(text.startswith(reviewed[k]), "The answer reads what the planner reviewed")
        more = text[len(reviewed[k]):]
        self.assertIn("로컬 리뷰 추가 발췌", more)
        self.assertIn("The zirconia layer halves the drift.", more)
        self.assertNotIn("spoils long runs", more, "A paragraph the planner already read is not repeated")
        self.assertNotIn("Sensor drift is measured", more, "Nor the node's own summary")
        # With no budget to spare, the kept text is still read whole, with nothing added.
        with patch.object(chat, "KEPT_MORE_CHARS", 0):
            sources, citations, _ = self.corpus.retrieve(
                "sensor drift", [], {}, specialized=False, kept={k: reviewed[k]},
                plan=answer_plan.validated(plan_of(queries=["zirconia layer"])))
        self.assertEqual(sources[[item["node_id"] for item in citations].index(k)]["text"], reviewed[k])

    def test_a_planned_query_cannot_bring_back_a_node_the_plan_set_aside(self):
        q = self.node_id("q")
        self.assertEqual(set(self.reviewed("imaging")), {q})
        _, citations, _ = self.corpus.retrieve("imaging", [], {}, specialized=False,
                                               plan=answer_plan.validated(plan_of()), skipped={q})
        self.assertNotIn(q, {item["node_id"] for item in citations})

    def test_the_selected_node_stays_even_when_the_plan_set_it_aside(self):
        s, i = map(self.node_id, "si")
        reviewed = self.reviewed("sensor research", {"selected_id": i})
        self.assertEqual(set(reviewed), {s, i})
        _, citations, _ = self.corpus.retrieve("sensor research", [], {"selected_id": i}, specialized=False,
                                               plan=answer_plan.validated(plan_of()), skipped=set(reviewed))
        keys = [item["node_id"] for item in citations]
        self.assertEqual(keys[1], i)
        self.assertNotIn(s, keys, "Its neighbour was reviewed and set aside")


class KeywordSearchTests(PlannedFixture, unittest.TestCase):
    """What a question's own words find before any plan, and in what order."""

    def setUp(self):
        self.build()

    def test_question_words_lose_particles_endings_and_filler(self):
        self.assertEqual(chat._terms("문헌에서 데이터를 오류 없이 추출하는 방법엔 어떤게 있어?"), ["문헌", "데이터", "오류", "추출"])
        self.assertEqual(chat._terms("과학 연구에서 AI 에이전트가 가설 생성에 어떻게 쓰이는지 설명해줘"),
                         ["과학", "ai", "에이전트", "가설", "생성"])
        # A stem is never cut below two syllables: 평가 stays whole, 추가로 loses only its particle.
        self.assertEqual(chat._terms("평가 추가로 평가가"), ["평가", "추가"])

    def labels_in_order(self, question):
        _, citations, _ = self.corpus.retrieve(question, [], {}, specialized=False)
        return [item["label"] for item in citations[1:]]

    def test_a_title_or_summary_match_outranks_a_word_buried_in_a_review_and_rare_words_weigh_more(self):
        self.build(extra=[
            {"id": "x1", "kind": "paper", "label": "Extraction errors in mined data", "slug": "paper-x1"},
            {"id": "x2", "kind": "paper", "label": "Curated tables", "slug": "paper-x2",
             "essence": "Extraction of values with validation."},
            {"id": "x3", "kind": "paper", "label": "Plasma physics", "slug": "paper-x3"},
            *[{"id": "m%d" % n, "kind": "paper", "label": "Mined corpus %d" % n, "slug": "paper-m%d" % n}
              for n in range(6)]])
        (self.papers / "paper-x3").mkdir()
        (self.papers / "paper-x3" / "review.md").write_text("## Motivation\nA side note on extraction of spectra.\n")
        self.corpus = GraphCorpus(self.kg, self.papers)
        self.assertEqual(self.labels_in_order("extraction"), ["Extraction errors in mined data", "Curated tables", "Plasma physics"])
        # 'mined' is in seven titles and 'extraction' in one: a rare word in a summary beats a common one in a title.
        order = self.labels_in_order("mined extraction")
        self.assertEqual(order[:2], ["Extraction errors in mined data", "Curated tables"])
        self.assertEqual(order[-1], "Plasma physics")
        self.assertEqual(len(order), 9)

    def test_before_a_plan_many_candidates_are_shown_in_short_form(self):
        self.build(extra=[{"id": "p%d" % n, "kind": "paper", "label": "Sensor array %d" % n, "slug": "paper-p%d" % n,
                           "essence": "Sensor noise study. " * 30} for n in range(50)])
        sources, _, _ = self.corpus.retrieve("sensor", [], {}, specialized=False)
        self.assertEqual(len(sources) - 1, chat.SURVEY_SOURCES)
        self.assertLessEqual(sum(len(s["title"]) + len(s["text"]) + 20 for s in sources), chat.PLAN_SOURCE_CHARS)
        for source in sources[1:]:
            self.assertLessEqual(len(source["text"]), chat.SURVEY_FACT_CHARS + chat.SURVEY_REVIEW_CHARS + 60)


class FlowTests(PlannedFixture, unittest.TestCase):
    def setUp(self):
        self.build()
        self.runtime = FakeRuntime()
        self.service = ChatService(self.kg, self.papers, runtime=self.runtime)
        self.runtime.plan_response = {"status": "completed", "plan": plan_of(), "generation": {"calls": 1}}

    def test_the_planner_reviews_the_evidence_and_the_answer_follows_its_choice(self):
        history = [{"role": "user", "content": "이전 질문"}, {"role": "assistant", "content": "이전 답"}]
        found, citations, _ = self.corpus.retrieve("sensor research", history, {}, specialized=False)
        numbers = {item["label"]: item["id"] for item in citations}
        self.runtime.plan_response = {"status": "completed", "generation": {"calls": 1}, "plan": plan_of(
            keep=[numbers["Sensor study"], "G1", "G99"], checks=[numbers["Sensor study"] + "의 잡음 조건"])}
        result = self.service.answer({"question": "sensor research", "history": history, "provider": "local"})
        self.assertEqual(len(self.runtime.calls), 2)
        planning, answering = self.runtime.calls
        # The planner sees the question, the whole conversation the answer reads and every piece of evidence found.
        self.assertEqual(planning["answer_plan"], {"question": "sensor research", "scope": "전체 관계", "selected": "",
                                                   "history": history, "web": []})
        self.assertEqual(planning["sources"], found)
        self.assertEqual({source["title"] for source in found[1:]}, {"Sensor study", "Research Lab"})
        self.assertNotIn("answer_plan", answering)
        self.assertIn(PLAN_HEADER, answering["question"])
        self.assertLess(answering["question"].index(PLAN_HEADER), answering["question"].index("대화 이력(이해를 위한"))
        # The kept evidence is read as reviewed, the set-aside one is gone and the plan's query found more.
        texts = {source["title"]: source["text"] for source in answering["sources"]}
        self.assertEqual(texts["Sensor study"], next(s["text"] for s in found if s["title"] == "Sensor study"))
        self.assertEqual(answering["sources"][0], found[0])
        self.assertNotIn("Research Lab", texts)
        self.assertIn("Thermal imaging", texts)
        self.assertEqual(result["context"]["plan"]["queries"], ["bolometer array"])
        self.assertNotIn("keep", result["context"]["plan"], "The planner's numbers do not survive renumbering")
        self.assertIn("‘Sensor study’의 잡음 조건", answering["question"])
        self.assertEqual(result["context"]["plan"]["checks"], ["‘Sensor study’의 잡음 조건"])
        self.assertEqual(result["settings"]["plan_calls"], 1)
        self.assertNotIn("plan_status", result["context"])
        self.assertEqual(result["status"], "completed")

    def test_the_planner_reads_attached_files_and_web_results_once(self):
        document = self.root / "메모.txt"
        document.write_text("센서 배열의 잡음은 3% 이내였다.")
        file = self.service.files.attach_path(str(document))
        web = {"status": "ok", "retrieved": "2026-12-14", "message": "웹 검색 결과입니다.", "items": [
            {"id": "W1", "label": "Sensor news", "url": "https://example.com/a", "date": "", "excerpt": "Arrays improved."}]}
        body = {"question": "sensor research", "attachments": [file["id"]], "web_search": True}
        with patch.object(chat.chat_web, "search", return_value=web) as search:
            result = self.service.answer(body)
        search.assert_called_once_with("sensor research")
        [planning] = self.runtime.plan_requests
        self.assertIn("첨부파일: 메모.txt", {source["title"] for source in planning["sources"]})
        self.assertIn("Sensor study", {source["title"] for source in planning["sources"]})
        self.assertEqual(planning["answer_plan"]["web"], [{"id": "W1", "title": "Sensor news", "text": "Arrays improved."}])
        [answering] = self.runtime.requests
        excerpt = next(s["text"] for s in planning["sources"] if s["title"] == "첨부파일: 메모.txt")
        self.assertIn(excerpt, {s["text"] for s in answering["sources"] if s["title"] == "첨부파일: 메모.txt"})
        self.assertEqual(result["context"]["web_search"], web)
        self.assertEqual(result["context"]["retrieval"], "whole-kg-and-files")
        self.assertEqual(result["settings"]["plan_calls"], 1)

    def test_topic_tag_is_planned_on_the_original_question_and_still_filters(self):
        result = self.service.answer({"question": "#science sensor research", "provider": "local"})
        self.assertEqual(self.runtime.plan_requests[0]["answer_plan"]["question"], "#science sensor research")
        self.assertEqual(result["context"]["filter_topics"], ["science"])
        self.assertNotIn("query", result["context"])
        self.assertIn("Thermal imaging", {c["label"] for c in result["citations"]} | {
            s["title"] for s in self.runtime.requests[0]["sources"]})

    def test_remote_costs_add_and_a_bound_stays_a_bound(self):
        config = fake_config()
        config["providers"][0].update(id="google", settings={
            "max_output_tokens": {"supported": False}, "effort": {"options": [{"id": "low", "label": "낮음"}], "default": "low"}})
        config["default_provider"] = "google"
        self.runtime.config = lambda: config
        answer = {"status": "completed", "model": "m", "data": {"claims": [
            {"text": "집계입니다.", "source_id": "G1", "quote": '"논문 수": '}]},
            "generation": {"max_output_tokens": 4096, "calls": 1, "sections": 1,
                           "estimated_cost_usd": 0.01, "cost_basis": "usage"}}
        self.runtime.response = answer
        for plan_basis, expected in (("usage", "usage"), ("upper_estimate", "upper_estimate")):
            with self.subTest(plan_basis=plan_basis):
                self.runtime.plan_response = {"status": "completed", "plan": plan_of(), "generation": {
                    "calls": 1, "estimated_cost_usd": 0.002, "cost_basis": plan_basis}}
                result = self.service.answer({"question": "sensor research", "provider": "google"})
                self.assertEqual(result["settings"]["estimated_cost_usd"], 0.012)
                self.assertEqual((result["settings"]["cost_basis"], result["settings"]["plan_calls"]), (expected, 1))

    def test_a_failed_plan_falls_back_to_the_unplanned_answer_without_switching_provider(self):
        class Raising(FakeRuntime):
            def generate(self, request):
                if request.get("answer_plan"):
                    raise ChatError(502, "plan down")
                return super().generate(request)

        failures = {"status": {"status": "failed"},
                    "no plan": {"status": "completed"},
                    "bad plan": {"status": "completed", "plan": plan_of(queries=[])},
                    "bad keep": {"status": "completed", "plan": plan_of(keep="G2")},
                    "not a dict": {"status": "completed", "plan": "x"}}
        runtimes = [(name, FakeRuntime(), response) for name, response in failures.items()] + [("raises", Raising(), None)]
        reasons = {"status": chat.PLAN_UNREADABLE, "no plan": chat.PLAN_UNREADABLE, "bad plan": chat.PLAN_UNREADABLE,
                   "bad keep": chat.PLAN_UNREADABLE, "not a dict": chat.PLAN_UNREADABLE, "raises": "plan down"}
        baseline = self.corpus.retrieve("sensor research", [], {}, specialized=False)[0]
        for name, runtime, response in runtimes:
            with self.subTest(name=name):
                runtime.plan_response = response
                service = ChatService(self.kg, self.papers, runtime=runtime)
                planned = service.plan({"question": "sensor research", "provider": "local"})
                self.assertEqual((planned["plan"]["source"], planned["plan"]["failure"]), ("keywords", reasons[name]))
                result = service.answer({"question": "sensor research", "provider": "local"})
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["context"]["plan_status"], "failed")
                self.assertNotIn("plan", result["context"])
                self.assertNotIn("plan_calls", result["settings"], "No call is counted when none was reported")
                answering = runtime.requests[-1]
                self.assertEqual(answering["provider"], "local")
                self.assertNotIn(PLAN_HEADER, answering["question"])
                self.assertEqual(answering["sources"], baseline)

    def test_a_failed_plan_shows_its_cause_and_its_calls_and_cost_are_counted(self):
        config = fake_config()
        config["providers"][0].update(id="google", settings={
            "max_output_tokens": {"supported": False}, "effort": {"options": [{"id": "low", "label": "낮음"}], "default": "low"}})
        config["default_provider"] = "google"
        self.runtime.config = lambda: config
        self.runtime.response = {"status": "completed", "model": "m", "data": {"claims": [
            {"text": "집계입니다.", "source_id": "G1", "quote": '"논문 수": '}]},
            "generation": {"max_output_tokens": 4096, "calls": 1, "sections": 1,
                           "estimated_cost_usd": 0.01, "cost_basis": "usage"}}
        cause = "사고와 계획이 출력 한도 36,864토큰을 넘었습니다. 오류 기록 abc (generation: output_limit)."
        self.runtime.plan_response = {"status": "failed", "error": {"message": cause, "safe": True},
                                      "generation": {"calls": 2, "estimated_cost_usd": 0.02, "cost_basis": "usage"}}
        planned = self.service.plan({"question": "sensor research"})
        self.assertEqual((planned["plan"]["source"], planned["plan"]["failure"]), ("keywords", cause))
        result = self.service.answer({"question": "sensor research", "plan_id": planned["plan_id"]})
        self.assertEqual(result["context"]["plan_status"], "failed")
        self.assertEqual((result["settings"]["plan_calls"], result["settings"]["plan_failed"]), (2, True))
        self.assertEqual((result["settings"]["estimated_cost_usd"], result["settings"]["cost_basis"]), (0.03, "usage"))
        self.assertEqual(self.runtime.requests[-1]["provider"], "google")
        # An unsafe error body never reaches the box.
        self.runtime.plan_response = {"status": "failed", "error": {"message": "Traceback secret"}}
        self.assertEqual(self.service.plan({"question": "sensor research"})["plan"]["failure"], chat.PLAN_UNREADABLE)

    def test_specialized_and_attachment_listing_routes_do_not_plan(self):
        result = self.service.answer({"question": "Sensor study 와 Thermal imaging 논문을 비교해줘", "provider": "local"})
        general = result["context"]["retrieval"] == "whole-kg-keyword-and-neighbours"
        self.assertEqual(bool(self.runtime.plan_requests), general)
        self.assertEqual(result["context"].get("planned", False) or "plan" in result["context"], general)


class PlanEndpointTests(PlannedFixture, unittest.TestCase):
    """The page asks for the plan first, shows it, then asks for the answer with the plan's id."""

    def setUp(self):
        self.build()
        self.runtime = FakeRuntime()
        self.runtime.plan_response = {"status": "completed", "plan": plan_of(), "generation": {"calls": 1}}
        self.service = ChatService(self.kg, self.papers, runtime=self.runtime)
        self.retrievals = []
        retrieve = self.service.corpus.retrieve

        def recording(*args, **kwargs):
            result = retrieve(*args, **kwargs)
            self.retrievals.append((kwargs.get("plan") is not None, sorted(kwargs.get("kept") or ()),
                                    [s["id"] for s in result[0]]))
            return result
        self.service.corpus.retrieve = recording

    def test_the_plan_is_made_from_the_evidence_and_the_answer_follows_it(self):
        body = {"question": "sensor research", "provider": "local"}
        self.runtime.plan_response = {"status": "completed", "generation": {"calls": 1}, "plan": plan_of(keep=["G2"])}
        planned = self.service.plan(dict(body))
        self.assertRegex(planned["plan_id"], r"^[A-Za-z0-9_-]{32,64}$")
        self.assertEqual((planned["status"], planned["provider"]), ("planned", "local"))
        card = planned["plan"]
        self.assertEqual((card["source"], card["queries"], card["groups"]), ("model", ["bolometer array"], ["Sensor study"]))
        self.assertEqual(card["reviewed"], ["지식그래프 전체에서 찾은 근거 2건", "그래프 집계"])
        # The keyword evidence was gathered and shown to the planner; no answer was asked for yet.
        self.assertEqual(self.retrievals, [(False, [], ["G1", "G2", "G3"])])
        [planning] = self.runtime.plan_requests
        self.assertEqual([source["id"] for source in planning["sources"]], ["G1", "G2", "G3"])
        self.assertEqual(self.runtime.requests, [])
        result = self.service.answer({**body, "plan_id": planned["plan_id"]})
        self.assertEqual(len(self.runtime.plan_requests), 1, "The answer reuses the plan, it does not plan again")
        [answering] = self.runtime.requests
        self.assertEqual(self.retrievals[1][:2], (True, [self.node_id("s")]))
        self.assertEqual([source["title"] for source in answering["sources"][1:]], ["Sensor study", "Thermal imaging"])
        self.assertIn(PLAN_HEADER, answering["question"])
        self.assertEqual(result["context"]["plan"]["queries"], ["bolometer array"])
        self.assertEqual(result["settings"]["plan_calls"], 1)
        with self.assertRaises(ChatError) as reused:
            self.service.answer({**body, "plan_id": planned["plan_id"]})
        self.assertEqual(reused.exception.status, 409)
        self.assertEqual(len(self.runtime.requests), 1)

    def test_a_plan_answers_only_the_request_it_was_made_for(self):
        planned = self.service.plan({"question": "sensor research", "provider": "local"})
        for changed in ({"question": "other research"}, {"question": "sensor research", "effort": "low"},
                        {"question": "sensor research", "web_search": True}):
            with self.subTest(changed=changed), self.assertRaises(ChatError) as caught:
                self.service.answer({"provider": "local", **changed, "plan_id": planned["plan_id"]})
            self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.runtime.requests, [])
        for plan_id, status in (("x" * 32, 409), ("short", 400), ("x" * 31 + "!", 400), (7, 400)):
            with self.subTest(plan_id=plan_id), self.assertRaises(ChatError) as caught:
                self.service.answer({"question": "sensor research", "plan_id": plan_id})
            self.assertEqual(caught.exception.status, status)
        with self.assertRaises(ChatError) as caught:
            self.service.plan({"question": "sensor research", "plan_id": "x" * 32})
        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(self.runtime.requests, [])

    def test_plans_expire_and_only_the_latest_few_are_kept(self):
        body = {"question": "sensor research"}
        planned = self.service.plan(dict(body))
        with patch.object(chat, "PLAN_TTL", -1), self.assertRaises(ChatError) as caught:
            self.service.answer({**body, "plan_id": planned["plan_id"]})
        self.assertEqual(caught.exception.status, 409)
        ids = [self.service.plan(dict(body))["plan_id"] for _ in range(chat.MAX_PLANS + 2)]
        self.assertEqual(len(self.service.plans), chat.MAX_PLANS)
        with self.assertRaises(ChatError):
            self.service.answer({**body, "plan_id": ids[0]})
        self.assertEqual(self.service.answer({**body, "plan_id": ids[-1]})["status"], "completed")

    def test_a_dedicated_route_shows_its_procedure_and_answers_from_the_same_evidence(self):
        def respond(request):
            self.runtime.calls.append(request)
            self.runtime.requests.append(request)
            source = request["sources"][0]
            return {"status": "completed", "model": "m", "data": {"claims": [
                {"text": "소속 검색 범위입니다.", "source_id": source["id"], "quote": source["text"][:20]}]}}
        self.runtime.generate = respond
        body = {"question": "Research Lab의 연구 현황을 알려줘", "provider": "local"}
        planned = self.service.plan(dict(body))
        card = planned["plan"]
        self.assertEqual((card["source"], card["route"], card["goal"]),
                         ("procedure", "institution-survey", "Research Lab의 연구 현황과 성과 흐름"))
        self.assertIn("Research Lab 및 산하 기관", card["scope"])
        self.assertEqual(card["reviewed"], [])
        self.assertEqual(self.runtime.calls, [], "A fixed procedure needs no model plan")
        [(planned_retrieval, _, gathered)] = self.retrievals
        self.assertEqual((planned_retrieval, gathered), (False, ["G1", "G2"]))
        result = self.service.answer({**body, "plan_id": planned["plan_id"]})
        self.assertEqual(len(self.retrievals), 1, "The answer uses the evidence the procedure gathered")
        [answering] = self.runtime.requests
        self.assertEqual([source["id"] for source in answering["sources"]], gathered)
        self.assertEqual((result["status"], result["context"]["retrieval"]), ("completed", "institution-survey"))
        self.assertNotIn("plan_calls", result["settings"])

    def test_an_unanswerable_comparison_is_planned_and_answered_without_a_model(self):
        body = {"question": "Sensor study 와 Thermal imaging 논문을 비교해줘"}
        planned = self.service.plan(dict(body))
        self.assertEqual((planned["plan"]["route"], planned["plan"]["goal"]),
                         ("paper-comparison", "‘Sensor study’, ‘Thermal imaging’ 두 논문의 관계와 차이"))
        self.assertIn("로컬 리뷰 본문을 확인할 수 없어", planned["plan"]["scope"])
        result = self.service.answer({**body, "plan_id": planned["plan_id"]})
        self.assertEqual(result["status"], "insufficient-data")
        self.assertEqual(self.runtime.calls, [])

    def test_a_failed_plan_is_shown_and_the_answer_uses_the_question_keywords(self):
        self.runtime.plan_response = {"status": "failed"}
        body = {"question": "sensor research"}
        planned = self.service.plan(dict(body))
        self.assertEqual((planned["plan"]["source"], planned["plan"]["queries"]), ("keywords", []))
        result = self.service.answer({**body, "plan_id": planned["plan_id"]})
        self.assertEqual(result["context"]["plan_status"], "failed")
        self.assertEqual(len(self.runtime.plan_requests), 1)
        [(planned_retrieval, _, gathered)] = self.retrievals
        [answering] = self.runtime.requests
        self.assertEqual((planned_retrieval, [source["id"] for source in answering["sources"]]), (False, gathered))

    def test_a_file_question_is_planned_with_the_file(self):
        document = self.root / "메모.txt"
        document.write_text("센서 배열의 잡음은 3% 이내였다.")
        file = self.service.files.attach_path(str(document))
        body = {"question": "이 파일의 센서 연구를 요약해 줘", "attachments": [file["id"]]}
        planned = self.service.plan(dict(body))
        card = planned["plan"]
        self.assertEqual((card["source"], card["route"], card["title"]), ("model", "whole-kg-and-files", "첨부파일 질문"))
        self.assertIn("첨부파일 ‘메모.txt’", card["reviewed"])
        [planning] = self.runtime.plan_requests
        excerpt = {source["title"]: source["text"] for source in planning["sources"]}
        self.assertEqual(excerpt["첨부파일: 메모.txt"], "센서 배열의 잡음은 3% 이내였다.")
        self.service.answer({**body, "plan_id": planned["plan_id"]})
        [answering] = self.runtime.requests
        self.assertIn("첨부파일: 메모.txt", {source["title"] for source in answering["sources"]})
        self.assertEqual(len(self.runtime.plan_requests), 1)


class WorkerPlanTests(unittest.TestCase):
    def setUp(self):
        models._pipeline()
        self.enterContext(patch("lib.credentials.resolve_credential",
                                side_effect=AssertionError("Unexpected credential lookup")))
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.enterContext(patch.object(models, "GENERATION_ERROR_LOG", Path(logs.name) / "logs/generation.jsonl"))
        self.enterContext(patch.object(models, "TRIAGE_ERROR_LOG", Path(logs.name) / "logs/triage.jsonl"))

    def exhaust_subscription(self):
        self.enterContext(patch.object(models.subscription_cli, "generate",
                                       side_effect=models.subscription_cli.QuotaExhausted("quota")))

    SOURCES = [{"id": "G1", "title": "KG 집계", "text": '{"논문 수": 3}'},
               {"id": "G2", "title": "Sensor study", "text": "Bolometer readout noise was 3%."}]

    def request(self, provider, effort="low", tokens=4096):
        return {"provider": provider, "model": models.MODELS.get(provider, "test-codex"),
                "params": {"sources": self.SOURCES, "question": "센서란?"},
                "settings": {"effort": effort, "max_output_tokens": tokens},
                "answer_plan": {"question": "센서란?", "history": [], "scope": "KG", "selected": "", "web": []}}

    def test_subscription_plan_reads_evidence_without_calling_an_api(self):
        with patch.object(models.subscription_cli, "generate", return_value=plan_of(keep=["G2"])) as generate, \
                patch.object(models, "_google") as api:
            outcome = models.execute(self.request("google", tokens=None))
        generate.assert_called_once()
        api.assert_not_called()
        provider, sent, system, user, schema = generate.call_args.args
        self.assertEqual(provider, "google")
        self.assertEqual(sent["timeout"], models.PLAN_TIMEOUT)
        self.assertIs(schema, answer_plan.SCHEMA)
        self.assertIn("[G2] Sensor study\nBolometer readout noise was 3%.", user)
        self.assertEqual(outcome["plan"]["keep"], ["G2"])
        self.assertEqual(outcome["generation"], {"calls": 1})

    def test_remote_plan_is_one_bounded_call_over_the_evidence_with_cost(self):
        self.exhaust_subscription()
        with patch.object(models, "_google", return_value=plan_of(goal=" **센서** 정의 ", keep=["G2", "G5"])) as call:
            outcome = models.execute(self.request("google"))
        self.assertEqual(call.call_count, 1)
        sent, system, user, schema = call.call_args.args
        # Gemini's thinking shares the cap, so the pipeline's allowance comes on top of the plan's own room.
        self.assertEqual((sent["settings"]["max_output_tokens"], sent["timeout"]),
                         (models.PLAN_TOKENS + 16_384, models.PLAN_TIMEOUT))
        self.assertIs(schema, answer_plan.SCHEMA)
        self.assertIn("센서란?", user)
        self.assertIn("[G2] Sensor study\nBolometer readout noise was 3%.", user)
        self.assertEqual(outcome["plan"]["keep"], ["G2"], "Only evidence the planner was shown can be kept")
        self.assertEqual((outcome["status"], outcome["provider"], outcome["model"]), ("completed", "google", models.MODELS["google"]))
        self.assertEqual(outcome["plan"]["goal"], "센서 정의")
        self.assertEqual(outcome["generation"]["calls"], 1)
        self.assertEqual(outcome["generation"]["api_fallback"], "subscription_limit")
        self.assertEqual(outcome["generation"]["cost_basis"], "upper_estimate")
        self.assertGreater(outcome["generation"]["estimated_cost_usd"], 0)
        self.assertNotIn("data", outcome)

    def test_codex_keeps_the_unset_token_allowance_and_has_no_cost(self):
        with patch.object(models, "_codex", return_value=plan_of()) as call:
            outcome = models.execute(self.request("codex", tokens=None))
        self.assertIsNone(call.call_args.args[0]["settings"]["max_output_tokens"])
        self.assertEqual(outcome["generation"], {"calls": 1})

    def events(self):
        log = models.GENERATION_ERROR_LOG
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def test_subscription_plan_failure_reports_one_call_and_the_login_issue(self):
        error = models.subscription_cli.CLIError("CLI 로그인 필요")
        with patch.object(models.subscription_cli, "generate", side_effect=error) as generate, \
                patch.object(models, "_anthropic") as api:
            outcome = models.execute(self.request("anthropic", tokens=None))
        generate.assert_called_once()
        api.assert_not_called()
        self.assertEqual(generate.call_args.args[0], "anthropic")
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["generation"], {"calls": 1})
        self.assertTrue(outcome["error"]["safe"])
        self.assertIn("CLI 로그인 필요", outcome["error"]["message"])
        [event] = self.events()
        self.assertEqual((event["stage"], event["phase"], event["provider"]), ("plan", "generation", "anthropic"))
        self.assertIn(event["run_id"], outcome["error"]["message"])

    def test_malformed_plan_fails_with_a_safe_logged_cause(self):
        self.exhaust_subscription()
        for number, data in enumerate(({"goal": "x"}, {**plan_of(), "extra": 1}, {**plan_of(), "queries": []}), 1):
            with self.subTest(data=str(data)[:40]), patch.object(models, "_anthropic", return_value=data):
                outcome = models.execute(self.request("anthropic"))
            self.assertEqual((outcome["status"], outcome["error"]["safe"], outcome["generation"]["calls"]), ("failed", True, 1))
            self.assertIn("답변 계획 결과의 형식을 확인하지 못했습니다. 오류 기록 ", outcome["error"]["message"])
            self.assertIn("(schema_validation: schema_invalid)", outcome["error"]["message"])
            self.assertGreater(outcome["generation"]["estimated_cost_usd"], 0, "The failed call is still paid for")
            event = self.events()[-1]
            self.assertEqual(len(self.events()), number)
            self.assertEqual((event["stage"], event["phase"], event["code"], event["attempt"]),
                             ("plan", "schema_validation", "schema_invalid", 1))
            self.assertIn(event["run_id"], outcome["error"]["message"])

    def test_a_length_stop_is_asked_once_more_with_twice_the_cap(self):
        self.exhaust_subscription()
        for provider in ("anthropic", "google"):
            caps, outcomes = [], [models.OutputLimit("cut"), plan_of()]

            def reply(request, *args):
                caps.append(request["settings"]["max_output_tokens"])
                outcome = outcomes.pop(0)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            with self.subTest(provider=provider), patch.object(models, "_" + provider, side_effect=reply):
                outcome = models.execute(self.request(provider, effort="high"))
            self.assertEqual(outcome["status"], "completed")
            self.assertEqual(caps, [models.PLAN_TOKENS + 16_384, (models.PLAN_TOKENS + 16_384) * 2])
            self.assertEqual(outcome["generation"]["calls"], 2)
        self.assertEqual(self.events(), [], "A plan that came back is not a failure")

    def test_a_second_length_stop_fails_with_its_cause_logged(self):
        self.exhaust_subscription()
        with patch.object(models, "_anthropic", side_effect=models.OutputLimit("cut")) as call:
            outcome = models.execute(self.request("anthropic", effort="max"))
        self.assertEqual(call.call_count, 2)
        message = outcome["error"]["message"]
        self.assertEqual((outcome["status"], outcome["generation"]["calls"]), ("failed", 2))
        for phrase in ("출력 한도 36,864토큰", "두 배로 늘린 재요청 포함", "추론 단계를 낮추거나",
                       "(generation: output_limit)", "다른 모델로 자동 전환하지 않았습니다"):
            self.assertIn(phrase, message)
        [event] = self.events()
        self.assertEqual((event["stage"], event["code"], event["exception_class"], event["attempt"]),
                         ("plan", "output_limit", "OutputLimit", 2))
        # GPT has no cap to raise and Qwen already gets its thinking budget on top: a length stop is final.
        with patch.object(models, "_codex", side_effect=models.OutputLimit("GPT의 긴 답변이 끝났습니다.")) as call:
            outcome = models.execute(self.request("codex", tokens=None))
        self.assertEqual((call.call_count, outcome["status"]), (1, "failed"))
        self.assertIn("GPT의 긴 답변이 끝났습니다.", outcome["error"]["message"])

    def test_the_heaviest_levels_get_twice_the_time_and_a_timeout_names_the_limit(self):
        for effort, seconds in (("xhigh", 300), ("max", 600), ("ultra", 600)):
            with self.subTest(effort=effort), patch.object(models, "_codex", return_value=plan_of()) as call:
                models.execute(self.request("codex", effort=effort, tokens=None))
            self.assertEqual(call.call_args.args[0]["timeout"], seconds)
        import subprocess
        with patch.object(models, "_codex", side_effect=subprocess.TimeoutExpired("codex", 600)):
            outcome = models.execute(self.request("codex", effort="ultra", tokens=None))
        self.assertIn("계획 시간 한도 600초 안에 모델이 답하지 않았습니다.", outcome["error"]["message"])
        self.assertIn("(generation: timeout)", outcome["error"]["message"])
        [event] = self.events()
        self.assertEqual((event["stage"], event["code"], event["provider"]), ("plan", "timeout", "codex"))

    def test_local_plan_uses_the_json_grammar_when_thinking_is_off(self):
        payload = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan_of())}}]}).encode()
        for effort, grammar in (("none", True), ("low", False)):
            chat_stub = RecordingChat(payload)
            with self.subTest(effort=effort), patch("lib.local_llm.open_chat", chat_stub):
                outcome = models.execute(self.request("local", effort=effort))
            [(args, kwargs)] = chat_stub.calls
            self.assertEqual(kwargs["json_schema"] is answer_plan.SCHEMA, grammar)
            self.assertEqual(kwargs["timeout"], models.PLAN_TIMEOUT)
            self.assertEqual(args[2], 2048 + models.THINKING_BUDGETS[effort])
            self.assertEqual(outcome["plan"]["queries"], ["bolometer array"])
            self.assertEqual(outcome["generation"], {"calls": 1})


if __name__ == "__main__":
    unittest.main()
