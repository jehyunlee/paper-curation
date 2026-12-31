"""Single-review recropping, entirely inside synthetic temporary corpora."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import fitz
from PIL import Image

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))
import recrop_review as tool

TITLE = "Synthetic scientific axis label preservation study"
TEXT = (TITLE + "\nResearchers compare benchmark performance across independent datasets. "
        "Experiments measure accuracy uncertainty reproducibility calibration robustness "
        "generalization methodology evaluation evidence analysis prediction discovery "
        "science observations controls measurements distributions systems results.")


class RecropTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.root = self.base / "repo"
        self.slug = "001_합성연구"
        self.paper = self.root / "docs" / "papers" / self.slug
        (self.paper / "figures").mkdir(parents=True)
        self.pdf = self.base / "source.pdf"
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_textbox(fitz.Rect(40, 30, 550, 150), TEXT, fontsize=10)
            page.draw_rect(fitz.Rect(100, 180, 450, 450), fill=(0.2, 0.5, 0.8))
            page.insert_text((100, 480), "Figure 1. Synthetic plotted observation.")
            doc.save(self.pdf)
            original = page.get_text()
        (self.paper / "text.md").write_text(original, encoding="utf-8")
        (self.paper / "review.md").write_text("# " + TITLE + "\nOriginal review.\n", encoding="utf-8")
        (self.paper / "index.html").write_text(
            '<img src="figures/fig1.png"><img src="figures/fig6.webp">'
            '<img src="figures/manual.png">', encoding="utf-8")
        (self.paper / "bibliography.json").write_text('{"keep":"unchanged"}', encoding="utf-8")
        (self.paper / "_figs_inline.js").write_text("old payload", encoding="utf-8")
        for name in ("fig1.png", "fig6.webp", "manual.png"):
            Image.new("RGB", (100, 90), "red").save(self.paper / "figures" / name)
        self.fake = patch.object(tool, "_extract", side_effect=self.extract)
        self.extract_call = self.fake.start()
        self.addCleanup(self.fake.stop)

    def extract(self, pdf, directory):
        (directory / "figures").mkdir()
        for number in (1, 6, 19):
            Image.new("RGB", (120 + number, 80 + number), "blue").save(directory / "figures" / f"fig{number}.png")
        return []  # extras need not appear in the extractor's return value

    def run_tool(self, **kwargs):
        return tool.recrop(self.slug, self.pdf, root=self.root, **kwargs)

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def test_default_is_dry_run_and_creates_no_corpus_files(self):
        before = self.snapshot()
        result = self.run_tool()
        self.assertEqual(result["status"], "preview")
        self.assertEqual(set(result["figures"]), {"fig1.png", "fig6.webp"})
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / ".cache").exists())

    def test_preview_is_new_external_directory_and_preserves_formats(self):
        before = self.snapshot()
        preview = self.base / "preview"
        self.run_tool(preview_dir=preview)
        self.assertEqual({p.name for p in preview.iterdir()}, {"fig1.png", "fig6.webp"})
        for name, expected in (("fig1.png", "PNG"), ("fig6.webp", "WEBP")):
            with Image.open(preview / name) as image:
                self.assertEqual(image.format, expected)
        self.assertEqual(before, self.snapshot())
        with self.assertRaises(ValueError):
            self.run_tool(preview_dir=preview)
        with self.assertRaises(ValueError):
            self.run_tool(preview_dir=self.root / "preview")

    def test_apply_preserves_everything_except_selected_images_and_payload(self):
        before = {p.name: p.read_bytes() for p in self.paper.iterdir() if p.is_file()}
        images = {p.name: p.read_bytes() for p in (self.paper / "figures").iterdir()}
        result = self.run_tool(apply=True)
        self.assertEqual(result["status"], "applied")
        self.assertFalse((self.paper / "figures" / "fig19.png").exists())
        for name, content in before.items():
            if name != tool.PAYLOAD:
                self.assertEqual((self.paper / name).read_bytes(), content)
        self.assertEqual((self.paper / "figures" / "manual.png").read_bytes(), images["manual.png"])
        self.assertNotEqual((self.paper / tool.PAYLOAD).read_bytes(), before[tool.PAYLOAD])
        self.assertIn("window._FIG_INLINE", (self.paper / tool.PAYLOAD).read_text())
        backup = Path(result["backup"])
        self.assertEqual((backup / "figures" / "fig1.png").read_bytes(), images["fig1.png"])
        self.assertEqual((backup / tool.PAYLOAD).read_bytes(), before[tool.PAYLOAD])
        self.assertEqual(json.loads((backup / "manifest.json").read_text())["slug"], self.slug)

    def test_selection_includes_extra_and_does_not_change_other_figure(self):
        before = (self.paper / "figures" / "fig1.png").read_bytes()
        result = self.run_tool(figures=[6], apply=True)
        self.assertEqual(set(result["figures"]), {"fig6.webp"})
        self.assertEqual((self.paper / "figures" / "fig1.png").read_bytes(), before)

    def test_no_backup_keeps_permissions_and_reports_applied(self):
        image = self.paper / "figures/fig1.png"
        image.chmod(0o640)
        before = image.read_bytes()
        with patch.object(tool, "_backup", side_effect=AssertionError("unexpected backup")):
            result = self.run_tool(apply=True, backup=False)
        self.assertEqual(result["status"], "applied")
        self.assertIsNone(result["backup"])
        self.assertFalse((self.root / ".cache").exists())
        self.assertNotEqual(image.read_bytes(), before)
        self.assertEqual(image.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.run_tool(apply=True, backup=False)["status"], "unchanged")

    def test_no_backup_failure_restores_original_files_and_metadata(self):
        images = [self.paper / "figures/fig1.png", self.paper / "figures/fig6.webp"]
        for path in images:
            path.chmod(0o640)
            os.utime(path, (12345, 12345))
        payload = self.paper / tool.PAYLOAD
        payload.unlink()  # a newly published payload must disappear on rollback
        def snapshot():
            return [(p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns) for p in images]
        before = snapshot()
        original = tool._atomic

        def fail_after_write(root, path, *args, **kwargs):
            original(root, path, *args, **kwargs)
            if path == payload:
                raise OSError("failed publishing")

        with patch.object(tool, "_atomic", side_effect=fail_after_write):
            with self.assertRaisesRegex(OSError, "failed publishing"):
                self.run_tool(apply=True, backup=False)
        self.assertEqual(snapshot(), before)
        self.assertFalse(payload.exists())
        self.assertFalse((self.root / ".cache").exists())

    def test_permanent_failure_for_one_target_still_rolls_back_prior_writes(self):
        before = (self.paper / "figures/fig1.png").read_bytes()
        original = tool._atomic

        def fail_one_path(root, path, *args, **kwargs):
            if path.name == "fig6.webp":
                raise OSError("target unavailable")
            original(root, path, *args, **kwargs)

        with patch.object(tool, "_atomic", side_effect=fail_one_path):
            with self.assertRaisesRegex(OSError, "target unavailable"):
                self.run_tool(apply=True, backup=False)
        self.assertEqual((self.paper / "figures/fig1.png").read_bytes(), before)
        self.assertFalse((self.root / ".cache").exists())

    def test_new_figure_number_cannot_be_added(self):
        with self.assertRaisesRegex(ValueError, "기존 리뷰"):
            self.run_tool(figures=[19], apply=True)

    def test_missing_extraction_never_deletes_old_figure(self):
        before = self.snapshot()
        def missing(pdf, directory):
            self.extract(pdf, directory)
            (directory / "figures" / "fig6.png").unlink()
        self.extract_call.side_effect = missing
        with self.assertRaises(ValueError):
            self.run_tool(apply=True)
        self.assertEqual(self.snapshot(), before)

    def test_partial_retains_missing_originals_in_export_only(self):
        import review_to_html
        six = self.paper / "figures/fig6.webp"
        alternate = six.with_suffix(".png")
        Image.new("RGB", (90, 45), "orange").save(alternate)
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in (six, alternate)]

        def missing(pdf, directory):
            self.extract(pdf, directory)
            (directory / "figures/fig6.png").unlink()

        self.extract_call.side_effect = missing
        preview = self.base / "partial"
        result = self.run_tool(apply=True, backup=False, partial=True, preview_dir=preview)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["missing"], ["fig6.png", "fig6.webp"])
        self.assertEqual(set(result["figures"]), {"fig1.png"})
        self.assertEqual(set(result["changed"]), {"figures/fig1.png", tool.PAYLOAD})
        self.assertEqual({path.name for path in preview.iterdir()}, {"fig1.png"})
        self.assertEqual(before, [(path.read_bytes(), path.stat().st_mtime_ns) for path in (six, alternate)])
        payload = (self.paper / tool.PAYLOAD).read_bytes()
        review_to_html.write_figure_payload(self.paper, (self.paper / "index.html").read_text())
        self.assertEqual((self.paper / tool.PAYLOAD).read_bytes(), payload)
        self.assertFalse((self.root / ".cache").exists())

    def test_partial_no_output_does_not_touch_stale_payload(self):
        self.extract_call.side_effect = lambda *_: None
        before = self.snapshot()
        result = self.run_tool(apply=True, partial=True)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(result["missing"], ["fig1.png", "fig6.webp"])
        self.assertEqual(result["changed"], [])
        self.assertEqual(self.snapshot(), before)

    def test_partial_never_silences_invalid_extracted_paths(self):
        def unsafe(pdf, directory):
            self.extract(pdf, directory)
            path = directory / "figures/fig6.png"
            path.unlink()
            path.symlink_to(self.base / "missing")

        self.extract_call.side_effect = unsafe
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "심볼릭"):
            self.run_tool(apply=True, backup=False, partial=True)
        self.assertEqual(self.snapshot(), before)

    def test_cli_defaults_and_explicit_flags(self):
        argv = ["recrop_review.py", "--slug", self.slug, "--pdf", str(self.pdf), "--apply"]
        for flags in ([], ["--no-backup", "--partial"]):
            with patch.object(sys, "argv", argv + flags), patch.object(tool, "recrop", return_value={}) as run, \
                    patch("builtins.print"):
                tool.main()
            self.assertEqual(run.call_args.kwargs["backup"], not flags)
            self.assertEqual(run.call_args.kwargs["partial"], bool(flags))
            self.assertTrue(run.call_args.kwargs["apply"])

    def test_non_pdf_with_matching_text_is_rejected_before_extract(self):
        before = self.snapshot()
        for source in (f"<!DOCTYPE html><html><body><p>{TEXT}</p></body></html>",
                       "invalid document", ""):
            self.pdf.write_text(source, encoding="utf-8")
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "PDF 형식"):
                self.run_tool(apply=True, backup=False, partial=True)
            self.extract_call.assert_not_called()
            self.assertEqual(before, self.snapshot())

    def test_wrong_source_or_review_title_is_rejected_before_extract(self):
        for filename, replacement in (("text.md", "unrelated text"), ("review.md", "# Completely unrelated title")):
            path = self.paper / filename
            original = path.read_bytes()
            path.write_text(replacement, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "일치하지"):
                self.run_tool(apply=True)
            path.write_bytes(original)
        self.extract_call.assert_not_called()

    def test_unsafe_slugs_and_html_refs_are_rejected(self):
        for slug in ("../001_test", "001_a/../b", "/001_test", "001_a\\b"):
            with self.assertRaises(ValueError):
                tool.recrop(slug, self.pdf, root=self.root, apply=True)
        (self.paper / "index.html").write_text('<img src="figures/%2e%2e/text.md">')
        with self.assertRaisesRegex(ValueError, "안전하지"):
            self.run_tool(apply=True)

    def test_symlink_image_payload_and_cache_are_rejected(self):
        external = self.base / "external"
        external.write_bytes(b"do not overwrite")
        for relative in ("figures/fig1.png", tool.PAYLOAD):
            path = self.paper / relative
            original = path.read_bytes()
            path.unlink()
            path.symlink_to(external)
            with self.assertRaisesRegex(ValueError, "심볼릭"):
                self.run_tool(apply=True)
            self.assertEqual(external.read_bytes(), b"do not overwrite")
            path.unlink()
            path.write_bytes(original)
        (self.root / ".cache").symlink_to(self.base, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "심볼릭"):
            self.run_tool(apply=True)
        self.assertFalse((self.base / "review-recrop").exists())

    def test_symlink_figure_directory_is_rejected(self):
        figures = self.paper / "figures"
        renamed = self.paper / "original-figures"
        figures.rename(renamed)
        figures.symlink_to(renamed, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "심볼릭"):
            self.run_tool(apply=True)

    def test_symlink_lock_and_pdf_are_rejected(self):
        external = self.base / "external-lock"
        external.write_text("keep")
        lock = self.paper.parent / f".{self.slug}.local-review.lock"
        lock.symlink_to(external)
        with self.assertRaisesRegex(ValueError, "심볼릭"):
            self.run_tool(apply=True)
        self.assertEqual(external.read_text(), "keep")
        linked = self.base / "linked.pdf"
        linked.symlink_to(self.pdf)
        with self.assertRaisesRegex(ValueError, "절대 경로"):
            tool.recrop(self.slug, linked, root=self.root, apply=True)

    def test_payload_generation_failure_changes_nothing(self):
        before = self.snapshot()
        with patch.object(tool, "_payload", side_effect=OSError("synthetic payload error")):
            with self.assertRaisesRegex(OSError, "synthetic"):
                self.run_tool(apply=True)
        self.assertEqual(before, self.snapshot())

    def test_changed_review_during_extraction_prevents_apply(self):
        before = (self.paper / "figures" / "fig1.png").read_bytes()
        def changed(pdf, directory):
            self.extract(pdf, directory)
            (self.paper / "review.md").write_text("new concurrent review")
        self.extract_call.side_effect = changed
        with self.assertRaisesRegex(ValueError, "원본이 바뀌"):
            self.run_tool(apply=True)
        self.assertEqual((self.paper / "figures" / "fig1.png").read_bytes(), before)
        self.assertEqual((self.paper / "review.md").read_text(), "new concurrent review")

    def test_busy_local_review_lock_refuses_apply(self):
        path = self.paper.parent / f".{self.slug}.local-review.lock"
        with path.open("wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, "진행 중"):
                self.run_tool(apply=True)
        self.assertFalse((self.root / ".cache").exists())

    def test_write_error_restores_images_and_payload_and_keeps_backup(self):
        before = {str(p.relative_to(self.paper)): p.read_bytes()
                  for p in self.paper.rglob("*") if p.is_file()}
        original = tool._atomic
        calls = 0
        def failing(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("synthetic write error")
            return original(*args, **kwargs)
        with patch.object(tool, "_atomic", side_effect=failing):
            with self.assertRaisesRegex(OSError, "synthetic"):
                self.run_tool(apply=True)
        after = {str(p.relative_to(self.paper)): p.read_bytes()
                 for p in self.paper.rglob("*") if p.is_file()}
        self.assertEqual(after, before)
        self.assertEqual(len(list((self.root / ".cache" / "review-recrop" / self.slug).iterdir())), 1)

    def test_second_apply_is_unchanged(self):
        self.run_tool(apply=True)
        self.assertEqual(self.run_tool(apply=True)["status"], "unchanged")

    def test_download_signature_matches_published_and_unselected_files(self):
        import review_to_html
        for image in (self.paper / "figures").iterdir():
            os.utime(image, (12345, 12345))
        original = tool._payload

        def different_second(stage, html):
            os.utime(stage / "figures/fig6.webp", (23456, 23456))
            original(stage, html)

        # Simulate rendering and publishing in different seconds.
        with patch.object(tool, "_payload", side_effect=different_second):
            self.run_tool(figures=[6], apply=True)
        before = (self.paper / tool.PAYLOAD).read_bytes()
        review_to_html.write_figure_payload(self.paper, (self.paper / "index.html").read_text())
        self.assertEqual((self.paper / tool.PAYLOAD).read_bytes(), before)
        self.assertEqual(self.run_tool(figures=[6])["changed"], [])

    def test_stale_download_payload_can_be_repaired_without_changing_images(self):
        self.run_tool(apply=True)
        stale = self.paper / tool.PAYLOAD
        old = stale.read_bytes()
        stale.write_text("obsolete")
        self.assertEqual(self.run_tool(apply=True)["changed"], [tool.PAYLOAD])
        self.assertEqual(stale.read_bytes(), old)

    def test_real_extractor_is_keyless_and_does_not_write_corpus(self):
        import config_loader
        import run_update_force as engine
        self.fake.stop()
        before = self.snapshot()
        with patch.object(engine, "get_google_key", side_effect=AssertionError("credential lookup")), \
             patch.object(engine, "write_review", side_effect=AssertionError("review generation")), \
             patch.object(config_loader, "load_config", side_effect=AssertionError("config lookup")):
            result = self.run_tool(figures=[1])
        self.assertIn("fig1.png", result["figures"])
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
