"""Per-topic related papers and back link on a paper page.

A paper in several topics carries one related-papers list per topic. The page
shows the list of the topic the reader came from (?topic=), keeps every link
inside that topic, and goes back to that topic's list. A public build offers
deployable topics only.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_to_html as R  # noqa: E402

PAPERS = [
    {"slug": "1_Shared", "title": "Shared Paper", "topics": ["t1", "ai4s+x"],
     "primary_topic": "ai4s+x"},
    {"slug": "2_OnlyT1", "title": "Only In T1", "topics": ["t1"], "primary_topic": "t1"},
    {"slug": "3_OnlyPlus", "title": "Only In Plus", "topics": ["ai4s+x"],
     "primary_topic": "ai4s+x"},
    {"slug": "4_Elsewhere", "title": "Elsewhere Paper", "topics": ["t3"],
     "primary_topic": "t3"},
]
CONNECTIONS = {
    # The t1 view also carries a reverse edge to a paper outside t1.
    "t1": {"1_Shared": [{"slug": "2_OnlyT1", "relation": "alternative",
                         "reason": "t1 reason, see [3]"},
                        {"slug": "4_Elsewhere", "relation": "foundation",
                         "reason": "leaks out of t1"}]},
    "ai4s+x": {"1_Shared": [{"slug": "3_OnlyPlus", "relation": "extension",
                             "reason": "plus reason"}]},
    "_cross": {"1_Shared": [{"slug": "2_OnlyT1", "relation": "alternative",
                             "reason": "cross reason"},
                            {"slug": "4_Elsewhere", "relation": "foundation",
                             "reason": "cross foundation"}]},
}


class PaperTopicViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        docs = Path(self.tmp.name) / "docs"
        papers = docs / "papers"
        papers.mkdir(parents=True)
        (papers / "_papers_index.json").write_text(json.dumps(PAPERS), encoding="utf-8")
        for topic, conns in CONNECTIONS.items():
            (docs / topic).mkdir()
            (docs / topic / "index.html").write_text("list", encoding="utf-8")
            (docs / topic / "_paper_connections.json").write_text(
                json.dumps(conns), encoding="utf-8")
        (docs / "t3").mkdir()  # a topic without a list page
        (docs / ".assetsignore").write_text("ai4s+x/\n_cross/\n", encoding="utf-8")
        for p in PAPERS:
            d = papers / p["slug"]
            d.mkdir()
            (d / "review.md").write_text(f"# {p['title']}\n\n## Essence\n\nBody.\n",
                                         encoding="utf-8")
        self.papers = papers
        self.state = patch.multiple(R, PAPERS=str(papers), _connections_cache={},
                                    _PIDX=None, _MEMBERS=None, _DEPLOY_TOPICS=None,
                                    _ZOTERO_KEYS={})
        self.state.start()
        self.addCleanup(self.state.stop)
        self.addCleanup(self.tmp.cleanup)

    def render(self, slug, *, public=False):
        env = {"PC_PUBLIC_BUILD": "1" if public else "0"}
        with patch.dict(os.environ, env):
            return R.convert_review(str(self.papers / slug / "review.md"), "ai4s",
                                    str(self.papers / slug))

    def test_local_views_put_primary_first_and_keep_edges_in_topic(self):
        views, back = R._paper_topic_views("1_Shared", public=False)
        self.assertEqual([t for t, _ in views], ["ai4s+x", "t1", "_cross"])
        edges = dict(views)
        self.assertEqual([e["slug"] for e in edges["t1"]], ["2_OnlyT1"])
        self.assertEqual([e["slug"] for e in edges["_cross"]], ["2_OnlyT1", "4_Elsewhere"])
        self.assertEqual(back["ai4s+x"], "../../ai4s+x/index.html")

    def test_public_views_offer_deployable_topics_only(self):
        views, back = R._paper_topic_views("1_Shared", public=True)
        self.assertEqual([t for t, _ in views], ["t1"])
        self.assertEqual(back, {"t1": "../../t1/index.html"})

    def test_page_renders_one_box_per_topic_with_default_visible(self):
        html = self.render("1_Shared")
        self.assertIn('<div class="connections-box" data-topic="ai4s+x">', html)
        self.assertIn('<div class="connections-box" data-topic="t1" hidden>', html)
        self.assertIn('href="../3_OnlyPlus/index.html?topic=ai4s%2Bx"', html)
        self.assertIn('href="../2_OnlyT1/index.html?topic=t1"', html)
        self.assertNotIn("leaks out of t1", html)
        self.assertIn('<a href="../../ai4s+x/index.html" data-topic-hrefs=', html)
        self.assertIn("URLSearchParams(location.search).get('topic')", html)

    def test_reason_references_outside_the_topic_stay_plain(self):
        html = self.render("1_Shared")
        t1_box = html[html.index('data-topic="t1"'):]
        t1_box = t1_box[:t1_box.index("</div></div></div>")]
        self.assertIn("t1 reason, see [3]", t1_box)
        self.assertNotIn("../3_OnlyPlus/", t1_box)

    def test_public_page_never_embeds_a_non_public_topic(self):
        html = self.render("1_Shared", public=True)
        self.assertNotIn("Only In Plus", html)
        self.assertNotIn("cross reason", html)
        self.assertIn('<div class="connections-box" data-topic="t1">', html)
        self.assertIn('<a href="../../t1/index.html" data-topic-hrefs=', html)

    def test_paper_without_a_list_page_falls_back_without_a_box(self):
        html = self.render("4_Elsewhere")
        self.assertNotIn('class="connections-box"', html.split("<body>", 1)[1])
        self.assertIn('class="back"><a href="../../_cross/index.html"', html)


if __name__ == "__main__":
    unittest.main()
