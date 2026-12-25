import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.lib import paperbanana
from pipeline.lib.paperbanana import (_extract_final_image_b64, _failed_text_stage,
                                      _local_retriever, _resolve_output_path,
                                      rank_references)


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


_REFERENCE_POOL = [
    {"id": "ref_1", "visual_intent": "Figure 1: Timeline of humanoid locomotion milestones",
     "content": "Legged robot reinforcement learning policies walk over terrain year by year."},
    {"id": "ref_2", "visual_intent": "Figure 2: Protein folding diffusion overview",
     "content": "Equivariant diffusion generates backbone coordinates for protein design."},
    {"id": "ref_3", "visual_intent": "Figure 3: Quadruped controller architecture",
     "content": "A reinforcement learning controller for legged robots over rough terrain."},
]


class RankReferencesTests(unittest.TestCase):
    def test_lexically_closest_references_come_first(self):
        ids = rank_references(_REFERENCE_POOL, "Research timeline of legged robots",
                              "Reinforcement learning locomotion over terrain, by year.")
        self.assertEqual(ids[:2], ["ref_1", "ref_3"])
        self.assertNotIn("ref_2", ids[:1])

    def test_limit_and_zero_score_references_are_left_out(self):
        ids = rank_references(_REFERENCE_POOL, "protein", "diffusion backbone", k=1)
        self.assertEqual(ids, ["ref_2"])
        self.assertEqual(rank_references(_REFERENCE_POOL, "", ""), [])


class LocalRetrieverTests(unittest.TestCase):
    """``auto`` must never reach PaperBanana's model-backed retriever."""

    class _ModelRetriever:
        def __init__(self, exp_config=None):
            self.calls = []

        async def process(self, data, retrieval_setting="auto"):
            self.calls.append(retrieval_setting)
            data["top10_references"] = ["model-picked"]
            return data

    def _pool_path(self, tmp):
        path = Path(tmp) / "ref.json"
        path.write_text(json.dumps(_REFERENCE_POOL), encoding="utf-8")
        return path

    def test_auto_ranks_the_pool_locally(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = _local_retriever(self._ModelRetriever, self._pool_path(tmp))()
            data = asyncio.run(agent.process(
                {"visual_intent": "legged robot timeline", "content": "terrain locomotion"}))
        self.assertEqual(agent.calls, [])
        self.assertEqual(data["top10_references"][0], "ref_1")
        self.assertEqual(data["retrieved_examples"], [])

    def test_other_settings_still_use_paperbanana(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = _local_retriever(self._ModelRetriever, self._pool_path(tmp))()
            data = asyncio.run(agent.process({"visual_intent": "x", "content": "y"},
                                             retrieval_setting="random"))
        self.assertEqual(agent.calls, ["random"])
        self.assertEqual(data["top10_references"], ["model-picked"])


if __name__ == "__main__":
    unittest.main()
