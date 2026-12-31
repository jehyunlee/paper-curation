"""A PDF may draw every caption word as its own text block."""
from pathlib import Path
import tempfile
import unittest

import fitz
import numpy as np
from PIL import Image

if __package__:
    from . import test_figure_crops as crops
else:
    import test_figure_crops as crops
from lib import figure_crop


def _fragments(page, words, *, x=46, y=300, bold=2):
    for index, word in enumerate(words):
        font = "hebo" if index < bold else "helv"
        page.insert_text((x, y), word, fontsize=10, fontname=font, color=crops.color(crops.CAPTION))
        x += fitz.get_text_length(word, fontsize=10, fontname=font) + 3
        # Interleaved drawing operations prevent PyMuPDF from coalescing the words.
        crops.text(page, 60, 490 + 13 * index, "Other text.", crops.BODY)


class SplitLabelTests(unittest.TestCase):
    def setUp(self):
        self.doc = fitz.open()
        self.addCleanup(self.doc.close)

    def test_bold_number_and_each_caption_word_in_distinct_blocks(self):
        self.doc.new_page()
        page = self.doc.new_page()
        crops.plot(page, (122, 73, 452, 278))
        _fragments(page, ["Figure", "12", "Baseline", "scores", "by", "group."])
        blocks = [b[4].strip() for b in page.get_text("blocks")]
        self.assertIn("Figure", blocks)
        self.assertIn("12", blocks)
        with tempfile.TemporaryDirectory() as tmp:
            slug = Path(tmp) / "result"
            source = Path(tmp) / "paper.pdf"
            self.doc.save(source)
            figs = crops.engine.extract_figures(str(source), str(slug))
            self.assertEqual(figs, [{"name": "12", "page": 1,
                                     "caption": "Figure 12 Baseline scores by group."}])
            with Image.open(slug / "figures" / "fig12.png") as image:
                pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
        self.assertTrue(crops.mask(pixels, crops.BLUE).any())
        self.assertFalse(crops.mask(pixels, crops.CAPTION).any())
        self.assertFalse(crops.mask(pixels, crops.BODY).any())

    def test_number_with_attached_caption_and_neighbouring_regular_figure(self):
        page = self.doc.new_page()
        crops.plot(page, (46, 90, 270, 278))
        crops.plot(page, (319, 90, 555, 278), crops.TEAL)
        _fragments(page, ["Fig.", "3. Trial counts."], bold=0)
        crops.text(page, 319, 300, "Figure 4. Baseline.", crops.CAPTION)
        by_id = {c.number: c for c in figure_crop.candidates(page)}
        self.assertEqual(set(by_id), {3, 4})
        self.assertEqual(by_id[3].caption, "Fig. 3. Trial counts.")
        self.assertEqual(by_id[4].caption, "Figure 4. Baseline.")
        self.assertLess(by_id[3].box.x1, by_id[4].box.x0)

    def test_hyphenated_last_word_continues_in_the_same_column_only(self):
        page = self.doc.new_page()
        crops.plot(page, (46, 90, 262, 278))
        _fragments(page, ["Figure", "3", "Experimental", "com-"])
        crops.text(page, 320, 314, "pletely unrelated.", crops.BODY)
        crops.text(page, 46, 314, "parison. Another sentence.", crops.CAPTION)
        (result,) = figure_crop.candidates(page)
        self.assertEqual(result.caption, "Figure 3 Experimental comparison.")

    def test_split_number_or_panel_reference_does_not_own_nearby_plot(self):
        for words in (["Figure", "1", ".", "2", "Panel", "analysis."],
                      ["Figure", "1.", "12", "Panel", "analysis."],
                      ["Figure", "1", "A", "shows", "the", "results."],
                      ["Fig.", "2", "B", "illustrates", "the", "trend."]):
            with self.subTest(words=words):
                page = self.doc.new_page()
                crops.plot(page, (46, 90, 392, 272))
                _fragments(page, words)
                self.assertEqual(list(figure_crop.candidates(page)), [])

    def test_article_and_alphanumeric_heading_start_real_captions(self):
        for words in (["Figure", "1", "A", "new", "comparison."],
                      ["Figure", "1", ".", "3D", "projection."]):
            with self.subTest(words=words):
                page = self.doc.new_page()
                crops.plot(page, (46, 90, 392, 272))
                _fragments(page, words)
                (result,) = figure_crop.candidates(page)
                self.assertEqual(result.number, 1)
                self.assertEqual(result.caption, " ".join(words))

    def test_references_tables_and_ambiguous_tokens_are_not_captions(self):
        for words, bold in [
                (["Figure", "1", "shows", "the", "results."], 2),
                (["Figure", "1", "in", "the", "appendix."], 2),
                (["Figure", "1", "can", "be", "found", "below."], 2),
                (["Fig.", "3.1", "Other", "text."], 2),
                (["See", "Figure", "1.", "Baseline."], 3),
                (["Fig.", "1).", "Next", "sentence."], 2),
                (["Figure", "1,", "then", "again."], 2),
                (["Figure", "1a", "Subpanel."], 2),
                (["Figure", "1", "Other", "text."], 0),
                (["Figure", "1"], 2),
                (["Table", "1", "Baseline", "scores."], 2)]:
            with self.subTest(words=words):
                page = self.doc.new_page()
                crops.plot(page, (46, 90, 392, 272))
                _fragments(page, words, bold=bold)
                self.assertEqual(list(figure_crop.candidates(page)), [])

    def test_no_join_across_columns_or_rows(self):
        for x, y in [(316, 300), (80, 314)]:
            with self.subTest(x=x, y=y):
                page = self.doc.new_page()
                crops.plot(page, (46, 90, 495, 278))
                _fragments(page, ["Figure"])
                crops.text(page, x, y, "2. Baseline.", crops.CAPTION)
                self.assertEqual(list(figure_crop.candidates(page)), [])


if __name__ == "__main__":
    unittest.main()
