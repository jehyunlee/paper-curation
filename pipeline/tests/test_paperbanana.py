import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.lib import paperbanana
from pipeline.lib.paperbanana import (_extract_final_image_b64, _failed_text_stage,
                                      _resolve_output_path)


class PaperBananaOutputPathTests(unittest.TestCase):
    def test_relative_output_is_resolved_before_workdir_change(self):
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                resolved = _resolve_output_path("artifacts/timeline.png")
            finally:
                os.chdir(original)

        self.assertEqual(
            resolved,
            Path(tmp).resolve() / "artifacts" / "timeline.png",
        )

    def test_none_output_stays_none(self):
        self.assertIsNone(_resolve_output_path(None))


class PaperBananaFinalImageTests(unittest.TestCase):
    def test_highest_critic_round_wins_past_round_three(self):
        result = {
            "target_diagram_stylist_desc0_base64_jpg": "stylist",
            "target_diagram_critic_desc0_base64_jpg": "r0",
            "target_diagram_critic_desc4_base64_jpg": "r4",
            "max_critic_rounds": 5,
        }
        self.assertEqual(_extract_final_image_b64(result, "demo_full"), "r4")

    def test_failed_later_round_falls_back_to_last_image(self):
        result = {
            "target_diagram_critic_desc0_base64_jpg": "r0",
            "target_diagram_critic_desc1_base64_jpg": "",
            "max_critic_rounds": 3,
        }
        self.assertEqual(_extract_final_image_b64(result, "demo_full"), "r0")

    def test_no_critic_image_uses_mode_specific_first_image(self):
        result = {
            "target_diagram_stylist_desc0_base64_jpg": "stylist",
            "target_diagram_desc0_base64_jpg": "planner",
        }
        self.assertEqual(_extract_final_image_b64(result, "demo_full"), "stylist")
        self.assertEqual(_extract_final_image_b64(result, "demo_planner_critic"), "planner")


class PaperBananaFailedStageTests(unittest.TestCase):
    def test_planner_error_placeholder_is_a_failure(self):
        result = {"target_diagram_desc0": "Error",
                  "target_diagram_critic_desc0_base64_jpg": "img"}
        self.assertEqual(_failed_text_stage(result, "demo_planner_critic"), "Planner")

    def test_stylist_is_checked_only_in_full_mode(self):
        result = {"target_diagram_desc0": "Boxes and arrows.",
                  "target_diagram_stylist_desc0": "Error"}
        self.assertEqual(_failed_text_stage(result, "demo_full"), "Stylist")
        self.assertIsNone(_failed_text_stage(result, "demo_planner_critic"))

    def test_real_descriptions_pass(self):
        result = {"target_diagram_desc0": "Boxes and arrows.",
                  "target_diagram_stylist_desc0": "Styled boxes."}
        self.assertIsNone(_failed_text_stage(result, "demo_full"))


class PaperBananaDatasetTests(unittest.TestCase):
    def _run(self, tmp, prepare):
        with patch.object(paperbanana, "PAPERBANANA_DIR", Path(tmp)), \
             patch.object(paperbanana, "_load_prepare_bench", return_value=prepare):
            paperbanana._ensure_dataset("diagram")

    def test_missing_dataset_is_prepared_from_hub(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            self._run(tmp, lambda tasks, data_dir: calls.append((tasks, data_dir)))
        self.assertEqual(calls, [(["diagram"], Path(tmp) / "data")])

    def test_existing_dataset_is_not_downloaded_again(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            task_dir = Path(tmp) / "data" / "PaperBananaBench" / "diagram"
            (task_dir / "images").mkdir(parents=True)
            (task_dir / "ref.json").write_text("[]", encoding="utf-8")
            self._run(tmp, lambda tasks, data_dir: calls.append(tasks))
        self.assertEqual(calls, [])

    def test_download_failure_does_not_raise(self):
        def fail(tasks, data_dir):
            raise OSError("offline")

        with tempfile.TemporaryDirectory() as tmp:
            self._run(tmp, fail)
            self.assertFalse(
                (Path(tmp) / "data" / "PaperBananaBench" / "diagram" / "ref.json").exists())


if __name__ == "__main__":
    unittest.main()
