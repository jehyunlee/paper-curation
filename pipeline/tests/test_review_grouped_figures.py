"""Images on one review line share a caption and export together."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_to_html as renderer


class GroupedFiguresTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paper = Path(tmp.name) / '001_Example'
        figures = self.paper / 'figures'
        figures.mkdir(parents=True)
        for n in (3, 4):
            Image.new('RGB', (20, 10), (n * 50, 0, 0)).save(figures / f'fig{n}.webp')
        self.review = self.paper / 'review.md'
        self.review.write_text(
            '# Paper\n\n## How\n\n![Figure 3](figures/fig3.webp) ![Figure 4](figures/fig4.webp)\n'
            '*두 그림의 설명*\n\n본문', encoding='utf-8')

    def test_group_has_one_caption_and_exports_both_images(self):
        with patch.dict(os.environ, PC_PUBLIC_BUILD='0'):
            html = renderer.convert_review(self.review, 'ai4s', str(self.paper), keyless=True)
        self.assertEqual(html.count('class="review-fig"'), 1)
        self.assertEqual(html.count('class="fig-caption"'), 1)
        self.assertLess(html.index('src="figures/fig3.webp"'), html.index('src="figures/fig4.webp"'))
        self.assertIn('<p class="fig-caption"><em>두 그림의 설명</em></p></div>', html)
        js = (self.paper / renderer.PAYLOAD_NAME).read_text(encoding='utf-8')
        mapping = json.loads(js.split('window._FIG_INLINE = ')[1].rstrip(';\n'))
        self.assertEqual(set(mapping), {'figures/fig3.webp', 'figures/fig4.webp'})
        self.assertTrue(all(value.startswith('data:image/webp;base64,') for value in mapping.values()))

    def test_three_consecutive_images_and_inline_caption(self):
        html = renderer.md_section_to_html(
            '![A](a.png)![B](b.png)   ![C](c.png) *설명*\n\n다음 문단')
        self.assertEqual(html.count('<img '), 3)
        self.assertEqual(html.count('class="review-fig"'), 1)
        self.assertTrue(html.endswith('<p class="fig-caption"><em>설명</em></p></div>\n<p>다음 문단</p>'))

    def test_missing_files_do_not_hide_surviving_images_or_leave_orphan_captions(self):
        missing = '![absent](figures/fig1.webp)'
        good = '![A & B](figures/fig3.webp)'
        for images in (good, missing + good, good + ' ' + missing, f'{missing} {good} {missing}'):
            with self.subTest(images=images):
                html = renderer.md_section_to_html(images + ' *설명*', self.paper)
                self.assertEqual(html.count('<img '), 1)
                self.assertIn('alt="A &amp; B"', html)
                self.assertIn('<p class="fig-caption"><em>설명</em></p></div>', html)
        html = renderer.md_section_to_html(f'{missing} {missing}\n\n*설명*\n\n본문', self.paper)
        self.assertEqual(html, '<p>본문</p>')

    def test_public_license_applies_to_whole_group(self):
        with patch.dict(os.environ, PC_PUBLIC_BUILD='1'), \
             patch.object(renderer, '_paper_topics', return_value=['ai4s']), \
             patch.object(renderer, '_deploy_topics', return_value={'ai4s'}), \
             patch.object(renderer, '_paper_topic_views', return_value=([], {})):
            for license_name, expected in [('publisher', 0), ('cc-by', 2)]:
                with self.subTest(license_name=license_name):
                    html = renderer.convert_review(self.review, 'ai4s', str(self.paper),
                                                   public_license=renderer._lic.normalize(license_name))
                    self.assertEqual(html.count('<img src="figures/'), expected)
                    self.assertEqual(html.count('class="fig-gated"'), int(not expected))
                    self.assertEqual(html.count('class="fig-caption"'), 1)
                    self.assertFalse((self.paper / renderer.PAYLOAD_NAME).exists())
