"""Scope changes across ordinary turns using the real KG count and retrieval code."""
import unittest

from kg import test_content_followup, test_planned_scope


class ScopeEditTests(unittest.TestCase):
    def setUp(self):
        fixture = test_planned_scope.PlannedScopeTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.build()
        self.service = fixture.service

    @staticmethod
    def history(questions):
        return [dict(role="user", content=q) for q in questions] + [
            dict(role="assistant", content="별도의 #robots-lab 토픽과 2021년 연구를 제안함")]

    def resolve(self, question, *previous):
        return self.service.corpus.resolve_scope(question, self.history(previous), {}, ())

    def test_consecutive_additions_exclusions_recent_and_whole_period(self):
        turns = []
        for text, topics, count in (
            ("#ai4s+scisci 2025년 논문 수", ["ai4s+scisci"], 1),
            ("2024년도 포함해", ["ai4s+scisci"], 2),
            ("#robotics도 포함해", ["ai4s+scisci", "robotics"], 2),
            ("2026년도 추가해", ["ai4s+scisci", "robotics"], 5),
            ("#ai4s+scisci는 빼고", ["robotics"], 1),
            ("전체 기간", ["robotics"], 2),
            ("최근 2년으로 좁혀줘", ["robotics"], 1),
            ("2023년도 포함해", ["robotics"], 2),
            ("그중 2026년만 봐줘", ["robotics"], 1),
            ("연도 제한을 풀고 다시 집계해줘", ["robotics"], 2),
        ):
            with self.subTest(text=text):
                result = self.service.plan(dict(question=text, history=self.history(turns)), inline_graph=True)
                self.assertEqual(result["provider"], "kg")
                self.assertEqual(result["context"]["filter_topics"], topics)
                self.assertEqual(result["context"]["paper_count"], count)
            turns.append(text)

    def test_subject_and_year_survive_changes_of_analysis_axis(self):
        turns = ["#ai4s+scisci 2025년 단백질 예측 방법을 설명해줘"]
        for text in ("그럼 한계는?", "방법만 더 자세히 설명해줘", "실험 조건은?"):
            scope = self.resolve(text, *turns)
            self.assertTrue(scope.continuation)
            self.assertEqual(scope.topics, ["ai4s+scisci"])
            self.assertIn("2025년 단백질 예측", scope.question)
            self.assertNotIn("단백질", scope.web_query)
            self.assertNotIn("2021", scope.question)
            _, refs, _ = self.service.corpus.retrieve(text, self.history(turns), {}, resolution=scope,
                                                       specialized=False, allow_embeddings=False)
            self.assertEqual([c["label"] for c in refs if c["kind"] == "paper"], ["단백질 예측 previous"])
            turns.append(text)

    def test_difference_inherits_until_an_explicit_change_or_reset(self):
        base = "#ai4s+scisci 중 #ai4s-icml2026에 없는 2025년 논문 수"
        extended = self.resolve("2024년도 포함해", base)
        self.assertEqual(extended.mode, "difference")
        nodes = self.service.corpus._view({})["nodes"]
        self.assertEqual({nodes[k]["slug"] for k in extended.groups["ai4s+scisci"]},
                         {"earlier", "previous", "contemporary", "undated"})
        for text in ("전체 KG에서 논문 수", "이전 조건을 무시하고 논문 수", "새 질문으로 2024년 논문 수",
                     "배터리 관련 연구의 한계는?", "논문 수", "#robotics 논문 수"):
            r = self.resolve(text, base, "2024년도 포함해")
            self.assertFalse(r.continuation)
            self.assertNotIn("ai4s+scisci", r.topics)
            self.assertNotIn("2025년", r.question)


class ShortFieldEditTests(unittest.TestCase):
    def test_field_particle_or_switch_preserves_comparison_and_axis(self):
        case = test_content_followup.ContentFollowupTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        turns = [test_content_followup.ATTACHED, test_content_followup.FOLLOWUP, "그중 의료만"]
        files = [test_content_followup.LIST]
        for text, fields in (("재료는?", ("재료와 화학 설계",)),
                             ("재료도", ("의료와 뇌과학", "재료와 화학 설계")),
                             ("재료 분야로 바꿔", ("재료와 화학 설계",)),
                             ("이번엔 재료로 봐줘", ("재료와 화학 설계",)),
                             ("그럼 의학은?", ("의료와 뇌과학",)),
                             ("그중 생명과학은?", ("분자와 생명과학",))):
            for prefix in (turns, [*turns, "한계는?"]):
                with self.subTest(text=text, previous=prefix[-1]):
                    result = case.resolve(text, *prefix, files=files)
                    self.assertTrue(result.continuation and result.content_comparison)
                    self.assertEqual(result.fields, fields)
                    self.assertEqual(result.cutoff, 2026)
                    self.assertEqual(result.groups[test_content_followup.CURRENT], {"protein"})
                    if prefix[-1] == "한계는?":
                        self.assertIn("한계", result.question)
        self.assertFalse(case.resolve("재료는?").content_comparison)
        self.assertFalse(case.resolve("재료는 어떻게 재활용돼?", *turns).content_comparison)
        self.assertFalse(case.resolve("재료도", "이 논문의 제목은?").content_comparison)
