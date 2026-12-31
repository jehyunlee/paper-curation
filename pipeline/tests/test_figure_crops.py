"""Offline, pixel-level regressions for the PDF figures used in paper reviews."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import fitz
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_update_force as engine  # noqa: E402


# Distinct inks let the tests check the actual PNG, independent of PDF block
# order, font metrics, geometry helpers and the exact chosen rendering scale.
BLUE = (0, 65, 205)
TEAL = (0, 150, 165)
CAPTION = (190, 0, 30)
BODY = (155, 0, 195)
Y_LABEL = (0, 125, 0)
X_LABEL = (85, 40, 165)
LEGEND = (230, 120, 0)


def color(ink):
    return tuple(channel / 255 for channel in ink)


def text(page, x, y, value, ink, *, rotate=0, size=10):
    page.insert_text((x, y), value, fontsize=size, color=color(ink), rotate=rotate)


def plot(page, box, ink=BLUE):
    rect = fitz.Rect(box)
    page.draw_rect(rect, color=color(ink), fill=color(ink))
    page.draw_line((rect.x0 + 6, rect.y1 - 9), (rect.x1 - 7, rect.y0 + 10),
                   color=(1, 1, 1), width=2)


def mask(image, ink):
    return np.all(np.abs(image - np.asarray(ink, dtype=np.int16)) < 30, axis=2)


class FigureCropTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name) / "review"
        self.doc = fitz.open()
        self.addCleanup(self.doc.close)

    def extract(self):
        pdf = self.output.parent / "paper.pdf"
        self.doc.save(str(pdf))
        with patch.object(engine, "get_google_key", side_effect=AssertionError("key lookup")) as key:
            result = engine.extract_figures(str(pdf), str(self.output))
        key.assert_not_called()
        return [int(f["name"]) for f in result]

    def image(self, number=1):
        path = self.output / "figures" / f"fig{number}.png"
        self.assertTrue(path.is_file(), path.name)
        with Image.open(path) as image:
            return np.asarray(image.convert("RGB"), dtype=np.int16)

    def assert_clean_plot(self, image, ink=BLUE):
        self.assertTrue(mask(image, ink).any(), "missing graph")
        self.assertFalse(mask(image, CAPTION).any(), "caption leaked into plot")
        self.assertFalse(mask(image, BODY).any(), "body text leaked into plot")

    def test_caption_just_below_plot_is_not_part_of_image(self):
        page = self.doc.new_page()
        plot(page, (86, 135, 500, 312))
        text(page, 86, 328, "Figure 1. Measured loss on the test set.", CAPTION)
        text(page, 86, 350, "The validation data were acquired separately.", BODY)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_trim_outer_white_raster_padding_not_the_gap_between_panels(self):
        page = self.doc.new_page()
        raster = Image.new("RGB", (800, 340), "white")
        draw = ImageDraw.Draw(raster)
        draw.rectangle((90, 70, 340, 270), fill=BLUE)
        draw.rectangle((460, 70, 710, 270), fill=TEAL)
        stream = io.BytesIO()
        raster.save(stream, format="PNG")
        page.insert_image(fitz.Rect(54, 110, 534, 314), stream=stream.getvalue())
        text(page, 80, 336, "Figure 1: Comparison of two validation cohorts.", CAPTION)
        self.extract()
        image = self.image()
        height, width = image.shape[:2]
        left, right = mask(image, BLUE), mask(image, TEAL)
        self.assertTrue(left.any() and right.any(), "a panel disappeared")
        y, x = np.where(left | right)
        outer = max(y.min(), height - y.max() - 1, x.min(), width - x.max() - 1)
        self.assertLess(outer, min(height, width) * 0.10, "outer whitespace retained")
        start, end = np.where(left)[1].max(), np.where(right)[1].min()
        self.assertGreater(end - start, width * 0.12, "internal whitespace collapsed")
        self.assertTrue((image[:, (start + end) // 2] > 245).all())
        self.assert_clean_plot(image)

    def test_labels_beyond_old_margin_and_external_legend_survive(self):
        page = self.doc.new_page()
        text(page, 80, 70, "We summarize training time for the three groups below.", BODY)
        plot(page, (157, 160, 463, 330))
        for y, value in [(171, "0.001"), (244, "0.010"), (323, "0.100")]:
            text(page, 128, y, value, (0, 0, 0), size=9)
        text(page, 108, 296, "Validation loss (log)", Y_LABEL, rotate=90, size=12)
        text(page, 218, 127, "Training     Validation", LEGEND, size=12)
        for x, value in [(158, "0"), (299, "50"), (448, "100")]:
            text(page, x, 346, value, (0, 0, 0), size=9)
        text(page, 268, 364, "Epoch number", X_LABEL, size=12)
        text(page, 125, 384, "Figure 1. Convergence of the optimization.", CAPTION)
        self.extract()
        image = self.image()
        y, x = np.where(mask(image, BLUE))
        self.assertGreater(len(y), 0)
        # Require most of the label length, not just a few surviving pixels.
        for name, ink, axis, span in [
            ("y-axis title", Y_LABEL, 0, np.ptp(y)), ("legend", LEGEND, 1, np.ptp(x)),
            ("x-axis title", X_LABEL, 1, np.ptp(x)),
        ]:
            with self.subTest(label=name):
                pixels = np.where(mask(image, ink))[axis]
                self.assertGreater(pixels.size, 0, name)
                self.assertGreater(np.ptp(pixels), 0.19 * span, name)
        self.assert_clean_plot(image)

    def test_caption_above_plot_does_not_pull_in_preceding_prose(self):
        page = self.doc.new_page()
        text(page, 76, 92, "We used the same validation split for both methods.", BODY)
        text(page, 76, 108, "The following chart reports relative improvement.", BODY)
        text(page, 90, 140, "Fig. 1: Relative improvement over time.", CAPTION)
        plot(page, (90, 152, 495, 323))
        text(page, 76, 345, "The resulting model was stable across multiple seeds.", BODY)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_side_by_side_captions_do_not_share_panel_edges(self):
        page = self.doc.new_page()
        plot(page, (48, 106, 288, 261))
        plot(page, (308, 106, 548, 261), TEAL)
        text(page, 48, 280, "Figure 1. Baseline performance.", CAPTION)
        text(page, 308, 280, "Figure 2. Proposed approach.", CAPTION)
        self.extract()
        for number, own, neighbor in [(1, BLUE, TEAL), (2, TEAL, BLUE)]:
            with self.subTest(number=number):
                image = self.image(number)
                self.assertFalse(mask(image, neighbor).any(), "neighboring plot in crop")
                self.assert_clean_plot(image, own)

    def test_taller_neighbour_keeps_both_panels_and_its_vertical_axis(self):
        page = self.doc.new_page(width=612, height=792)
        plot(page, (52, 78, 294, 250))
        plot(page, (318, 78, 560, 254), TEAL)
        plot(page, (318, 256, 560, 431), LEGEND)
        text(page, 332, 207, "Normalised weight", Y_LABEL, rotate=90)
        text(page, 52, 276, "Figure 1. Short plot.", CAPTION)
        text(page, 318, 455, "Figure 2. Stacked plots.", CAPTION)
        self.extract()
        left, right = self.image(1), self.image(2)
        self.assert_clean_plot(left)
        self.assert_clean_plot(right, TEAL)
        for ink in (Y_LABEL, TEAL, LEGEND):
            self.assertFalse(mask(left, ink).any())
            self.assertTrue(mask(right, ink).any())

    def test_stacked_captions_above_their_panels_keep_the_same_direction(self):
        page = self.doc.new_page()
        text(page, 90, 95, "Figure 1. Measured loss for both optimizers.", CAPTION)
        plot(page, (90, 120, 250, 290))
        plot(page, (268, 120, 430, 290), LEGEND)
        text(page, 90, 309, "Notes: The lines represent monthly averages for a validation subset.", BODY)
        text(page, 90, 354, "Figure 2. Performance by dataset.", CAPTION)
        plot(page, (90, 378, 430, 490), TEAL)
        self.extract()
        self.assert_clean_plot(self.image(1))
        self.assertTrue(mask(self.image(1), LEGEND).any())
        self.assert_clean_plot(self.image(2), TEAL)
        self.assertFalse(mask(self.image(2), BLUE).any())

    def test_stacked_panels_share_the_caption_below_the_lower_panel(self):
        page = self.doc.new_page(width=612, height=792)
        plot(page, (65, 55, 530, 270))
        plot(page, (65, 295, 530, 510), TEAL)
        text(page, 65, 538, "Figure 1. Combined panels.", CAPTION)
        self.extract()
        image = self.image()
        self.assert_clean_plot(image)
        self.assertTrue(mask(image, TEAL).any())

    def test_short_caption_left_aligned_under_both_panels(self):
        page = self.doc.new_page(width=612, height=792)
        plot(page, (52, 65, 290, 350))
        plot(page, (322, 65, 560, 350), TEAL)
        text(page, 52, 373, "Figure 1. A short caption.", CAPTION)
        self.extract()
        image = self.image()
        self.assert_clean_plot(image)
        self.assertTrue(mask(image, TEAL).any())

    def test_long_standalone_axis_label_between_plot_and_caption(self):
        page = self.doc.new_page(width=612, height=792)
        plot(page, (52, 65, 560, 350))
        text(page, 150, 371, "Number of samples acquired during the first stage", X_LABEL)
        text(page, 52, 399, "Figure 1. A short caption.", CAPTION)
        self.extract()
        image = self.image()
        self.assert_clean_plot(image)
        x = np.where(mask(image, X_LABEL))[1]
        self.assertGreater(np.ptp(x), .35 * image.shape[1])

    def test_internal_panel_title_extending_beyond_right_axis(self):
        page = self.doc.new_page(width=612, height=792)
        text(page, 102, 77, "Figure 1: Two conditions.", CAPTION)
        plot(page, (115, 100, 455, 240))
        text(page, 305, 258, "Panel (D): Dept. of Health and Human Serv.", LEGEND)
        plot(page, (115, 270, 455, 390), TEAL)
        self.extract()
        image = self.image()
        self.assert_clean_plot(image)
        self.assertTrue(mask(image, TEAL).any())
        self.assertGreater(np.where(mask(image, LEGEND))[1].max(),
                           np.where(mask(image, BLUE))[1].max() + 50)

    def test_header_and_table_above_horizontal_rule_do_not_become_legends(self):
        page = self.doc.new_page()
        text(page, 180, 65, "Conference proceedings", BODY)
        for x in (85, 120, 185, 265):
            text(page, x, 80, "15.7", BODY)
        page.draw_line((80, 85), (470, 85), color=color(BODY))
        plot(page, (80, 95, 470, 250))
        text(page, 85, 270, "Figure 1: Test results.", CAPTION)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_running_header_and_page_number_above_thick_separator(self):
        page = self.doc.new_page()
        text(page, 64, 35, "4", BODY, size=8)
        text(page, 86, 35, "Smith et al.", BODY, size=8)
        page.draw_rect((55, 42, 540, 44), fill=color(BODY), color=None)
        plot(page, (78, 57, 516, 244))
        text(page, 55, 260, "Fig. 1. Diagram of the model.", CAPTION)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_image_clipped_inside_a_form_cannot_extend_into_the_header(self):
        page = self.doc.new_page()
        text(page, 100, 59, "A running journal header spanning both columns of this article", BODY)
        with fitz.open() as original:
            inner = original.new_page(width=420, height=300)
            raw = io.BytesIO()
            Image.new("RGB", (420, 300), BLUE).save(raw, format="PNG")
            inner.insert_image(inner.rect, stream=raw.getvalue())
            page.show_pdf_page(fitz.Rect(75, 80, 455, 280), original, 0,
                               clip=fitz.Rect(20, 65, 400, 265))
        text(page, 75, 332, "Figure 1. Actual bounds of the image.", CAPTION)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_author_block_does_not_become_figure_legend(self):
        page = self.doc.new_page()
        page.insert_text((323, 133), "Ada Researcher\nresearch@example.org\n"
                         "Faculty of Science\nCampus, USA", color=color(BODY), fontsize=9)
        text(page, 360, 189, "Method   Baseline", LEGEND, size=9)
        plot(page, (318, 196, 558, 365))
        text(page, 318, 381, "Figure 1. A block diagram.", CAPTION)
        self.extract()
        image = self.image()
        self.assert_clean_plot(image)
        self.assertTrue(mask(image, LEGEND).any())

    def _raster_with_thin_marks(self, marks, ink):
        page = self.doc.new_page()
        raster = Image.new("RGB", (900, 500), "white")
        draw = ImageDraw.Draw(raster)
        for x in marks:
            draw.rectangle((x, 0, x + 3, 1), fill=ink)
        draw.rectangle((162, 56, 730, 71), fill=LEGEND)
        draw.rectangle((40, 88, 846, 435), fill=BLUE)
        raw = io.BytesIO()
        raster.save(raw, format="PNG")
        page.insert_image(fitz.Rect(60, 67, 510, 317), stream=raw.getvalue())
        text(page, 60, 344, "Figure 1. Scanned curves.", CAPTION)
        self.extract()
        return self.image()

    def test_detached_partial_line_on_top_edge_of_embedded_scan(self):
        marks = [x + offset for x in range(185, 710, 56) for offset in (0, 7, 19, 36)]
        image = self._raster_with_thin_marks(marks, BODY)
        self.assert_clean_plot(image)
        self.assertTrue(mask(image, LEGEND).any())

    def test_dashed_raster_axis_at_the_edge_survives(self):
        image = self._raster_with_thin_marks(range(185, 710, 12), Y_LABEL)
        self.assert_clean_plot(image)
        self.assertGreater(np.ptp(np.where(mask(image, Y_LABEL))[1]), .55 * image.shape[1])

    def test_top_dashed_axis_is_not_a_detached_text_fragment(self):
        page = self.doc.new_page()
        for x in range(100, 490, 12):
            page.draw_rect((x, 100, x + 5, 101), color=None, fill=color(LEGEND))
        page.draw_rect((85, 100, 515, 350), color=None, fill=(1, 1, 1), fill_opacity=0.001)
        plot(page, (106, 148, 499, 339))
        text(page, 85, 370, "Figure 1. Calibration.", CAPTION)
        self.extract()
        self.assertTrue(mask(self.image(), LEGEND).any())

    def test_sixth_figure_uses_same_crop_without_expanding_review_set(self):
        for n in range(1, 7):
            page = self.doc.new_page()
            plot(page, (82, 102, 514, 265))
            text(page, 82, 282, f"Figure {n}. Precision by operating point.", CAPTION)
        self.assertEqual(self.extract(), [1, 2, 3, 4, 5])
        self.assert_clean_plot(self.image(6))

    def test_late_figures_do_not_replace_an_earlier_number(self):
        for i in range(61):
            page = self.doc.new_page()
            if i in (0, 30, 59, 60):
                num = {0: 1, 30: 1, 59: 2, 60: 3}[i]
                plot(page, (82, 102, 514, 265 if not i else 310), TEAL if i else BLUE)
                text(page, 82, 282 if not i else 327, f"Figure {num}. Sample.", CAPTION)
        self.assertEqual(self.extract(), [1, 2])
        self.assert_clean_plot(self.image(1))
        self.assertFalse(mask(self.image(1), TEAL).any())
        self.assert_clean_plot(self.image(2), TEAL)
        self.assertFalse((self.output / "figures" / "fig3.png").exists())

    def test_two_small_table_borders_above_wide_plot(self):
        page = self.doc.new_page()
        for x in (55, 310):
            text(page, x, 90, "Table 2: Conditions.", BODY)
            text(page, x + 40, 118, "Set 4   15.3   14.1", BODY)
            page.draw_line((x, 125), (x + 230, 125), color=color(BODY))
        plot(page, (55, 140, 540, 288))
        text(page, 55, 310, "Figure 1. Overall accuracy.", CAPTION)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_numbered_sidebar_above_a_chart_is_not_a_panel(self):
        page = self.doc.new_page()
        page.draw_rect((55, 82, 540, 209), color=color(BODY))
        text(page, 65, 98, "Box 12. Prompt example", BODY)
        text(page, 65, 184, "Choose the best model.", BODY)
        plot(page, (55, 226, 540, 310))
        text(page, 55, 328, "Figure 1. Overall accuracy.", CAPTION)
        self.extract()
        self.assert_clean_plot(self.image())

    def test_text_only_figure_with_matching_horizontal_rules(self):
        page = self.doc.new_page()
        text(page, 70, 100, "Unrelated heading", BODY)
        for y in (110, 216):
            page.draw_line((60, y), (530, y), color=color(BLUE))
        text(page, 65, 137, "The red indicator marks the highest return across conditions.", TEAL)
        text(page, 65, 187, "Choose the best model.", LEGEND)
        text(page, 65, 235, "Figure 1. Example task.", CAPTION)
        self.assertEqual(self.extract(), [])
        image = self.image()
        self.assert_clean_plot(image)
        self.assertTrue(mask(image, TEAL).any() and mask(image, LEGEND).any())

    def _continued_frame(self):
        for i in range(3):
            page = self.doc.new_page(width=600, height=800)
            y1 = 385 if i == 2 else 710
            page.draw_rect((55, 67, 541, y1), color=None, fill=(.2, .3, .5))
            page.draw_rect((56, 67 if i else 68, 540, y1 - (i == 2)),
                           color=None, fill=(.9, .92, .94))
            text(page, 60, 36, "Header text", BODY)
            text(page, 60, 756, "Footer text", BODY)
            plot(page, (80, 100, 250, 156), (BLUE, TEAL, LEGEND)[i])
        return page

    def test_join_three_page_frame_with_adjacent_caption_in_reading_order(self):
        page = self._continued_frame()
        text(page, 55, 405, "Figure 1. An extended example.", CAPTION)
        self.assertEqual(self.extract(), [1])
        image = self.image()
        self.assert_clean_plot(image)
        starts = [np.where(mask(image, ink))[0].min() for ink in (BLUE, TEAL, LEGEND)]
        self.assertLess(starts[0], starts[1])
        self.assertLess(starts[1], starts[2])

    def test_frame_on_previous_pages_is_unrelated_to_the_new_figure(self):
        page = self._continued_frame()
        plot(page, (55, 413, 541, 515), X_LABEL)
        text(page, 55, 537, "Figure 1. New plot.", CAPTION)
        self.extract()
        image = self.image()
        self.assert_clean_plot(image, X_LABEL)
        for ink in (BLUE, TEAL, LEGEND):
            self.assertFalse(mask(image, ink).any())

    def test_body_reference_alone_does_not_create_an_orphan_figure(self):
        page = self.doc.new_page()
        text(page, 70, 135, "The baseline model is built from the collected data.", BODY)
        text(page, 70, 154, "The reported numbers are averages from five independent trials.", BODY)
        text(page, 70, 181, "Figure 8 shows how performance changes across the trials.", BODY)
        self.extract()
        self.assertFalse((self.output / "figures" / "fig8.png").exists())

    def test_rotated_page_preserves_both_ends_of_the_graph(self):
        page = self.doc.new_page(width=560, height=800)
        plot(page, (80, 110, 396, 264))
        for x, y, ink in [(82, 112, TEAL), (374, 242, LEGEND)]:
            page.draw_rect(fitz.Rect(x, y, x + 20, y + 20), color=color(ink), fill=color(ink))
        text(page, 80, 282, "Figure 1. A complete chart on a rotated page.", CAPTION)
        page.set_rotation(90)
        self.extract()
        image = self.image()
        self.assertTrue(mask(image, TEAL).any() and mask(image, LEGEND).any(), "lost chart corners")
        self.assert_clean_plot(image)


if __name__ == "__main__":
    unittest.main()
