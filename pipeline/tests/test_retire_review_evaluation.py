"""Local migration regression tests. The checkout's docs are never addressed."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import retire_review_evaluation as migration
from lib.review_sections import without_evaluation

RUBRIC = ("## Evaluation\n\n- Novelty: 5/5\n- Technical Soundness: 4/5\n"
          "- Overall: 4/5\n\n**총평**: RETIRED\n\n")
CONTENT = "# Evaluation of retrieval\n\n## How\n\nRecall on the evaluation set is 90%.\n\n"
LINKS = "## Related Papers\n\n[[paper]]\n\n## My Notes\n\nUser's notes\n"
HEADER = "---\ntopic: math\nscores:\n  overall: 4\nscore: 4\nother:\n  score: 1\n---\n"


def page():
    return (
        '.eval-badges { color: red; }\n<main><h2>How</h2><img src="figures/fig5.webp">\n'
        '<div class="section-box"><h2>Evaluation</h2>\n'
        '<div class="eval-badges"><span class="eval-badge">Overall: 4/5</span></div>\n'
        '<p><strong>총평</strong>: RETIRED</p></div>\n'
        '<div class="connections-box">Links</div></main>\n'
        '<script>\nwindow._AUDIO = ' +
        json.dumps({"title": "Evaluation of models", "review": CONTENT + RUBRIC,
                    "connections": [{"score": 65, "text": "KEEP"}]}, ensure_ascii=False) +
        ';\n</script><script src="_figs_inline.js"></script>\n')


class ReviewMigration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.paper = self.root / "docs/papers/1_TEST"
        self.paper.mkdir(parents=True)
        self.md = self.paper / "review.md"
        self.md.write_text(HEADER + CONTENT + RUBRIC + LINKS, encoding="utf-8")
        self.html = self.paper / "index.html"
        self.html.write_text(page(), encoding="utf-8")
        self.index = self.paper.parent / "_papers_index.json"
        self.index.write_text('[{"score":4,"similarity":0.2,"slug":"1_TEST"}]', encoding="utf-8")

    def test_dry_apply_backup_and_second_pass(self):
        orig = {p: p.read_bytes() for p in (self.md, self.html, self.index)}
        self.assertEqual(migration.migrate(self.root)["changed"], 3)
        self.assertFalse((self.root / ".cache").exists())
        self.assertTrue(all(p.read_bytes() == data for p, data in orig.items()))
        summary = migration.migrate(self.root, apply=True)
        self.assertEqual(summary["papers"], {"reviews": 1, "sections": 1, "markdown": 1, "html": 1})
        backup = Path(summary["backup"])
        for path, data in orig.items():
            self.assertEqual((backup / path.relative_to(self.root)).read_bytes(), data)
        self.assertEqual(self.md.read_text(), "---\ntopic: math\nother:\n  score: 1\n---\n" + CONTENT + LINKS)
        self.assertEqual(json.loads(self.index.read_bytes()), [{"similarity": 0.2, "slug": "1_TEST"}])
        html = self.html.read_text()
        self.assertNotIn("RETIRED", html)
        self.assertNotIn("eval-badge", html)
        self.assertIn('<div class="connections-box">Links</div>', html)
        self.assertIn('src="figures/fig5.webp"', html)
        audio = json.JSONDecoder().raw_decode(html.split("window._AUDIO = ")[1])[0]
        self.assertEqual(audio["review"], CONTENT)
        self.assertEqual(audio["connections"], [{"score": 65, "text": "KEEP"}])
        self.assertEqual(migration.migrate(self.root, apply=True)["changed"], 0)

    def test_failure_in_last_phase_rolls_back_contents_and_fingerprints(self):
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (self.md, self.html, self.index)}
        with patch.object(migration, "migrate_search", side_effect=ValueError("bad index")):
            with self.assertRaisesRegex(ValueError, "bad index"):
                migration.migrate(self.root, apply=True)
        for path, expected in before.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), expected)

    def test_unrelated_evaluation_prose_and_code(self):
        md = ("## Evaluation\nOverall: 4/5\nThe authors measured accuracy using five cases.\n\n"
              "## Example\n~~~md\n" + RUBRIC + "~~~\n## Evaluation\n실험 총평을 설명했다.\n")
        self.assertEqual(without_evaluation(md), md)
        html = '<div class="section-box"><h2>Evaluation</h2><p>Accuracy of the model.</p></div>'
        self.assertEqual(migration.clean_page(html), html)

    def test_legacy_duplicate_heading_and_crlf(self):
        md = CONTENT + "## Evaluation\n\n# Evaluation\n\n" + RUBRIC.split("\n\n", 1)[1] + LINKS
        self.assertEqual(without_evaluation(md.replace("\n", "\r\n")),
                         (CONTENT + LINKS).replace("\n", "\r\n"))

    def test_preserve_manual_notes_after_verdict(self):
        for gap in ("", "\n", "\n\n"):
            rubric = RUBRIC.replace("RETIRED", gap + "RETIRED")
            self.assertEqual(without_evaluation(CONTENT + rubric + "    Comments.\n" + LINKS),
                             CONTENT + "    Comments.\n" + LINKS)

    def test_symlink_is_rejected_without_following_it(self):
        elsewhere = self.root / "untouched"
        self.html.rename(elsewhere)
        self.html.symlink_to(elsewhere)
        with self.assertRaises(ValueError):
            migration.migrate(self.root, apply=True)
        self.assertEqual(elsewhere.read_text(), page())
        self.assertIn(RUBRIC, self.md.read_text())


if __name__ == "__main__":
    unittest.main()
