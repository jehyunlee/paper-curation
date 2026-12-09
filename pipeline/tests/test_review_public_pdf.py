"""Canonical paper PDF links are independent of a visitor's Zotero library."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_to_html as renderer


class PublicPdfTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paper = Path(tmp.name) / '001_Example'
        self.paper.mkdir()

    def sidecar(self, **fields):
        (self.paper / 'bibliography.json').write_text(json.dumps(fields), encoding='utf-8')

    def render(self, text, keyless=True):
        review = self.paper / 'review.md'
        review.write_text(text, encoding='utf-8')
        return renderer.convert_review(review, 'ai4s', str(self.paper), keyless=keyless)

    def test_openresearcher_version_from_matching_original_only(self):
        self.sidecar(zotero={'url': 'https://arxiv.org/abs/2603.20278'})
        review = ('# OpenResearcher\n\n> **저자**: Example\n\n## Evidence\n'
                  '[타 논문 원문](https://arxiv.org/pdf/2211.11111v3) '
                  '[arXiv v2 원문](https://arxiv.org/pdf/2603.20278v2)')
        with patch.object(renderer, '_zotero_keys', side_effect=AssertionError):
            html = self.render(review)
        self.assertIn('<a class="public-pdf" href="https://arxiv.org/pdf/2603.20278v2"', html)
        self.assertNotIn('zotero://open-pdf', html)

    def test_openreview_and_local_attachment_are_independent(self):
        self.sidecar(zotero={'url': 'https://openreview.net/forum?id=abc_xyz-2'})
        for keys in ({}, {self.paper.name: 'TEST1234'}):
            with self.subTest(keys=keys), patch.object(renderer, '_zotero_keys', return_value=keys):
                html = self.render('# Paper\n\n> **저자**: Example', keyless=False)
                self.assertIn('class="public-pdf" href="https://openreview.net/pdf?id=abc_xyz-2"', html)
                self.assertEqual('zotero://open-pdf/library/items/TEST1234' in html, bool(keys))

    def test_header_source_without_sidecar(self):
        html = self.render('# Paper\n\n> **저자**: Example | **DOI**: '
                           '[arXiv](https://doi.org/10.48550/arXiv.2603.20278)')
        self.assertIn('class="public-pdf" href="https://arxiv.org/pdf/2603.20278"', html)

    def test_local_attachment_without_metadata_line(self):
        with patch.object(renderer, '_zotero_keys', return_value={self.paper.name: 'TEST1234'}):
            html = self.render('# Paper\n\n## Essence\nDescription.', keyless=False)
        self.assertIn('zotero://open-pdf/library/items/TEST1234', html)
        self.assertNotIn('class="public-pdf"', html)

    def test_pinned_author_pdf_with_escaped_filename(self):
        url = 'https://raw.githubusercontent.com/author/project/' + 'a'*40 + '/Why%20now%3F.pdf'
        self.sidecar(verified_original_pdf={'url': url, 'sha256': 'b'*64})
        self.assertIn(f'class="public-pdf" href="{url}"', self.render('# Paper\n'))

    def test_no_inferred_publisher_pdf_or_citation_as_identity(self):
        text = ('---\ndoi: 10.1234/example\n---\n# Paper\n\n## References\n'
                '> **저자**: Other | **URL**: [other](https://openreview.net/forum?id=other)\n'
                '[원문](https://arxiv.org/pdf/2603.20278v2)')
        for url in ('https://doi.org/10.1234/example', 'file:///private/paper.pdf',
                    'https://openreview.net.evil.example/pdf?id=other',
                    'https://openreview.net/pdf?id=other&token=secret'):
            with self.subTest(url=url):
                self.sidecar(zotero={'url': url})
                self.assertNotIn('class="public-pdf"', self.render(text))

    def test_verified_receipt_is_link_only_and_hash_is_not_published(self):
        url = 'https://sevvandi.github.io/assets/docs/Graphons_NeurIPS_2026_Writeup.pdf'
        for digest in ('b' * 64, '', 'not-a-hash'):
            self.sidecar(verified_original_pdf={'url': url, 'sha256': digest})
            html = self.render('# Graphons\n')
            self.assertEqual(f'class="public-pdf" href="{url}"' in html, len(digest) == 64)
            self.assertNotIn('b' * 64, html)

    def test_nd_public_header_retains_only_original_link_not_review_or_local_button(self):
        with patch.dict(os.environ, PC_PUBLIC_BUILD='1', PC_ND_POLICY='suppress'), \
             patch.object(renderer, '_paper_topics', return_value=['ai4s']), \
             patch.object(renderer, '_deploy_topics', return_value={'ai4s'}), \
             patch.object(renderer, '_zotero_keys', return_value={self.paper.name: 'TEST1234'}), \
             patch.object(renderer, '_portable_url', return_value='https://arxiv.org/abs/2603.20278'):
            html = self.render('---\nlicense: CC BY-ND 4.0\ndoi: 10.48550/arXiv.2603.20278\n---\n'
                               '# Paper\n\n> **저자**: Author\n\n## Essence\nSuppressed passage.', keyless=False)
        self.assertIn('class="public-pdf" href="https://arxiv.org/pdf/2603.20278"', html)
        self.assertNotIn('Suppressed passage.', html)
        self.assertNotIn('zotero://open-pdf', html)


if __name__ == '__main__':
    unittest.main()
