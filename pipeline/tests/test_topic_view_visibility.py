"""Topic cards include reviewed members without classification or taxonomy updates."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from html import unescape
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import build_topic_index as builder  # noqa: E402


class TopicViewVisibilityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.docs = Path(temporary.name) / "docs"
        self.papers = self.docs / "papers"
        self.topic = self.docs / "demo"
        self.papers.mkdir(parents=True)
        self.topic.mkdir()
        self.records = []
        self.assignments = []

    def _add_paper(self, slug, classification=None, *, topics=None, license=""):
        directory = self.papers / slug
        directory.mkdir()
        (directory / "review.md").write_text(
            f"# Review {slug}\n\n"
            "> **저자**: Ada Example | **날짜**: 2026-10-25\n\n"
            f"## Essence\nESSENCE-{slug}\n\n"
            "## Evaluation\n- Novelty: 4/5\n- Overall: 4/5\n\n"
            f"**총평**: VERDICT-{slug}\n",
            encoding="utf-8",
        )
        self.records.append({
            "slug": slug,
            "title": f"Review {slug}",
            "topics": ["demo"] if topics is None else topics,
            "classifications": {} if classification is None else {"demo": classification},
            "license": license,
        })

    def _build(self, *, public=False, cli=False):
        index_path = self.papers / "_papers_index.json"
        classification_path = self.topic / "_new_classification.json"
        index_path.write_text(json.dumps(self.records), encoding="utf-8")
        classification_path.write_text(json.dumps({
            "categories": [{"name": "Established"}],
            "assignments": self.assignments,
        }), encoding="utf-8")
        source_bytes = {
            path: path.read_bytes()
            for path in [index_path, classification_path, *self.papers.glob("*/review.md")]
        }
        with (
            patch.object(builder, "PAPERS_DIR", str(self.papers)),
            patch.object(builder, "DOCS_DIR", self.docs),
            patch.object(builder, "get_topic_dir", return_value=self.topic),
            patch("config_loader.load_config", return_value={"zotero": {"collections": {}}}),
            patch.object(builder, "get_zotero_api_key", return_value="") as api_key,
            patch.object(builder, "get_zotero_user_id", side_effect=AssertionError(
                "keyless topic refresh resolved a Zotero user ID")) as user_id,
            patch("urllib.request.urlopen", side_effect=AssertionError(
                "topic refresh attempted a network request")) as network,
            patch.dict(os.environ, {
                "SKIP_ZOTERO_KEYS": "1",
                "PC_PUBLIC_BUILD": "1" if public else "",
                "PC_ND_POLICY": "suppress",
            }, clear=True),
        ):
            if cli:  # `build_topic_index.py demo`: the topic comes from argv
                with patch.object(sys, "argv", ["build_topic_index.py", "demo"]):
                    builder._run_topic_index()
            else:
                builder._run_topic_index("demo")
        api_key.assert_not_called()
        user_id.assert_not_called()
        network.assert_not_called()
        for path, content in source_bytes.items():
            self.assertEqual(path.read_bytes(), content, str(path))
        self.assertFalse((self.docs / "_zotero_keys.json").exists())
        self.assertFalse((self.docs / "_zotero_meta.json").exists())
        return (self.topic / "index.html").read_text(encoding="utf-8")

    def _groups(self, html):
        parts = re.split(r'<div class="topic-group" data-topic="([^"]*)">', html)
        return {unescape(name): body for name, body in zip(parts[1::2], parts[2::2])}

    def _link(self, slug):
        return f'href="../papers/{slug}/index.html"'

    def test_home_card_updates_only_its_marked_stats(self):
        home = self.docs / "index.html"
        template = '기존 카드 7편 · 한국어 리뷰 <span data-neurips-stats>{}</span>로 정리했습니다.'
        home.write_text(template.format('오래된 수치'), encoding="utf-8")
        builder._update_neurips_home_stats(home, 1234, 3)
        self.assertEqual(home.read_text(encoding="utf-8"), template.format('1,234건을 3개 연구 주제'))
        with patch.object(builder, "atomic_write_text") as write:
            builder._update_neurips_home_stats(home, 1234, 3)
            write.assert_not_called()
        builder._update_neurips_home_stats(home, 1235, 4)
        self.assertEqual(home.read_text(encoding="utf-8"), template.format('1,235건을 4개 연구 주제'))

    def test_home_stats_reject_missing_or_duplicate_markers(self):
        home = self.docs / "index.html"
        for content in ('untouched', '<span data-neurips-stats>old</span>' * 2):
            home.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                builder._update_neurips_home_stats(home, 12, 1)
            self.assertEqual(home.read_text(encoding="utf-8"), content)

    def test_unclassified_and_explicit_other_members_render_with_known_categories(self):
        self._add_paper("001_known", {"primary_category": "Established"})
        unclassified = [
            None,
            {},
            {"primary_category": None, "all_categories": []},
            {"all_categories": [None, "", "   ", 17]},
            {"all_categories": None},
            {"all_categories": "Established"},
            {"primary_category": "Other", "all_categories": ["Other"]},
        ]
        for number, classification in enumerate(unclassified, 2):
            self._add_paper(f"{number:03d}_unclassified", classification)
        self._add_paper("099_nonmember", topics=["another-topic"])

        groups = self._groups(self._build())

        self.assertEqual(set(groups), {"Established", "Other"})
        self.assertIn(self._link("001_known"), groups["Established"])
        for number in range(2, len(unclassified) + 2):
            self.assertIn(self._link(f"{number:03d}_unclassified"), groups["Other"])
        self.assertNotIn(self._link("099_nonmember"), "".join(groups.values()))

    def test_primary_topic_only_members_render_with_empty_missing_or_null_topics(self):
        for slug, fields in (
            ("001_primary_empty", {"primary_topic": "demo", "topics": []}),
            ("002_primary_missing", {"primary_topic": "demo"}),
            ("003_primary_null", {"primary_topic": "demo", "topics": None}),
            ("099_nonmember", {"primary_topic": "another-topic", "topics": None}),
        ):
            self._add_paper(slug)
            self.records[-1].pop("topics")
            self.records[-1].update(fields)

        groups = self._groups(self._build())

        for slug in ("001_primary_empty", "002_primary_missing", "003_primary_null"):
            self.assertIn(self._link(slug), groups["Other"])
        self.assertNotIn(self._link("099_nonmember"), "".join(groups.values()))

    def test_recorded_categories_missing_from_stale_taxonomy_render_exactly(self):
        emerging = "Emerging & Unlisted"
        self._add_paper("001_new_primary", {
            "primary_category": emerging,
            "all_categories": [],
        })
        self._add_paper("002_multiclass", {
            "primary_category": "Established",
            "all_categories": ["Established", emerging, emerging],
        })
        self.assignments = [{
            "slug": "001_new_primary",
            "primary_category": "Established",
            "all_categories": ["Established"],
        }]

        groups = self._groups(self._build())

        self.assertEqual(set(groups), {"Established", emerging})
        self.assertIn(self._link("001_new_primary"), groups[emerging])
        self.assertNotIn(self._link("001_new_primary"), groups["Established"])
        self.assertEqual(groups[emerging].count(self._link("002_multiclass")), 1)
        self.assertEqual(groups["Established"].count(self._link("002_multiclass")), 1)

    def test_keyless_skip_avoids_credentials_user_id_resolution_and_network(self):
        self._add_paper("001_keyless")

        html = self._build()

        self.assertIn(self._link("001_keyless"), self._groups(html)["Other"])

    def test_first_linked_figure_and_shared_caption_stay_out_of_essence(self):
        slug = "003_group"
        self._add_paper(slug, license="cc-by")
        paper = self.papers / slug
        figures = paper / "figures"
        figures.mkdir()
        for name in ("fig1.webp", "fig3.webp", "fig4.webp"):
            (figures / name).touch()
        (paper / "review.md").write_text(
            "# Review\n\n## Essence\n"
            "![Figure 2](figures/fig2.webp)\n*Unavailable*\n\n"
            "![Figure 3](figures/fig3.webp) ![Figure 4](figures/fig4.webp)\n\n"
            "*Shared & verified*\n\nActual summary.\n\n## How\n"
            "![Figure 1](figures/fig1.webp)\n*Legacy figure*\n", encoding="utf-8")
        local = self._groups(self._build())["Other"].split("<script", 1)[0]
        self.assertIn('figures/fig3.webp" alt="Figure 3"', local)
        self.assertEqual(local.count("Shared &amp; verified"), 1)
        self.assertIn("<p>Actual summary.</p>", local)
        for omitted in ("fig1.webp", "fig2.webp", "fig4.webp", "Unavailable", "![", "Legacy figure"):
            self.assertNotIn(omitted, local)
        public = self._groups(self._build(public=True))["Other"].split("<script", 1)[0]
        self.assertIn("figures/fig1.webp", public)
        self.assertIn("Legacy figure", public)
        self.assertNotIn("Shared", public)
        self.assertNotIn("fig3.webp", public)
        self.records[0]["license"] = "publisher"
        restricted = self._groups(self._build(public=True))["Other"].split("<script", 1)[0]
        self.assertIn('class="fig-gated"', restricted)
        self.assertNotIn("figures/", restricted)

    def test_card_uses_custom_assets_and_never_substitutes_unlinked_fig1(self):
        paper = self.papers / "002_example"
        figures = paper / "figures"
        figures.mkdir(parents=True)
        (figures / "fig1.png").touch()
        (figures / "link.webp").symlink_to(figures / "fig1.png")
        with patch.dict(os.environ, PC_PUBLIC_BUILD="0"):
            self.assertEqual(builder._card_figure(paper, "No figure")[0], "figures/fig1.png")
            bad = ("![a](figures/../figures/fig1.png) ![b](figures/link.webp) "
                   "![c](https://example.org/image.png) ![d](figures/missing.png)")
            self.assertIsNone(builder._card_figure(paper, bad)[0])
            for name, label in (("table3.webp", "Table 3"), ("review-chart.webp", "원문 4쪽 도표")):
                (figures / name).touch()
                text = f"{bad}\n*Wrong*\n\n![{label}](figures/{name}) *Right*"
                self.assertEqual(builder._card_figure(paper, text), (f"figures/{name}", label, "Right"))

    def test_other_visibility_preserves_public_nd_suppression_and_local_review(self):
        slug = "001_nd_review"
        self._add_paper(slug, license="cc-by-nd")

        public_html = self._build(public=True)
        local_html = self._build()

        public_other = self._groups(public_html)["Other"]
        self.assertIn(self._link(slug), public_other)
        self.assertIn("변경금지(ND)", public_other)
        self.assertNotIn(f"ESSENCE-{slug}", public_html)
        self.assertNotIn(f"VERDICT-{slug}", public_html)
        self.assertIn(f"ESSENCE-{slug}", local_html)
        self.assertNotIn(f"VERDICT-{slug}", local_html)

    def test_legacy_ratings_and_verdict_never_reappear_in_topic_cards(self):
        self._add_paper("001_legacy")
        self.records[0]["score"] = 5
        for public in (False, True):
            with self.subTest(public=public):
                html = self._build(public=public)
                for marker in ("VERDICT-", "data-score", "paper-score", "score-badge",
                               "dataset.score", ">Evaluation</div>", "평점"):
                    self.assertNotIn(marker, html)
                self.assertIn("ESSENCE-001_legacy", html)
                self.assertIn("data-date=", html)
                self.assertIn("sortCards('asc'", html)
                self.assertIn("sortCards('desc'", html)
                self.assertIn("bm25Score(", html)

    def test_local_model_checkbox_exists_only_in_the_local_render(self):
        self._add_paper("001_local_model")

        public_html = self._build(public=True)
        local_html = self._build()

        self.assertNotIn('id="deep-local"', public_html)
        self.assertNotIn("&#x1F4BB; local model", public_html)
        self.assertIn('<input type="checkbox" id="deep-local"> &#x1F4BB; local model', local_html)
        # Unchecked by default and hidden until serve_local reports oMLX.
        self.assertNotIn('id="deep-local" checked', local_html)
        self.assertIn('id="deep-local-lbl" style="display:none"', local_html)
        self.assertNotIn("_PC_LOCAL_LLM", local_html)

    def test_interaction_map_replaces_the_timeline_and_lists_its_arrows(self):
        from lib import interaction_map
        self._add_paper("001_map", {"primary_category": "Established"})
        (self.topic / "research_timeline.png").write_bytes(b"png")
        (self.topic / "category_timeline_Established.png").write_bytes(b"png")
        site = "https://paper-curation.jehyunlee.dev/demo/"

        html = self._build(cli=True)
        self.assertIn("<h2>Research Timeline</h2>", html)
        self.assertIn(f'og:image" content="{site}research_timeline.png"', html)
        self.assertIn('data-src="category_timeline_Established.png"', html)

        (self.topic / interaction_map.IMAGE_FILE).write_bytes(b"png")
        (self.topic / interaction_map.SPEC_FILE).write_text(json.dumps({
            "categories": [{"name": "A&B", "papers": 3}, {"name": "C", "papers": 2}],
            "edges": [{"a": "A&B", "b": "C", "direction": "b->a", "links": 1234,
                       "flow_ab": 0, "flow_ba": 3,
                       "label": "shared <data>", "description_ko": "공유 데이터"}],
        }), encoding="utf-8")
        html = self._build(cli=True)
        self.assertIn("<h2>Category Interaction Map</h2>", html)
        self.assertNotIn("<h2>Research Timeline</h2>", html)
        self.assertIn(f'<img src="{interaction_map.IMAGE_FILE}"', html)
        self.assertIn(f'og:image" content="{site}{interaction_map.IMAGE_FILE}"', html)
        self.assertIn(f'og:url" content="{site}"', html)
        self.assertIn('<span class="ix-pair">C &rarr; A&amp;B</span>', html)
        self.assertIn("shared &lt;data&gt;", html)
        self.assertIn("연결 1,234건", html)
        # A map topic never shows a category timeline: without a sub-theme
        # map the category has no figure.
        self.assertNotIn("category_timeline_Established.png", html)

        sub_image = interaction_map.subtheme_image("Established")
        (self.topic / sub_image).write_bytes(b"png")
        (self.topic / interaction_map.SUBTHEME_SPEC_FILE).write_text(json.dumps({"Established": {
            "unit": "sub-theme",
            "categories": [{"name": "S1", "papers": 2}, {"name": "S2", "papers": 1}],
            "edges": [{"a": "S1", "b": "S2", "direction": "both", "links": 7,
                       "label": "shared probes", "description_ko": "프로브 공유"}],
        }}), encoding="utf-8")
        established = self._groups(self._build(cli=True))["Established"]
        self.assertIn(f'data-src="{sub_image}" alt="Established Sub-theme Interaction Map"',
                      established)
        self.assertIn('<span class="ix-pair">S1 &mdash; S2</span>', established)
        self.assertIn("연결 7건", established)
        self.assertNotIn("category_timeline_Established.png", established)


if __name__ == "__main__":
    unittest.main()
