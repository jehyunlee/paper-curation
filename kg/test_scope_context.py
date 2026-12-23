"""Calendar and question-context checks, independent of the clock and graph."""
import unittest
from datetime import date

from kg.scope_context import normalize


class ScopeContextTests(unittest.TestCase):
    previous = "#ai4s-neurips2026과 #ai4s+scisci 과거 논문을 비교해줘"
    history = [{"role": "user", "content": "#다른토픽의 논문은?"},
               {"role": "user", "content": previous},
               {"role": "assistant", "content": "관련 없는 #토픽과 2020년"}]

    def normalized(self, question):
        return normalize(question, self.history, today=date(2026, 1, 1))

    def test_calendar_years_and_ranges(self):
        for original, resolved in (
            ("올해와 작년의 연구", "2026년과 2025년의 연구"),
            ("지난해는 3편인데 올해는 몇 편?", "2025년은 3편인데 2026년은 몇 편?"),
            ("재작년부터 지난해까지의 연구", "2024년부터 2025년까지의 연구"),
            ("금년에 발표된 논문", "2026년에 발표된 논문"),
        ):
            with self.subTest(original=original):
                text, note, inherited = self.normalized(original)
                self.assertEqual(text, resolved)
                self.assertIn(resolved[:5], note)
                self.assertNotIn("연구", note)
                self.assertFalse(inherited)

    def test_year_words_in_other_contexts(self):
        for question in ("작년에 읽었던 논문", "지난해 내가 봤던 논문", "재작년 말에 저장한 논문",
                         "‘올해 나온 AI 연구’ 논문의 저자는?", '논문 "작년"의 저자는?',
                         "https://example.org/올해/#작년 의 논문", "#올해 #논문-작년 논문 수",
                         "10.1234/올해", "@작년.md", "작년-v2"):
            with self.subTest(question=question):
                self.assertEqual(self.normalized(question), (question, "", ""))
        self.assertEqual(self.normalized('올해 "지난해 연구"와 작년에 읽었던 논문')[0],
                         '2026년 "지난해 연구"와 작년에 읽었던 논문')

    def test_explicit_continuations_keep_only_the_previous_user_turn(self):
        for prefix in ("그중", "그 중에서", "이전 검색 범위에서", "앞서 검색한 범위에서",
                       "같은 검색 범위에서", "같은 조건으로", "위 두 토픽의", "그 두 그룹에서"):
            with self.subTest(prefix=prefix):
                text, note, inherited = self.normalized(prefix + " 작년에 발표한 논문은?")
                self.assertEqual(text, "2025년에 발표한 논문은?")
                self.assertIn("2025년", note)
                self.assertEqual(inherited, self.previous)

    def test_new_scope_does_not_inherit(self):
        for question in ("유전체 논문 수", "그중 #scisci의 논문은?", "그중 전체 그래프에서 찾아 줘",
                         "같은 조건으로 전체 KG에서 검색해 줘", "이전 논문과 비교해 줘",
                         "같은 조건으로 현재 토픽을 분석해 줘", "그중국어 논문"):
            with self.subTest(question=question):
                self.assertEqual(self.normalized(question), (question, "", ""))
        self.assertEqual(normalize("그중 논문은?", self.history[-1:]), ("그중 논문은?", "", ""))
