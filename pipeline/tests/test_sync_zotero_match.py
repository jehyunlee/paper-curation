"""sync_zotero must not rename a paper after another item carrying its DOI."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sync_zotero import match_paper, normalize_title  # noqa: E402


def item(key, title, doi=""):
    return {"key": key, "title": title, "title_norm": normalize_title(title),
            "doi": doi, "arxiv_id": ""}


def maps(items):
    by_doi, by_title = {}, {}
    for zi in items:
        if zi["doi"]:
            by_doi.setdefault(zi["doi"], []).append(zi)
        by_title[zi["title_norm"]] = zi
    return by_doi, by_title


DOI = "10.1038/s41586-018-0315-8"
PAPER = {"title": "Hot streaks in artistic, cultural, and scientific careers", "doi": DOI}


class MatchPaperTest(unittest.TestCase):
    def test_shared_doi_picks_the_item_with_the_same_title(self):
        right = item("VCGGXWH9", PAPER["title"], DOI)
        wrong = item("J8H7J5J4", "Scientific elite revisited: patterns of productivity", DOI)
        for order in ([right, wrong], [wrong, right]):
            self.assertIs(match_paper(PAPER, order, *maps(order)), right)

    def test_shared_doi_without_a_title_match_is_not_a_match(self):
        items = [item("A", "Scientific elite revisited", DOI), item("B", "LLM-Metrics", DOI)]
        self.assertIsNone(match_paper(PAPER, items, *maps(items)))

    def test_lone_doi_holder_loses_to_an_exact_title_match(self):
        wrong = item("X6QH8VM4", "AI-Augmented Peer Review and Scientific Productivity", DOI)
        right = item("94BMIXMT", PAPER["title"], "10.1038/s41562-025-02273-8")
        items = [wrong, right]
        self.assertIs(match_paper(PAPER, items, *maps(items)), right)

    def test_unique_doi_matches_a_retitled_item(self):
        items = [item("A", "Hot streaks in careers (revised title)", DOI)]
        self.assertIs(match_paper(PAPER, items, *maps(items)), items[0])


class RunSyncPrunesAssignmentsTest(unittest.TestCase):
    def test_a_paper_leaving_the_topic_leaves_its_classifier_output(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock

        import sync_zotero

        with tempfile.TemporaryDirectory() as tmp:
            papers, topic_dir = Path(tmp, "papers"), Path(tmp, "scisci")
            papers.mkdir(), topic_dir.mkdir()
            index = [
                {"slug": "1_kept", "title": "Kept paper about science", "doi": "10.1/kept",
                 "topics": ["scisci"], "primary_topic": "scisci"},
                {"slug": "2_left", "title": "Left paper about agents", "doi": "10.1/left",
                 "topics": ["scisci", "ai4s"], "primary_topic": "scisci",
                 "classifications": {"scisci": {}, "ai4s": {}}},
            ]
            (papers / "_papers_index.json").write_text(json.dumps(index))
            cls = {"categories": [], "assignments": [{"slug": "1_kept"}, {"slug": "2_left"}]}
            (topic_dir / "_new_classification.json").write_text(json.dumps(cls))
            zotero = [item("K", "Kept paper about science", "10.1/kept")]
            with mock.patch.object(sync_zotero, "PAPERS_DIR", str(papers)), \
                    mock.patch.object(sync_zotero, "COLLECTIONS", {"scisci": "C"}), \
                    mock.patch.object(sync_zotero, "get_topic_dir", lambda t: topic_dir), \
                    mock.patch.object(sync_zotero, "fetch_zotero_items", lambda key: zotero):
                sync_zotero._run_sync("scisci")
            left = [a["slug"] for a in json.loads(
                (topic_dir / "_new_classification.json").read_text())["assignments"]]
            self.assertEqual(left, ["1_kept"])
            moved = json.loads((papers / "_papers_index.json").read_text())[1]
            self.assertEqual((moved["topics"], moved["primary_topic"]), (["ai4s"], "ai4s"))


if __name__ == "__main__":
    unittest.main()
