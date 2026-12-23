"""Resolve qualitative follow-ups from the preceding user's actual comparison."""
from pathlib import Path
import unittest
from unittest.mock import patch

from kg import chat_topics, query_scope, topic_contrast


CURRENT = "ai4s-neurips2026"
HISTORY = "ai4s+scisci"
QUESTION = (f"#{CURRENT} 에서 발표된 AI for Science 연구 내용들이 #{HISTORY} 에 등장하는 과거 논문들과 "
            "구분되는 차이점은?")
ATTACHED = QUESTION + " AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다."
FOLLOWUP = "비중보다 연구 분야별 내용면에서의 차이를 설명해줘"
SHIFT = "편수 말고, 분야별로 내용별로 NeurIPS2026에서의 변화 지점을 짚어줘."
LIST = dict(text="Natural/Applied Science 1편, Robotics & Computer Science",
            outline=[dict(path=["AI Scientist 1편"], href="/papers/protein/")])


class ContentFollowupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(query_scope.research, "_metadata", return_value={}))

        def paper(slug, year, current=False, work=None):
            return dict(kind="paper", slug=slug, work_id=work or slug, date=str(year),
                        topics=[CURRENT, HISTORY] if current else [HISTORY])

        self.view = dict(catalog_topics=[dict(id=t) for t in (CURRENT, HISTORY, "another")],
                         nodes=dict(protein=paper("protein", 2026, True),
                                    excluded=paper("weather", 2026, True),
                                    copy=paper("weather-preprint", 2025, work="weather"),
                                    previous=paper("previous", 2025), prior=paper("prior", 2024),
                                    today=paper("other", 2026), unknown=paper("unknown", "")))

    def resolve(self, question, *turns, files=()):
        history = [dict(role="user", content=q) for q in turns]
        history.append(dict(role="assistant", content="#another 2023년 비교"))
        return query_scope.resolve(Path("."), self.view, question, history, files)

    def test_attachment_and_both_comparison_populations_survive_the_followup(self):
        for raw, history in ((FOLLOWUP, (ATTACHED,)), (ATTACHED + "\n\n" + FOLLOWUP, ())):
            result = self.resolve(raw, *history, files=[LIST])
            self.assertTrue(result.content_comparison)
            self.assertEqual(result.question, FOLLOWUP)
            self.assertEqual(result.web_query, FOLLOWUP)
            self.assertEqual(result.contrast, chat_topics.resolve(ATTACHED, self.view["catalog_topics"])[0])
            self.assertEqual(result.topics, [CURRENT, HISTORY])
            self.assertEqual(result.mode, "compare")
            self.assertEqual(result.cutoff, 2026)
            self.assertIn("2025년까지", result.note)
            self.assertIn("Natural/Applied Science", result.note)
            self.assertEqual(result.groups, {CURRENT: {"protein"}, HISTORY: {"previous", "prior"}})
            self.assertEqual(topic_contrast._attached_scope(result.contrast, result.topics, [LIST])[2], {"protein"})

    def test_free_form_axis_switch_preserves_both_cohorts_and_attachment(self):
        for text in (SHIFT, "비율 대신 각 분야에 어떤 변화가 생겼는지 차근차근 풀어줄래?",
                     "편수는 빼고 주제별로 연구 내용이 어떻게 변했는지 사례를 들어 볼래?",
                     "비중보다는 영역별로 어디가 어떻게 바뀌었는지 콕 집어 줘",
                     "분야별로 NeurIPS 2026에서 두드러지는 방법론의 차이를 조목조목 짚어 봐.",
                     "연구 내용이 이전과 비교해 어떻게 변했는지 한 문단씩 써줘.",
                     "세부 분류별로 각 연구가 어떤 질문을 던졌는지, 그 결과는 어땠는지 살펴봐"):
            with self.subTest(text=text):
                r = self.resolve(text, ATTACHED, files=[LIST])
                self.assertTrue(r.content_comparison and r.continuation)
                self.assertEqual(r.question, text)
                self.assertEqual(r.mode, "compare")
                self.assertEqual(r.cutoff, 2026)
                self.assertEqual(r.topics, [CURRENT, HISTORY])
                self.assertEqual(r.groups, {CURRENT: {"protein"}, HISTORY: {"previous", "prior"}})
                self.assertIn("Natural/Applied Science", r.contrast)
        with self.assertRaisesRegex(ValueError, "다시 첨부"):
            self.resolve(SHIFT, ATTACHED)

    def test_axis_switch_after_narrowing_and_emergence_does_not_reset_fields(self):
        doc = dict(LIST, outline=[dict(path=["소재 Materials 1편", "AI Scientist 1편"], href="/papers/protein/")])
        emerging = "세부 분류별로 새로 등장한 연구 사례를 정리해줘"
        for turns in ((ATTACHED, emerging), (ATTACHED, FOLLOWUP, "소재만"),
                      (ATTACHED, emerging, "그중 소재만"), (ATTACHED, "소재만", emerging)):
            with self.subTest(turns=turns):
                r = self.resolve(SHIFT, *turns, files=[doc])
                self.assertTrue(r.content_comparison and r.continuation)
                self.assertEqual(r.question, SHIFT)
                self.assertEqual(r.axis, "연구 내용의 변화")
                self.assertEqual(r.fields, ("소재",) if any("소재" in t for t in turns) else ())
                self.assertEqual(r.groups, {CURRENT: {"protein"}, HISTORY: {"previous", "prior"}})
        self.assertEqual(self.resolve("그중 소재만", ATTACHED, SHIFT, files=[doc]).axis, "연구 내용의 변화")

    def test_explicit_scope_subject_or_negative_comparison_overrides_axis_cues(self):
        for text in ("2024년 " + SHIFT, SHIFT.replace("NeurIPS2026", "NeurIPS2025"),
                     SHIFT.replace("NeurIPS2026", "ICML 2026"), "최근 3년간 " + SHIFT,
                     "작년 " + SHIFT, "전체 KG에서 " + SHIFT, "새 질문, " + SHIFT, "#another " + SHIFT,
                     "편수 말고, 단백질 예측 연구의 분야별 변화 지점을 짚어줘",
                     "배터리 논문의 분야별 내용과 결과를 비교해 줘",
                     "분야별로 LLM 기반 연구 내용의 변화를 요약해줘",
                     "분야별로 논문 수의 변화를 비교해 줘", "분야별 비중과 연구 결과를 비교해 줘",
                     "분야별로 내용은 비교하지 말고 주요 결과만 설명해 줘",
                     "연구 내용의 변화는 말고 분야별 방법을 찾아줘",
                     "분야별로 연구 내용을 비교하지 마", "분야별 연구 결과의 변화는 비교 없이 설명해 줘"):
            with self.subTest(text=text):
                self.assertFalse(self.resolve(text, ATTACHED, FOLLOWUP, files=[LIST]).content_comparison)
        for previous in ("#another 토픽의 최근 논문을 찾아줘", "새 질문, 기후 모델의 성과는?",
                         "분야별 기상 예측 방법을 비교해줘", "단백질 구조 예측 연구만 설명해줘"):
            with self.subTest(previous=previous):
                self.assertFalse(self.resolve(SHIFT, ATTACHED, previous, files=[LIST]).content_comparison)

    def test_attached_section_references_and_meeting_edition_across_turns(self):
        doc = dict(text="Natural/Applied Science 3편, Robotics & Computer Science", outline=[
            dict(path=[field, "Knowledge Discovery 1편", kind], href=f"/papers/{slug}/")
            for field, kind, slug in (("소재 Materials 2편", "실험 1편", "protein"),
                                      ("소재 Materials 2편", "계산 1편", "other"),
                                      ("화학 Chemistry 1편", "계산 1편", "weather"))])
        second = "논문의 편수보다 내용면에서 NeurIPS 발표들의 발전 상황들을 정리해줘"
        third = "소재 분야만 한정해서 NeurIPS2026 이전 대비 이후 발전된 내용을 정리해봐"
        history = [ATTACHED, second]
        scope = self.resolve(second, ATTACHED, files=[doc])
        self.assertTrue(scope.content_comparison)
        self.assertEqual(scope.topics, [CURRENT, HISTORY])
        self.assertEqual(scope.axis, "연구의 발전")
        for text, names in ((third, ("소재",)), ("‘소재’ 분야만", ("소재",)), ("Materials", ("소재",)),
                            ("소재 및 화학", ("소재", "화학")), ("소재, 화학 분야만", ("소재", "화학")),
                            ("소재는 제외해줘", ("화학",)), ("소재 중 실험 분야만", ("소재 내 실험",))):
            with self.subTest(text=text):
                result = self.resolve(text, *history, files=[doc])
                self.assertEqual(result.fields, names)
                self.assertTrue(result.continuation and result.content_comparison)
                self.assertEqual(result.cutoff, 2026)
        self.assertEqual(topic_contrast.category_members(["소재 내 실험"], doc), {"소재 내 실험": {"protein"}})
        self.assertEqual(self.resolve("그중 실험만", *history, third, files=[doc]).fields, ("소재 내 실험",))
        self.assertEqual(self.resolve("한계는?", *history, third, files=[doc]).fields, ("소재",))
        for query in (third.replace("NeurIPS2026", "ICML2026"), third.replace("2026", "2025"),
                      "새 질문, " + third, "NeurIPS 2026 발표 중 2024년 연구와의 차이를 설명해줘"):
            self.assertFalse(self.resolve(query, *history, files=[doc]).content_comparison)

    def test_missing_invalid_or_unrelated_science_list_never_widens_scope(self):
        for files in ([], [LIST, LIST], [dict(text="Notes")],
                      [dict(LIST, text=LIST["text"].replace("1편", "2편"))],
                      [dict(LIST, outline=[dict(path=["AI Scientist 1편"], href="/papers/prior/")])]):
            with self.subTest(files=files), self.assertRaisesRegex(ValueError, "다시 첨부"):
                self.resolve(FOLLOWUP, ATTACHED, files=files)

    def test_related_axis_requests_preserve_cutoff_across_turns(self):
        for text in ("분야별 연구 방법과 결과를 비교해 줘", "비중 대신 분야별로 검증 방식을 알려줘",
                     "그럼 연구 방법은 어떻게 달라졌어?", "연구 분야별로 내용상의 차이를 알려줘",
                     "분야별 주요 성과와 한계는?", "각 분야의 연구 결과를 정리해줘",
                     "비중 말고 각 분야에서 어떤 연구를 했는지 알려줘", "분야별 평가 방식은 어떻게 다른지 궁금해"):
            with self.subTest(text=text):
                result = self.resolve(text, QUESTION.replace("과거", "2024년까지"), FOLLOWUP)
                self.assertTrue(result.content_comparison)
                self.assertEqual(result.question, text)
                self.assertEqual(result.cutoff, 2025)
                self.assertEqual(result.groups, {CURRENT: {"protein", "excluded"}, HISTORY: {"prior"}})

    def test_annual_comparison_keeps_original_years_without_altering_new_question(self):
        annual = "2025년과 2026년 AI for Science 연구 동향은 어떻게 달라졌어?"
        for prefix in ("", f"#{HISTORY} "):
            result = self.resolve(FOLLOWUP, prefix + annual)
            self.assertTrue(result.content_comparison)
            self.assertEqual(result.contrast, annual)
            self.assertEqual(result.topics, [HISTORY] if prefix else [])
            self.assertEqual(result.question, FOLLOWUP)
            self.assertIn("2025년", result.note)
            self.assertIn("2026년", result.note)

    def test_emergence_inherits_the_same_cohorts_not_an_unrestricted_search(self):
        for text in ("논문 편수보다 세부 분류별로 연구 내용면에서 과거에 등장하지 않던 연구가 새롭게 등장한 사례를 정리해줘",
                     "세부 분류별로 새로 나타난 연구는?", "논문 수보다는 새롭게 등장한 세부 주제를 보여줘",
                     "예전에는 보이지 않던 사례를 알려줘", "과거에 없던 연구 사례를 찾아줘",
                     "기존에 보고되지 않았던 연구를 세부 분류별로 알려줘",
                     "이번에는 세부 분류별로 어떤 연구가 새로 등장한 건지 알려줘",
                     "이번에는 과거에 없던 사례 중심으로 정리해줘", "신규 연구 주제만 정리해줘"):
            with self.subTest(text=text):
                resolved = self.resolve(text, ATTACHED, files=[LIST])
                self.assertTrue(resolved.continuation and resolved.content_comparison)
                self.assertEqual(resolved.axis, query_scope.emergence.AXIS)
                self.assertEqual(resolved.groups, {CURRENT: {"protein"}, HISTORY: {"previous", "prior"}})
        turns = [QUESTION, FOLLOWUP, "세부 분류별로 새로 나타난 연구는?"]
        result = self.resolve("그중 의료만", *turns)
        self.assertEqual(result.axis, query_scope.emergence.AXIS)
        self.assertEqual(result.fields, ("의료와 뇌과학",))
        self.assertEqual(self.resolve("비중 표도 다시", *turns).axis, "")
        self.assertEqual(self.resolve("이번에는 방법은?", *turns).axis, "방법")
        for text in ("#another 과거에 없던 연구 사례를 정리해줘", "2024년 새로 등장한 연구는?",
                     "ICML2026에서 새로 등장한 사례는?", "새로 등장하지 않은 연구는?",
                     "과거에 없던 단백질 예측 사례를 설명해줘", "새로 등장한 사례 말고 기존 주제를 보여줘"):
            with self.subTest(text=text):
                self.assertNotEqual(self.resolve(text, ATTACHED, files=[LIST]).axis, query_scope.emergence.AXIS)

    def test_change_fields_then_return_to_the_original_share_table(self):
        turns = [QUESTION, FOLLOWUP]
        for text, expected in (("그중 의료만", ("의료와 뇌과학",)),
                               ("재료도 추가", ("의료와 뇌과학", "재료와 화학 설계")),
                               ("의료는 빼고", ("재료와 화학 설계",)),
                               ("이번에는 한계는?", ("재료와 화학 설계",)),
                               ("다시 전체 분야로 넓혀줘", ())):
            r = self.resolve(text, *turns)
            self.assertTrue(r.continuation and r.content_comparison)
            self.assertEqual(r.fields, expected)
            self.assertEqual(r.cutoff, 2026)
            turns.append(text)
        r = self.resolve("비중 표도 다시", *turns)
        self.assertTrue(r.continuation)
        self.assertFalse(r.content_comparison)
        self.assertEqual(r.contrast, self.resolve(QUESTION).contrast)

    def test_changing_year_after_content_view_still_checks_list_and_groups(self):
        turns = [ATTACHED, FOLLOWUP, "그중 의료만"]
        with self.assertRaisesRegex(ValueError, "다시 첨부"):
            self.resolve("그중 2025년 논문 수", *turns)
        r = self.resolve("그중 2025년 논문 수", *turns, files=[LIST])
        self.assertEqual(r.groups, {CURRENT: {"protein"}, HISTORY: {"previous", "prior"}})
        self.assertTrue(r.continuation)
        self.assertEqual(r.mode, "subset")
        self.assertIn("2025년", r.question)
        self.assertEqual(r.fields, ("의료와 뇌과학",))

    def test_field_only_changes_preserve_the_requested_analysis_axis(self):
        turns = [QUESTION, "분야별 한계는?"]
        for text in ("그중 의료만", "재료도 추가", "다시 전체 분야로 넓혀줘"):
            r = self.resolve(text, *turns)
            self.assertIn("한계", r.question)
            self.assertEqual(r.web_query, text.removeprefix("그중 "))
            turns.append(text)
        turns.extend(["이번에는 방법은?", "그중 의료만"])
        r = self.resolve("2025년만 봐줘", *turns)
        self.assertIn("방법", r.question)
        self.assertNotIn("한계", r.question)
        self.assertEqual(r.fields, ("의료와 뇌과학",))

    def test_unrelated_question_or_prior_turn_does_not_trigger_comparison(self):
        for text in ("#another 분야별 연구 방법을 비교해줘", "단백질 예측 분야별 방법을 비교해줘",
                     "기상 예측 연구의 차이점을 설명해줘", "논문 수는 몇 편이야?", "분야별 비중을 비교해줘",
                     "2025년과 2026년 연구 방법을 비교해줘", "최근 3년간 분야별 연구 결과는?",
                     "분야별 결과를 비교하지 말고 설명해줘"):
            with self.subTest(text=text):
                resolved = self.resolve(text, ATTACHED)
                self.assertFalse(resolved.content_comparison)
                self.assertNotIn(CURRENT, resolved.topics)
        self.assertFalse(self.resolve(FOLLOWUP, QUESTION, "다른 논문을 찾아줘").content_comparison)
        self.assertFalse(self.resolve(FOLLOWUP, QUESTION + " 기상 예측 분야만").content_comparison)
        self.assertFalse(self.resolve(FOLLOWUP).content_comparison)
