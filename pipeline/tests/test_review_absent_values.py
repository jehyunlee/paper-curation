import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from review_to_html import convert_review
from run_update_force import fix_evaluation_format


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, text):
        self.parts.append(text)


class ReviewAbsentValuesTest(unittest.TestCase):
    def test_missing_ratings_survive_table_conversion_and_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / 'review.md'
            md.write_text('# Review\n\n## How\n\n<해당 내용 없음>\n\n## Evaluation\n\n'
                          '| Criterion | Score |\n| --- | --- |\n'
                          '| Novelty | <해당 내용 없음> |\n| Clarity | 4/5 |\n', encoding='utf-8')
            fix_evaluation_format(tmp)
            rendered = VisibleText()
            rendered.feed(convert_review(str(md), 'ai4s+scisci', tmp, keyless=True))
            text = ' '.join(rendered.parts)
            self.assertIn('Novelty: <해당 내용 없음>', text)
            self.assertIn('Clarity: 4/5', text)
            self.assertIn('Overall: <해당 내용 없음>', text)
            self.assertEqual(text.count('<해당 내용 없음>'), 6)  # How, four unrated criteria, verdict
