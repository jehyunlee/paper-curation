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
        nav = html.split('<nav class="back"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('<a href="../../ai4s+x/index.html">', nav)
        self.assertIn('<a href="../../t1/index.html">', nav)
        self.assertNotIn('href="../../_cross/', nav)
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
        nav = html.split('<nav class="back"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('<a href="../../t1/index.html">', nav)
        self.assertNotIn("ai4s+x", nav)
        self.assertEqual(nav.count('<a href='), 1)

    def test_paper_without_a_list_page_falls_back_without_a_box(self):
        html = self.render("4_Elsewhere")
        self.assertNotIn('class="connections-box"', html.split("<body>", 1)[1])
        self.assertIn('<a href="../../index.html">&larr; 홈으로 돌아가기</a>', html)

    def test_restricted_public_review_keeps_only_public_navigation(self):
        md = self.papers / "1_Shared" / "review.md"
        md.write_text("---\nlicense: CC BY-ND 4.0\n---\n" + md.read_text(encoding="utf-8")
                      + "\n## Essence\n\n비공개 리뷰 본문\n",
                      encoding="utf-8")
        with patch.dict(os.environ, {"PC_ND_POLICY": "suppress"}):
            html = self.render("1_Shared", public=True)
        self.assertIn("원문 보기", html)
        self.assertNotIn("비공개 리뷰 본문", html)
        self.assertNotIn('property="og:description"', html)
        nav = html.split('<nav class="back"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('href="../../t1/index.html"', nav)
        self.assertNotIn("ai4s+x", nav)

    def test_multiple_deployable_memberships_keep_independent_links(self):
        members = ["ai4s+scisci", "ai4s", "ai4s-neurips2026", "ai4s-icml2026"]
        for topic in members:
            d = self.papers.parent / topic
            d.mkdir()
            (d / "index.html").touch()
        with patch.object(R, "_PIDX", {"1_Shared": {"topics": members}}), \
             patch.object(R, "_DEPLOY_TOPICS", set(members[2:])):
            local = self.render("1_Shared").split('<nav class="back"', 1)[1].split('</nav>', 1)[0]
            public = self.render("1_Shared", public=True).split('<nav class="back"', 1)[1].split('</nav>', 1)[0]
        for topic, label in zip(members, ("AI4S+SciSci로", "AI4S로", "AI4S-NeurIPS2026으로", "AI4S-ICML2026으로")):
            link = f'<a href="../../{topic}/index.html">&larr; {label} 돌아가기</a>'
            self.assertIn(link, local)
            self.assertEqual(link in public, topic in members[2:])
        self.assertEqual(public.count("<a "), 2)

    def test_nd_endpoint_keeps_link_but_no_public_reason_or_audio_context(self):
        records = [dict(p, license="cc-by-nd") if p["slug"] == "2_OnlyT1" else p for p in PAPERS]
        (self.papers / "_papers_index.json").write_text(json.dumps(records))
        connections = {
            "1_Shared": [{"slug": "2_OnlyT1", "relation": "alternative",
                          "reason": "private edge", "reasons": [{"reason": "private detail"}]}],
            "2_OnlyT1": [{"slug": "1_Shared", "relation": "alternative", "reason": "private reverse"}],
        }
        (self.papers.parent / "t1/_paper_connections.json").write_text(json.dumps(connections))
        with patch.dict(os.environ, PC_ND_POLICY="suppress"), \
             patch.object(R, "_portable_url", return_value="https://example.org"), \
             patch.object(R, "audio_script_block", wraps=R.audio_script_block) as audio:
            html = self.render("1_Shared", public=True)
            self.assertIn("../2_OnlyT1/index.html?topic=t1", html)
            self.assertNotIn("private ", html)
            self.assertEqual(audio.call_args.args[0]["connections"], [])
            reverse = dict(R._paper_topic_views("2_OnlyT1", public=True)[0])["t1"]
            self.assertEqual(reverse, [{"slug": "1_Shared", "relation": "alternative"}])
            self.assertIn("private detail", self.render("1_Shared"))
            with patch.dict(os.environ, PC_ND_POLICY="show"):
                self.assertIn("private detail", self.render("1_Shared", public=True))
                self.assertEqual(audio.call_args.args[0]["connections"][0]["reason"], "private detail")


if __name__ == "__main__":
    unittest.main()
