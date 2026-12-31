"""Offline tests for PDF page boundaries in a split framed figure."""
from pathlib import Path
import sys
import unittest

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.figure_continuation import continued_frame  # noqa: E402


def frame(page, y0, y1, *, top=0, bottom=0, x=60, side=.5,
          outer=(.1, .3, .5), inner=(.93, .95, .99)):
    page.draw_rect((x, y0, 540, y1), color=None, fill=outer)
    page.draw_rect((x + side, y0 + top, 540 - side, y1 - bottom), color=None, fill=inner)
    page.insert_text((x + 10, y0 + top + 14), "Text inside this fragment")


def detect(page):
    return continued_frame(page, page.get_cdrawings(extended=True))


class FigureContinuationTests(unittest.TestCase):
    def test_collects_complete_chain_in_reading_order_only(self):
        for length in (2, 3, 6, 7):
            with self.subTest(pages=length), fitz.open() as doc:
                page = doc.new_page(width=600, height=800)
                frame(page, 70, 240, bottom=.5)
                frame(page, 360, 712, top=14)
                for _ in range(length - 2):
                    frame(doc.new_page(width=600, height=800), 70, 710)
                page = doc.new_page(width=600, height=800)
                frame(page, 70, 165, bottom=.5)
                frame(page, 183, 415, top=.5, bottom=.5)
                result = detect(page)
                if length == 7:
                    self.assertIsNone(result)
                    continue
                current, earlier = result
                self.assertEqual(current, fitz.Rect(60, 70, 540, 165))
                self.assertEqual(earlier[0], (0, fitz.Rect(60, 360, 540, 712)))
                self.assertEqual(earlier[1:], tuple(
                    (i, fitz.Rect(60, 70, 540, 710)) for i in range(1, length - 1)))

    def test_rejects_mismatched_or_closed_frames(self):
        for prior, current in [
            ({"bottom": .5}, {}), ({}, {"top": .5}), ({"x": 55}, {}),
            ({"outer": (.2, .3, .5)}, {}), ({"inner": (.9, .95, .99)}, {}),
            ({"side": 1}, {}), ({"y1": 490}, {}), ({}, {"y0": 175}),
            ({"top": 0}, {}),  # missing first page of a longer chain
        ]:
            with self.subTest(prior=prior, current=current), fitz.open() as doc:
                frame(doc.new_page(width=600, height=800),
                      **({"y0": 70, "y1": 710, "top": 12} | prior))
                page = doc.new_page(width=600, height=800)
                frame(page, **({"y0": 70, "y1": 320, "bottom": .5} | current))
                self.assertIsNone(detect(page))

    def test_never_skips_an_intervening_page(self):
        with fitz.open() as doc:
            frame(doc.new_page(width=600, height=800), 70, 710, top=.5)
            self.assertIsNone(detect(doc[0]))
            doc.new_page(width=600, height=800)
            page = doc.new_page(width=600, height=800)
            frame(page, 70, 140, bottom=.5)
            self.assertIsNone(detect(page))


if __name__ == "__main__":
    unittest.main()
