"""Two-topic intent must survive removal of the original topic names."""
import unittest

from kg import chat_topics, query_intent


class ScopeIntentTests(unittest.TestCase):
    catalog = [{"id": t} for t in ("archive", "meeting", "ai4s-neurips2026", "ai4s-icml2026", "ai4s+scisci")]

    def intent(self, question):
        _, topics = chat_topics.resolve(question, self.catalog)
        return chat_topics.scope_intent(question, self.catalog, topics)

    def test_exclusion_direction_is_independent_of_mention_order(self):
        for question in (
            "#archive 중 #meeting에 속하지 않는 논문은 몇 편?",
            "#archive에서 #meeting을 제외한 논문 수",
            "#meeting을 뺀 #archive 논문 수",
            "#archive에는 있지만 #meeting에는 없는 논문 수",
            "#archive에만 있는 논문 수 (#meeting 제외)",
            "How many papers in #archive but not in #meeting?",
            "#archive - #meeting",
        ):
            with self.subTest(question=question):
                intent = self.intent(question)
                self.assertEqual((intent["kind"], intent["include"], intent["exclude"]),
                                 ("difference", "archive", "meeting"))
                self.assertTrue(query_intent.is_count(intent["query"]), intent["query"])
        reverse = self.intent("#meeting에선 #archive를 제외하고 2024년까지 에너지 논문을 찾아줘")
        self.assertEqual(reverse, dict(kind="difference", include="meeting", exclude="archive",
                                       query="2024년까지 에너지 논문을 찾아줘"))

    def test_comparison_period_belongs_to_the_historical_collection(self):
        for phrase, cutoff in (("과거", None), ("기존", None), ("예전", None), ("이전", None),
                               ("2024년까지", 2025), ("2025년 이전", 2025)):
            with self.subTest(phrase=phrase):
                intent = self.intent(f"#ai4s+scisci의 {phrase} 연구와 #AI4S-neurips의 단백질 연구는 어떻게 달라졌어?")
                self.assertEqual((intent["kind"], intent["past"], intent["cutoff"]), ("compare", True, cutoff))
                self.assertIn("단백질", intent["query"])
                self.assertNotIn("202", intent["query"])
        self.assertFalse(self.intent("#archive와 #meeting의 기존 방법 차이는?")["past"])
        self.assertEqual(self.intent("Compare #archive before 2023 with #meeting")["cutoff"], 2023)
        explicit = self.intent("#meeting과 #archive 2023년부터 2025년까지 성과 비교")
        self.assertIsNone(explicit["cutoff"])
        self.assertIn("2023년부터 2025년까지", explicit["query"])

    def test_subject_inside_historical_phrase(self):
        for q in ("#ai4s-icml2026와 #ai4s+scisci의 과거 단백질 예측 방법을 비교해 줘",
                  "#ai4s-neurips2026 vs #ai4s+scisci 과거",
                  "#ai4s-neurips2026 #ai4s+scisci 과거 AI4S 논문 차이점은?"):
            self.assertTrue(self.intent(q)["past"])
        for phrase in ("과거 성능", "기존 방법", "과거 실험 결과", "past performance"):
            self.assertFalse(self.intent("#archive와 #meeting의 " + phrase + " 비교")["past"])

    def test_global_period_is_not_a_historical_baseline(self):
        for q, period in (("2024년까지 #archive와 #meeting을 비교해 줘", "2024년까지"),
                          ("2024년 이전 #archive와 #meeting의 연구 차이", "2024년 이전"),
                          ("#ai4s-icml2026와 #archive의 2026년 연구 차이", "2026년"),
                          ("#ai4s-icml2026의 2026년 연구와 #archive를 비교", "2026년")):
            with self.subTest(q=q):
                intent = self.intent(q)
                self.assertFalse(intent["past"])
                self.assertIsNone(intent["cutoff"])
                self.assertNotIn("focus_year", intent)
                self.assertIn(period, intent["query"])

    def test_focus_year_and_baseline_are_independent_in_either_order(self):
        for current, earlier, upper in (("2026년", "과거", None), ("2026년 이후", "2025년까지", 2026),
                                        ("2026년", "2024년까지", 2025), ("2026년", "2026년 이전", 2026)):
            focus = f"#ai4s-icml2026의 {current} 단백질 연구"
            archive = f"#ai4s+scisci의 {earlier} 논문"
            for q in (f"{focus}를 {archive}과 비교해 줘", f"{archive}과 {focus}의 차이는?"):
                with self.subTest(q=q):
                    intent = self.intent(q)
                    self.assertEqual((intent["past"], intent["focus_year"], intent["cutoff"]),
                                     (True, 2026, upper))
                    self.assertIn("단백질", intent["query"])
                    self.assertNotIn("202", intent["query"])
                    self.assertNotIn("이후", intent["query"])

    def test_do_not_invent_a_comparison_or_change_explicit_operations(self):
        for phrase in ("모든 논문을 찾아달라", "워크숍 제외 논문 수", "둘 중 하나만 속한 논문 수",
                       "합집합의 추세 비교", "교집합 논문 비교", "비교하지 말고 정리해 줘",
                       "겹치는 논문도 포함해서 비교", "중복 논문을 유지하고 비교", "compare including overlap",
                       "제외하지 않고 비교", "기존 방법과 비교한 논문 찾아줘",
                       "‘2024년까지 논문 비교’라는 논문의 한계", "‘First title’과 ‘Second title’ 비교"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(self.intent("#meeting #archive " + phrase))
