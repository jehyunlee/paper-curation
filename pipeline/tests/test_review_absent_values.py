import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from review_to_html import convert_review
from salvage_reviews import salvage


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, text):
        self.parts.append(text)


class ReviewAbsentValuesTest(unittest.TestCase):
    def test_legacy_ratings_are_not_rendered_as_scores_or_absent_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / 'review.md'
            md.write_text('# Evaluation of new systems\n\n## How\n\n<해당 내용 없음>\n\n## Evaluation\n\n'
                          '| Criterion | Score |\n| --- | --- |\n'
                          '| Novelty | <해당 내용 없음> |\n| Clarity | 4/5 |\n'
                          '**총평**: OLD-OPINION\n\n'
                          '## Evaluation metrics\n\nModel Evaluation accuracy reached 92%.\n'
                          '## 평가 방법\n\n기준 모델을 같은 데이터로 검증했다.\n', encoding='utf-8')
            rendered = VisibleText()
            html = convert_review(str(md), 'ai4s+scisci', tmp, keyless=True)
            rendered.feed(html)
            text = ' '.join(rendered.parts)
            for token in ('<h2>Evaluation</h2>', 'eval-badge', 'OLD-OPINION', '4/5', 'Novelty'):
                self.assertNotIn(token, html)
            self.assertEqual(text.count('<해당 내용 없음>'), 1)
            self.assertIn('Evaluation of new systems', text)
            self.assertIn('Evaluation metrics', text)
            self.assertIn('Model Evaluation accuracy reached 92%.', text)
            self.assertIn('기준 모델을 같은 데이터로 검증했다.', text)

    def test_scientific_evaluation_without_a_review_rubric_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / 'review.md'
            md.write_text('# Study\n\n## Evaluation\n\nThe model achieved 92% accuracy.\n',
                          encoding='utf-8')
            html = convert_review(str(md), 'ai4s+scisci', tmp, keyless=True)
            self.assertIn('The model achieved 92% accuracy.', html)

    def test_salvage_preserves_artifacts_and_related_papers_without_scores(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / 'review.md'
            source = ('---\ntopic: bio\nessence: "bad</essence>"\nscore: 4\nscores:\n'
                      '  overall: 4\n---\n# Evaluation of methods\n\n## Essence\n\n'
                      '<essence>Scientific result</essence><known>Background</known>'
                      '<limitation>Generalization</limitation><overall>5</overall>'
                      '<verdict>OLD-OPINION</verdict>\n\n## Motivation\n\n- **Known**:\n\n'
                      '### Data Artifacts\n\n- Dataset evidence.\n\n'
                      '## Evaluation\n\n- Overall: 4/5\n\n'
                      '## Related Papers\n\n- [[papers/1/review|Evaluation of model B]]\n')
            md.write_text(source, encoding='utf-8')
            self.assertTrue(salvage(tmp).startswith('FIXED'))
            repaired = md.read_text(encoding='utf-8')
            for value in ('topic: bio', 'Generalization', 'Scientific result', '### Data Artifacts',
                          'Dataset evidence.', '## Related Papers', '[[papers/1/review|Evaluation of model B]]'):
                self.assertIn(value, repaired)
            for token in ('score:', 'scores:', '## Evaluation', '/5', 'OLD-OPINION', '**총평**'):
                self.assertNotIn(token, repaired)
            self.assertEqual(salvage(tmp), 'clean')
            self.assertEqual(md.with_name('review.md.broken.bak').read_text(encoding='utf-8'), source)
