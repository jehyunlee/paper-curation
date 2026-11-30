"""add_topic_members: a collection's reviewed papers join a topic in place.

Papers are matched by Zotero item key (index field, else the review sidecar),
gain the topic at the end of ``topics`` and keep their primary topic and
classifications. Unreviewed collection items are reported, never created.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import add_topic_members as A  # noqa: E402

INDEX = [
    {"slug": "1_Indexed", "topics": ["ai4s+scisci"], "primary_topic": "ai4s+scisci",
     "classifications": {"ai4s+scisci": {"primary_category": "C"}},
     "zotero_item_key": "KEYAAAAA"},
    {"slug": "2_Sidecar", "topics": ["ai4s", "ai4s+scisci"], "primary_topic": "ai4s",
     "zotero_item_key": ""},
    {"slug": "3_Member", "topics": ["ai4s+scisci", "nips"], "primary_topic": "ai4s+scisci",
     "zotero_item_key": "KEYCCCCC"},
    {"slug": "4_Outside", "topics": ["scisci"], "primary_topic": "scisci",
     "zotero_item_key": "KEYDDDDD"},
]
SIDECARS = {"2_Sidecar": {"zotero": {"key": "KEYBBBBB"}},
            "4_Outside": {"zotero": {"key": "KEYZZZZZ"}}}
COLLECTION = ["KEYAAAAA", "KEYBBBBB", "KEYCCCCC", "KEYNOREV"]


class AddTopicMembersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.papers = os.path.join(self.tmp.name, "papers")
        os.makedirs(self.papers)
        for entry in INDEX:
            os.makedirs(os.path.join(self.papers, entry["slug"]))
        for slug, payload in SIDECARS.items():
            with open(os.path.join(self.papers, slug, "bibliography.json"), "w") as f:
                json.dump(payload, f)
        with open(os.path.join(self.papers, "_papers_index.json"), "w") as f:
            json.dump(INDEX, f)

    def tearDown(self):
        self.tmp.cleanup()

    def _index(self):
        with open(os.path.join(self.papers, "_papers_index.json")) as f:
            return {e["slug"]: e for e in json.load(f)}

    def _run(self, *extra):
        with patch.object(A, "PAPERS_DIR", self.papers), \
             patch.object(A, "_resolve_collection_value", side_effect=lambda v: v), \
             patch.object(A, "fetch_item_keys", return_value=COLLECTION):
            return A.main(["--topic", "nips", "--collection", "COLLKEY1", *extra])

    def test_index_key_wins_over_sidecar(self):
        keys = A.paper_keys(INDEX, self.papers)
        self.assertEqual(keys["1_Indexed"], "KEYAAAAA")
        self.assertEqual(keys["2_Sidecar"], "KEYBBBBB")
        self.assertEqual(keys["4_Outside"], "KEYDDDDD")

    def test_plan_splits_new_existing_and_unreviewed(self):
        plan = A.plan_membership(INDEX, A.paper_keys(INDEX, self.papers), COLLECTION, "nips")
        self.assertEqual(plan, {"add": ["1_Indexed", "2_Sidecar"],
                                "already": ["3_Member"],
                                "unreviewed": ["KEYNOREV"]})

    def test_apply_appends_topic_and_keeps_primary_and_classifications(self):
        self.assertEqual(self._run(), 0)
        index = self._index()
        self.assertEqual(index["1_Indexed"]["topics"], ["ai4s+scisci", "nips"])
        self.assertEqual(index["1_Indexed"]["primary_topic"], "ai4s+scisci")
        self.assertEqual(index["1_Indexed"]["classifications"],
                         {"ai4s+scisci": {"primary_category": "C"}})
        self.assertEqual(index["2_Sidecar"]["topics"], ["ai4s", "ai4s+scisci", "nips"])
        self.assertEqual(index["3_Member"]["topics"], ["ai4s+scisci", "nips"])
        self.assertEqual(index["4_Outside"]["topics"], ["scisci"])
        self.assertEqual(len(index), len(INDEX))

    def test_rerun_changes_nothing(self):
        self._run()
        first = self._index()
        self._run()
        self.assertEqual(self._index(), first)

    def test_dry_run_leaves_index_untouched(self):
        self._run("--dry-run")
        self.assertEqual(self._index()["1_Indexed"]["topics"], ["ai4s+scisci"])

    def test_empty_collection_refuses(self):
        with patch.object(A, "PAPERS_DIR", self.papers), \
             patch.object(A, "_resolve_collection_value", side_effect=lambda v: v), \
             patch.object(A, "fetch_item_keys", return_value=[]):
            with self.assertRaises(SystemExit):
                A.main(["--topic", "nips", "--collection", "COLLKEY1"])
        self.assertEqual(self._index()["1_Indexed"]["topics"], ["ai4s+scisci"])

    def test_empty_topics_keep_primary_first(self):
        index = [{"slug": "9_Bare", "topics": [], "primary_topic": "ai4s"}]
        A.apply_membership(index, ["9_Bare"], "nips")
        self.assertEqual(index[0]["topics"], ["ai4s", "nips"])


if __name__ == "__main__":
    unittest.main()
