"""Review figure choices use the writer's candidates and real local files."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_update_force as engine
from review_to_html import convert_review


def candidate(number):
    return {"name": str(number), "caption": f"Figure {number}. Example {number}."}


class ReviewFigureSelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paper = Path(tmp.name)
        self.folder = self.paper / "figures"
        self.folder.mkdir()
        (self.paper / "text.md").write_text("Synthetic review source.", encoding="utf-8")

    def image(self, name):
        Image.new("RGB", (40, 30), "navy").save(self.folder / name)

    def write(self, figures, *, cached=False, **choices):
        data = {key: "검증용 서술입니다. " * 8 for key in engine._REVIEW_STR_TAGS}
        data.update(dict.fromkeys(engine._REVIEW_INT_TAGS, 0))
        data.update(choices)
        with patch("lib.text_providers.generate_structured", return_value={"data": data}) as call, \
                patch.object(engine.data_artifacts, "analyze", return_value=[]):
            self.assertTrue(engine.write_review({"title": "Test"}, str(self.paper), figures))
            self.assertEqual(call.call_count, 0 if cached else 1)
        return (self.paper / "review.md").read_text(encoding="utf-8")

    def test_all_zero_prefers_one_and_renders_with_offline_payload(self):
        self.image("fig2.png")
        self.image("fig1.webp")
        md = self.write([candidate(2), candidate(1)])
        self.assertEqual(md.count("!["), 1)
        self.assertIn("## Essence\n\n![Figure 1](figures/fig1.webp)\n\n*Figure 1. Example 1.*", md)
        html = convert_review(str(self.paper / "review.md"), "ai4s", str(self.paper), keyless=True)
        self.assertEqual(html.count('<img src="figures/fig1.webp"'), 1)
        payload = (self.paper / "_figs_inline.js").read_text(encoding="utf-8")
        self.assertIn("data:image/webp;base64,", payload)
        self.assertNotIn("figures/fig2.png", payload)

    def test_invalid_choices_use_first_available_candidate_even_on_cache_hit(self):
        self.image("fig4.png")
        figures = [candidate(1), candidate(3), candidate(4)]
        choices = {"fig_essence": 1, "fig_achievement": 17, "fig_how": 3}
        md = self.write(figures, **choices)
        self.assertIn("![Figure 4](figures/fig4.png)", md)
        self.image("fig3.webp")
        md = self.write(figures, cached=True)
        self.assertEqual(md.count("!["), 1)
        self.assertIn("## How\n\n![Figure 3](figures/fig3.webp)", md)
        self.assertNotIn("Example 4", md)

    def test_honors_available_selections_without_filling_empty_slots(self):
        for name in ("fig1.png", "fig3.png", "fig3.webp", "fig4.webp"):
            self.image(name)
        md = self.write([candidate(i) for i in range(1, 5)], fig_essence=2,
                        fig_achievement=4, fig_how=3)
        self.assertEqual(md.count("!["), 2)
        self.assertIn("## Achievement\n\n![Figure 4](figures/fig4.webp)", md)
        self.assertIn("## How\n\n![Figure 3](figures/fig3.png)", md)

    def test_disk_only_extras_and_unusable_files_are_never_picked(self):
        self.image("fig1.png")
        self.assertNotIn("![", self.write([]))
        (self.folder / "fig2.png").symlink_to("fig1.png")
        (self.folder / "fig3.png").write_bytes(b"not an image")
        self.image("fig4.png")
        self.image("fig5.png")
        figures = [candidate(2), candidate(3), dict(candidate(4), fallback=True),
                   dict(candidate(5), caption="Figure 6. Wrong number."), candidate("../1")]
        self.assertNotIn("![", self.write(figures, fig_how=2))

    def test_undecodable_webp_is_skipped_even_with_a_valid_header(self):
        # A 40 × 30 lossless WebP with a broken pixel stream. Pillow can
        # open the container and verify its header without decoding a frame.
        (self.folder / "fig1.webp").write_bytes(bytes.fromhex(
            "524946461c000000574542505650384c0f0000002f27400700f81051c0fe0722a2ff0100"))
        self.image("fig2.png")
        md = self.write([candidate(1), candidate(2)], fig_how=1)
        self.assertEqual(md.count("!["), 1)
        self.assertIn("## Essence\n\n![Figure 2](figures/fig2.png)", md)
