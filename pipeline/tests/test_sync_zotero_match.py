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


if __name__ == "__main__":
    unittest.main()
