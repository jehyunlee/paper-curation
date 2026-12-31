"""Offline regressions for layouts encountered during review figure checks."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
import numpy as np
from PIL import Image

if __package__:
    from . import test_figure_crops as crops
else:  # unittest discover -s pipeline/tests
    import test_figure_crops as crops


class FigureCorpusLayoutTests(unittest.TestCase):
    def setUp(self):
        self.doc = fitz.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=612, height=792)

    def _extract(self, number=1):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "paper.pdf"
            self.doc.save(pdf)
            output = Path(tmp) / "review"
            with patch.object(crops.engine, "get_google_key", side_effect=AssertionError("key lookup")) as key:
                crops.engine.extract_figures(str(pdf), str(output))
            key.assert_not_called()
            path = output / "figures" / f"fig{number}.png"
            self.assertTrue(path.is_file(), f"missing {path.name}")
            with Image.open(path) as png:
                image = np.asarray(png.convert("RGB"), dtype=np.int16)
        self.assertTrue(crops.mask(image, crops.BLUE).any(), "missing graph")
        self.assertFalse(crops.mask(image, crops.CAPTION).any(), "caption in graph")
        self.assertFalse(crops.mask(image, crops.BODY).any(), "unrelated text or table in graph")
        return image

    def test_centered_byline_with_superscripts_and_numbered_affiliations(self):
        page = self.page
        for x, name, number in [(158, "Alice Cooper", "1"), (261, "Bruno Torres", "2"),
                                (368, "Casey Lee", "1,2")]:
            crops.text(page, x, 112, name, crops.BODY, size=11)
            end = x + fitz.get_text_length(name, fontsize=11)
            crops.text(page, end + 1, 108, number, crops.BODY, size=7)
        for x, number, name in [(168, "1", "North University"), (318, "2", "City Research Institute")]:
            crops.text(page, x, 126, number, crops.BODY, size=7)
            crops.text(page, x + 6, 130, name, crops.BODY)
        crops.plot(page, (70, 153, 542, 325))
        crops.text(page, 70, 345, "Figure 1. Model overview.", crops.CAPTION)
        self._extract()

    def test_split_bold_appendix_heading_is_not_a_legend(self):
        page = self.doc.new_page(width=612, height=792)
        for x, value in [(70, "A"), (102, "Attention Sinks Validation")]:
            page.insert_text((x, 88), value, fontname="hebo", fontsize=12,
                             color=crops.color(crops.BODY))
        crops.plot(page, (70, 107, 542, 312))
        crops.text(page, 70, 330, "Figure 1. Attention at each layer.", crops.CAPTION)
        self._extract()

    def test_matching_wide_panels_with_a_large_annotated_gap(self):
        page = self.page
        crops.plot(page, (65, 63, 547, 248))
        crops.text(page, 256, 268, "(a) Baseline", crops.LEGEND)
        crops.text(page, 256, 310, "(b) Proposed", crops.X_LABEL)
        crops.plot(page, (65, 323, 547, 508), crops.TEAL)
        crops.text(page, 65, 529, "Figure 1. Evaluation under two conditions.", crops.CAPTION)
        image = self._extract()
        for ink in (crops.LEGEND, crops.X_LABEL, crops.TEAL):
            self.assertTrue(crops.mask(image, ink).any(), "lost panel or annotation")
        top = np.where(crops.mask(image, crops.BLUE))[0]
        bottom = np.where(crops.mask(image, crops.TEAL))[0]
        self.assertGreater(bottom.min() - top.max(), .3 * np.ptp(bottom))
        self.assertAlmostEqual(np.ptp(top) / np.ptp(bottom), 1, delta=.03)

    def test_filled_table_rows_above_plot_are_not_panels(self):
        page = self.page
        crops.text(page, 70, 85, "Table 1. Validation scores.", crops.BODY)
        for i in range(6):
            y = 96 + i * 15
            page.draw_rect((70, y, 542, y + 15), color=None,
                           fill=crops.color(crops.BODY) if i % 2 else (.9, .88, .95))
            page.draw_line((70, y), (542, y), color=crops.color(crops.BODY))
            for x, value in [(80, f"Run {i + 1}"), (260, "0.84"), (430, "0.73")]:
                crops.text(page, x, y + 11, value, (0, 0, 0), size=9)
        page.draw_line((70, 186), (542, 186), color=crops.color(crops.BODY))
        crops.plot(page, (70, 201, 542, 376))
        crops.text(page, 70, 396, "Figure 1. Scores by trial.", crops.CAPTION)
        self._extract()

    def test_caption_number_and_text_in_separate_blocks_on_the_same_row(self):
        page = self.page
        crops.plot(page, (153, 105, 459, 284))
        crops.text(page, 65, 303, "Figure 3.", crops.CAPTION)
        # An intervening PDF text operation splits the caption into two blocks.
        crops.text(page, 65, 333, "We repeated this experiment with different random seeds.", crops.BODY)
        crops.text(page, 118, 303, "Validation accuracy by training step for each model.", crops.CAPTION)
        self.assertGreater(len(page.get_text("blocks")), 2)
        self._extract(3)

    def test_stacked_panels_keep_every_line_of_their_descriptions(self):
        page = self.page
        labels = [
            (231, "(a) Model performance in the reference group after calibration.", crops.LEGEND),
            (244, "Each point represents the average across all validation trials.", crops.X_LABEL),
            (435, "(b) Model performance in the held-out group after calibration.", crops.Y_LABEL),
            (448, "Shading indicates the range across all validation trials.", (130, 85, 10)),
        ]
        crops.plot(page, (70, 73, 542, 213))
        crops.plot(page, (70, 277, 542, 417), crops.TEAL)
        for y, line, ink in labels:
            crops.text(page, 78, y, line, ink)
        crops.text(page, 70, 470, "Figure 1. Performance across both groups.", crops.CAPTION)
        image = self._extract()
        self.assertTrue(crops.mask(image, crops.TEAL).any(), "lost lower panel")
        scale = np.ptp(np.where(crops.mask(image, crops.BLUE))[1]) / 472
        for _, line, ink in labels:
            with self.subTest(line=line):
                y, x = np.where(crops.mask(image, ink))
                self.assertGreater(x.size, 0, "missing panel description")
                self.assertGreater(np.ptp(x), .95 * scale * fitz.get_text_length(line, fontsize=10))
                self.assertGreater(np.ptp(y), 7 * scale, "vertically clipped panel description")


if __name__ == "__main__":
    unittest.main()
