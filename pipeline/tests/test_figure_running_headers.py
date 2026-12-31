"""Repeated journal furniture must not displace scientific labels."""
import io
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


class RunningMarginTests(unittest.TestCase):
    def setUp(self):
        self.doc = fitz.open()
        self.addCleanup(self.doc.close)
        for _ in range(3):
            self.doc.new_page(width=612, height=792)

    def _prose(self, index=0):
        self.doc[index].insert_textbox(
            (60, 61, 552, 732), "This paragraph describes how the observations were recorded. " * 92,
            fontsize=9)

    def _plot(self, index=1):
        page = self.doc[index]
        crops.text(page, 212, 58, "Baseline and proposed method", crops.LEGEND)
        crops.plot(page, (62, 73, 550, 230))
        crops.text(page, 62, 249, "Figure 1. A synthetic measurement.", crops.CAPTION)

    def _render(self, index=1):
        page = self.doc[index]
        crop = max(figure_crop.candidates(page), key=lambda c: c.rank)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "figure.png"
            self.assertTrue(figure_crop.render(page, crop.box, path))
            with Image.open(path) as image:
                pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
        self.assertTrue(crops.mask(pixels, crops.BLUE).any())
        self.assertFalse(crops.mask(pixels, crops.CAPTION).any())
        return pixels

    def test_header_is_separate_from_the_external_legend(self):
        for index in (0, 1):
            crops.text(self.doc[index], 68, 32, "Journal of Synthetic Tests", crops.BODY)
        self._prose()
        self._plot()
        image = self._render()
        self.assertFalse(crops.mask(image, crops.BODY).any())
        self.assertTrue(crops.mask(image, crops.LEGEND).any())

    def test_standalone_page_number_matches_the_previous_prose_page(self):
        for index in (0, 1):
            crops.text(self.doc[index], 537, 32, str(index + 1), crops.BODY)
        self._prose()
        self._plot()
        image = self._render()
        self.assertFalse(crops.mask(image, crops.BODY).any())
        self.assertTrue(crops.mask(image, crops.LEGEND).any())

    def test_alternating_header_has_printed_page_numbers_two_apart(self):
        for index in (0, 2):
            crops.text(self.doc[index], 68, 32, "Journal of Synthetic Tests", crops.BODY)
            crops.text(self.doc[index], 520, 32, str(127 + index), crops.BODY)
        self._prose()
        self._plot(2)
        image = self._render(2)
        self.assertFalse(crops.mask(image, crops.BODY).any())
        self.assertTrue(crops.mask(image, crops.LEGEND).any())

    def test_unchanged_numeric_tick_is_not_a_page_number(self):
        for index in (0, 1):
            crops.text(self.doc[index], 537, 32, "2", crops.Y_LABEL)
        self._prose()
        self._plot()
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_sequential_numbers_moving_between_columns_are_preserved(self):
        for index in (0, 1):
            crops.text(self.doc[index], 68 if index == 0 else 537, 32, str(index + 1), crops.Y_LABEL)
        self._prose()
        self._plot()
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_multiple_ticks_are_not_a_folio(self):
        for index in (0, 1):
            for x, value in ((68, "0"), (280, "1"), (537, str(index + 1))):
                crops.text(self.doc[index], x, 32, value, crops.Y_LABEL)
        self._prose()
        self._plot()
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_matching_numbers_with_different_legends_are_not_discarded(self):
        for index in (0, 1):
            crops.text(self.doc[index], 68, 32, ("Baseline", "Proposed")[index], crops.LEGEND)
            crops.text(self.doc[index], 537, 32, str(index + 1), crops.Y_LABEL)
        self._prose()
        self._plot()
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_matching_sequence_on_adjacent_plots_is_not_a_page_number(self):
        for index in (0, 1):
            crops.text(self.doc[index], 537, 32, str(index + 1), crops.Y_LABEL)
            self._plot(index)
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_logo_repeats_on_following_prose_page(self):
        stream = io.BytesIO()
        Image.new("RGB", (90, 22), crops.BODY).save(stream, format="PNG")
        for index in (1, 2):
            self.doc[index].insert_image((65, 12, 155, 34), stream=stream.getvalue())
        self._prose(2)
        self._plot()
        image = self._render()
        self.assertFalse(crops.mask(image, crops.BODY).any())
        self.assertTrue(crops.mask(image, crops.LEGEND).any())

    def test_footer_below_x_axis_with_caption_above_graph(self):
        for index in (0, 1):
            crops.text(self.doc[index], 65, 769, "Annual Survey of Measurements", crops.BODY)
        self._prose()
        page = self.doc[1]
        crops.text(page, 62, 520, "Figure 1. Observations by year.", crops.CAPTION)
        crops.plot(page, (62, 535, 550, 722))
        crops.text(page, 237, 742, "Observation year", crops.X_LABEL)
        image = self._render()
        self.assertFalse(crops.mask(image, crops.BODY).any())
        self.assertTrue(crops.mask(image, crops.X_LABEL).any())

    def test_matching_legends_above_two_plots_are_preserved(self):
        for index in (0, 1):
            crops.text(self.doc[index], 68, 32, "Measured average", crops.Y_LABEL)
            self._plot(index)
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_no_clear_gap_keeps_the_repeated_label(self):
        for index in (0, 1):
            crops.text(self.doc[index], 68, 45, "Measured average", crops.Y_LABEL)
        self._prose()
        self._plot()
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_one_off_or_shifted_label_is_not_a_header(self):
        for index in (0, 1):
            crops.text(self.doc[index], 68 + 50 * index, 32, "Measured average", crops.Y_LABEL)
        self._prose()
        self._plot()
        self.assertTrue(crops.mask(self._render(), crops.Y_LABEL).any())

    def test_first_page_and_full_page_scan_keep_their_original_bounds(self):
        for index in range(3):
            crops.text(self.doc[index], 68, 32, "Measured average", crops.Y_LABEL)
        self._prose(2)
        stream = io.BytesIO()
        Image.new("RGB", (306, 396), "white").save(stream, format="PNG")
        page = self.doc[1]
        page.insert_image(page.rect, stream=stream.getvalue(), overlay=False)
        for index in (0, 1):
            self._plot(index)
            self.assertTrue(crops.mask(self._render(index), crops.Y_LABEL).any())
