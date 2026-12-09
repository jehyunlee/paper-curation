from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import generate_timelines as gt
from lib import interaction_map as imap
from lib import interaction_map_figure as fig

# Big: 4 papers, Mid: 2, Tiny: 1.
PAPERS = [{"slug": s, "primary_category": c} for s, c in [
    ("b1", "Big"), ("b2", "Big"), ("b3", "Big"), ("b4", "Big"),
    ("m1", "Mid"), ("m2", "Mid"), ("t1", "Tiny"), ("o1", "Other")]]
TITLES = {p["slug"]: p["slug"].upper() for p in PAPERS}
UMAP = {"b1": {"x": 0, "y": 0}, "b2": {"x": 2, "y": 0}, "m1": {"x": 10, "y": 10},
        "m2": {"x": 10, "y": 10}, "t1": {"x": 5, "y": 4}}


def edge(slug, relation="alternative", cosine=0.5, reason="r"):
    return {"slug": slug, "relation": relation, "reason": reason,
            "evidence": {"cosine": cosine}}


CONNECTIONS = {
    # Big-Mid: 4 links, one foundation (target m1 is the basis of b1 -> flow Mid->Big)
    "b1": [edge("m1", "foundation", reason="m1 grounds b1"), edge("m2"), edge("b2"),
           edge("o1"), edge("outside")],
    "b2": [edge("m1", cosine=0.9)],
    "m1": [edge("b3")],
    "m2": [edge("b4", "application")],      # flow Mid->Big
    # Tiny-Mid: 1 link, but Tiny is small, so it is its own best partner
    "t1": [edge("m1", cosine=0.7)],
    "b3": [edge("t1")],                     # Big-Tiny: 1 link
}


def data(**kw):
    return imap.build_interaction_data(PAPERS, CONNECTIONS, UMAP, TITLES, **kw)


def labels(d, **over):
    out = {"categories": {c["name"]: f"{c['name']} focus" for c in d["categories"]},
           "edges": [{"pair": i, "direction": "both", "label": f"thing {i}",
                      "description_ko": f"설명 {i}"} for i in range(1, len(d["edges"]) + 1)]}
    out.update(over)
    return out


class InteractionDataTest(unittest.TestCase):
    def test_counts_cross_links_only_and_normalizes_by_size(self):
        d = data()
        self.assertEqual([c["name"] for c in d["categories"]], ["Big", "Mid", "Tiny"])
        by = {(e["a"], e["b"]): e for e in d["edges"]}
        self.assertEqual(by[("Big", "Mid")]["links"], 5)   # b1x2, b2, m1, m2
        self.assertEqual(by[("Mid", "Tiny")]["links"], 1)
        self.assertEqual(by[("Big", "Tiny")]["links"], 1)
        # affinity = links / sqrt(size_a * size_b); Mid-Tiny outranks Big-Tiny
        self.assertAlmostEqual(by[("Mid", "Tiny")]["affinity"], round(1 / 2 ** 0.5, 3))
        self.assertGreater(by[("Mid", "Tiny")]["affinity"], by[("Big", "Tiny")]["affinity"])

    def test_typed_relations_set_flow_direction(self):
        e = next(e for e in data()["edges"] if (e["a"], e["b"]) == ("Big", "Mid"))
        self.assertEqual((e["flow_ab"], e["flow_ba"]), (0, 2))  # foundation reversed + application

    def test_every_category_keeps_its_strongest_partner_within_the_cap(self):
        d = data(max_edges=1)
        pairs = {(e["a"], e["b"]) for e in d["edges"]}
        # Cap 1 is exceeded only to give each category one edge.
        self.assertEqual(pairs, {("Big", "Mid"), ("Mid", "Tiny")})

    def test_evidence_puts_directed_relations_first_and_dedupes_pairs(self):
        e = next(e for e in data()["edges"] if (e["a"], e["b"]) == ("Big", "Mid"))
        self.assertEqual([ev["relation"] for ev in e["evidence"][:2]], ["foundation", "application"])
        self.assertEqual(e["evidence"][0]["reason"], "m1 grounds b1")
        self.assertEqual(len({frozenset((ev["source"], ev["target"])) for ev in e["evidence"]}),
                         len(e["evidence"]))

    def test_positions_scale_centroids_with_y_from_the_top(self):
        cats = {c["name"]: c for c in data()["categories"]}
        self.assertEqual((cats["Big"]["x"], cats["Big"]["y"]), (10, 90))
        self.assertEqual((cats["Mid"]["x"], cats["Mid"]["y"]), (90, 10))
        self.assertTrue(10 < cats["Tiny"]["x"] < 90)

    def test_input_hash_tracks_the_data(self):
        self.assertEqual(data()["input_hash"], data()["input_hash"])
        changed = dict(CONNECTIONS, t1=[edge("m1"), edge("b1")])
        other = imap.build_interaction_data(PAPERS, changed, UMAP, TITLES)
        self.assertNotEqual(data()["input_hash"], other["input_hash"])
        moved = imap.build_interaction_data(PAPERS, CONNECTIONS, dict(UMAP, t1={"x": 0, "y": 9}),
                                            TITLES)
        self.assertEqual(data()["input_hash"], moved["input_hash"])  # layout only


class LabelsTest(unittest.TestCase):
    def test_apply_labels_normalizes_direction_and_rejects_gaps(self):
        d = data()
        lab = labels(d)
        lab["edges"][0]["direction"] = "B → A"
        spec = imap.apply_labels(d, lab)
        self.assertEqual(spec["edges"][0]["direction"], "b->a")
        self.assertNotIn("evidence", spec["edges"][0])
        with self.assertRaises(ValueError):
            imap.apply_labels(d, labels(d, edges=lab["edges"][:-1]))
        with self.assertRaises(ValueError):
            imap.apply_labels(d, labels(d, categories={"Big": "x"}))
        bad = labels(d)
        bad["edges"][0]["direction"] = "sideways"
        with self.assertRaises(ValueError):
            imap.apply_labels(d, bad)

    def test_parse_labels_accepts_fenced_json(self):
        self.assertEqual(imap.parse_labels('ok\n```json\n{"a": 1}\n```'), {"a": 1})
        with self.assertRaises(ValueError):
            imap.parse_labels("no json here")

    def test_page_list_escapes_and_shows_counts(self):
        d = data()
        lab = labels(d)
        lab["edges"][0]["description_ko"] = "<b>x</b>"
        out = imap.interaction_list_html(imap.apply_labels(d, lab))
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", out)
        self.assertIn("연결 5건", out)
        self.assertEqual(out.count("<li>"), len(d["edges"]))


class EnsureSpecTest(unittest.TestCase):
    def test_labels_are_reused_until_categories_or_arrows_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "_paper_connections.json").write_text(json.dumps(CONNECTIONS))
            (topic_dir / "_umap_coords.json").write_text(json.dumps(UMAP))
            papers = [p | {"title": TITLES[p["slug"]]} for p in PAPERS]
            reply = json.dumps(labels(data()))
            with patch.object(gt, "opus_streaming_call", return_value=reply) as opus:
                spec = gt.ensure_interaction_map_spec("t", papers, str(topic_dir))
                gt.ensure_interaction_map_spec("t", papers, str(topic_dir))
                self.assertEqual(opus.call_count, 1)
                self.assertEqual(json.loads((topic_dir / imap.SPEC_FILE).read_text()), spec)
                # A layout-only change refreshes positions without new labels.
                (topic_dir / "_umap_coords.json").write_text(
                    json.dumps(dict(UMAP, t1={"x": 0, "y": 9})))
                moved = gt.ensure_interaction_map_spec("t", papers, str(topic_dir))
                self.assertEqual(opus.call_count, 1)
                tiny = lambda s: next(c for c in s["categories"] if c["name"] == "Tiny")
                self.assertNotEqual((tiny(moved)["x"], tiny(moved)["y"]),
                                    (tiny(spec)["x"], tiny(spec)["y"]))
                self.assertEqual(tiny(moved)["tagline"], tiny(spec)["tagline"])
                self.assertEqual(json.loads((topic_dir / imap.SPEC_FILE).read_text()), moved)
                gt.ensure_interaction_map_spec("t", papers, str(topic_dir), force=True)
                self.assertEqual(opus.call_count, 2)


class TimelineRunTest(unittest.TestCase):
    def _run(self, root, topic_dir, **kw):
        papers = root / "papers"
        papers.mkdir(exist_ok=True)
        (papers / "_papers_index.json").write_text(json.dumps([]), encoding="utf-8")
        with patch.object(gt, "PAPERS_DIR", str(papers)), \
             patch.object(gt, "__file__", str(root / "generate_timelines.py")), \
             patch.object(gt, "get_topic_dir", return_value=topic_dir), \
             patch.object(gt, "diagnose_timeline_capabilities",
                          return_value={"available": True, "status": "ready"}), \
             patch.object(gt, "generate_candidates") as images, \
             patch.object(gt, "build_main_narrative_from_summaries") as narrative:
            result = gt._run_timeline(topic="test", images_only=True, main_only=True, **kw)
        images.assert_not_called()
        narrative.assert_not_called()
        return result

    def test_images_only_map_run_draws_the_saved_spec_without_an_image_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, topic_dir = Path(tmp), Path(tmp, "topic")
            topic_dir.mkdir()
            (topic_dir / "_category_narratives.json").write_text("[]")
            missing = self._run(root, topic_dir, interaction_map=True)
            self.assertEqual(missing["status"], "insufficient-data")
            self.assertEqual(missing["missing_paths"], [str(topic_dir / imap.SPEC_FILE)])

            (topic_dir / imap.SPEC_FILE).write_text(json.dumps(figure_spec()))
            self._run(root, topic_dir)  # the saved spec alone selects the map
            self.assertEqual((topic_dir / imap.IMAGE_FILE).read_bytes()[:4], b"\x89PNG")
            self.assertFalse((topic_dir / "research_timeline.png").exists())


class VenueSummaryTest(unittest.TestCase):
    def test_map_topic_summary_describes_the_map_without_chronology(self):
        index = [{"slug": p["slug"], "title": TITLES[p["slug"]], "date": "2026-01-01",
                  "topics": ["test"], "essence": "e",
                  "classifications": {"test": {"primary_category": p["primary_category"],
                                                "sub_category": "s"}}} for p in PAPERS]

        def narrative(papers, topic, cat, **kwargs):
            return "m", "c", {"category": cat, "paper_count": len(papers), "time_span": "1995-2026",
                               "milestones": [{"year": "1995", "label": "origin"}],
                               "sub_themes": [{"name": f"{cat} theme", "paper_count": 1,
                                               "key_developments": [f"{cat}Bench"]}],
                               "current_state_summary": f"{cat} now"}

        prompts = []

        def opus(prompt, max_tokens):
            prompts.append(prompt)
            return json.dumps(labels(data())) if len(prompts) == 1 else "학회 지형 요약이다."

        with tempfile.TemporaryDirectory() as tmp:
            root, topic_dir = Path(tmp), Path(tmp, "topic")
            topic_dir.mkdir()
            (root / "papers").mkdir()
            (root / "papers" / "_papers_index.json").write_text(json.dumps(index))
            (topic_dir / "_paper_connections.json").write_text(json.dumps(CONNECTIONS))
            (topic_dir / "_umap_coords.json").write_text(json.dumps(UMAP))
            narr_path = topic_dir / "_timeline_narrative.json"

            def run():
                with patch.object(gt, "PAPERS_DIR", str(root / "papers")), \
                     patch.object(gt, "__file__", str(root / "generate_timelines.py")), \
                     patch.object(gt, "get_topic_dir", return_value=topic_dir), \
                     patch.object(gt, "build_category_narrative", side_effect=narrative), \
                     patch.object(gt, "opus_streaming_call", side_effect=opus), \
                     patch.dict(os.environ, {"TIMELINE_NARRATIVE_PARALLEL": "1"}):
                    gt._run_timeline(topic="test", narrative_only=True, interaction_map=True)

            run()
            spec = json.loads((topic_dir / imap.SPEC_FILE).read_text())
            saved = json.loads(narr_path.read_text())
            self.assertEqual(saved["executive_summary_ko"], "학회 지형 요약이다.")
            self.assertEqual(saved["interaction_input_hash"], spec["input_hash"])
            summary_prompt = prompts[1]
            self.assertIn("Big ↔ Mid (연결 5건): thing 1", summary_prompt)
            self.assertIn("BigBench", summary_prompt)
            self.assertIn("연대기 표현 금지", summary_prompt)
            self.assertNotIn("1995", summary_prompt)  # milestones/time_span are left out

            run()  # map and narratives unchanged: no Opus call
            self.assertEqual(len(prompts), 2)

            narr_path.write_text(json.dumps(saved | {"interaction_input_hash": "old map"}))
            run()  # the summary was written from another map: rewrite it only
            self.assertEqual(len(prompts), 3)
            self.assertIn("연대기 표현 금지", prompts[2])


# One category's papers, grouped into sub-themes Big/Mid/Tiny like PAPERS.
SUB_PAPERS = [{"slug": p["slug"], "primary_category": "Cat", "sub_category": p["primary_category"]}
              for p in PAPERS]
# Labels covering every node name and up to 12 pairs (extra entries are ignored).
ANY_LABELS = json.dumps({
    "categories": {n: f"{n} focus" for n in ("Big", "Mid", "Tiny", "Cat", "Solo")},
    "edges": [{"pair": i, "direction": "a->b", "label": f"flow {i}", "description_ko": "설명"}
              for i in range(1, 13)]})


class SubthemeMapTest(unittest.TestCase):
    def test_sub_themes_are_nodes_and_only_the_largest_are_kept(self):
        sub = imap.build_interaction_data(SUB_PAPERS, CONNECTIONS, UMAP, TITLES, group="sub_category")
        self.assertEqual(sub["categories"], data()["categories"])
        self.assertEqual(sub["edges"], data()["edges"])
        top2 = imap.build_interaction_data(SUB_PAPERS, CONNECTIONS, UMAP, TITLES,
                                           group="sub_category", max_nodes=2)
        self.assertEqual([c["name"] for c in top2["categories"]], ["Big", "Mid"])
        self.assertEqual([(e["a"], e["b"]) for e in top2["edges"]], [("Big", "Mid")])

    def test_prompt_frames_sub_themes_of_the_category(self):
        d = data()
        sub = imap.label_prompt(d, {"Big": ["probes"]}, "conf", parent="Cat")
        self.assertIn('sub-themes of the research category "Cat" at one conference ("conf")', sub)
        self.assertIn("Selected sub-theme pairs", sub)
        self.assertIn("- Big (4 papers): probes", sub)
        self.assertIn('"<sub-theme name>"', sub)
        # Only the parent and the JSON schema key mention categories.
        self.assertNotIn("categor", sub.replace('research category "Cat"', "")
                                       .replace('{"categories":', ""))
        main = imap.label_prompt(d, {}, "conf")
        self.assertIn("Selected category pairs", main)
        self.assertIn('"<category name>"', main)

    def test_context_strips_references_and_names_the_most_linked_papers(self):
        ctx = imap.subtheme_context(SUB_PAPERS, {"Big": "Big 탐구 [12] 요약 [3]"}, CONNECTIONS, TITLES)
        self.assertEqual(ctx["Big"], ["Big 탐구 요약", 'e.g. "B1"', 'e.g. "B2"'])
        self.assertEqual(ctx["Tiny"], ['e.g. "T1"'])

    def test_run_draws_a_map_per_category_and_reuses_labels(self):
        index = [{"slug": p["slug"], "title": TITLES[p["slug"]], "date": "2026-01-01",
                  "topics": ["test"],
                  "classifications": {"test": {"primary_category": "Cat",
                                                "sub_category": p["sub_category"]}}}
                 for p in SUB_PAPERS]
        index += [{"slug": s, "title": s.upper(), "date": "2026-01-01", "topics": ["test"],
                   "classifications": {"test": {"primary_category": "Solo", "sub_category": "only"}}}
                  for s in ("s1", "s2")]
        connections = dict(CONNECTIONS, s1=[edge("b1")], s2=[edge("s1")])
        prompts = []

        def opus(prompt, max_tokens):
            prompts.append(prompt)
            return ANY_LABELS if "Return only JSON" in prompt else "요약이다."

        def narrative(papers, topic, cat, **kwargs):
            return "m", "c", {"category": cat, "paper_count": len(papers)}

        with tempfile.TemporaryDirectory() as tmp:
            root, topic_dir = Path(tmp), Path(tmp, "topic")
            topic_dir.mkdir()
            (root / "papers").mkdir()
            (root / "papers" / "_papers_index.json").write_text(json.dumps(index))
            (topic_dir / "_paper_connections.json").write_text(json.dumps(connections))
            (topic_dir / "_umap_coords.json").write_text(json.dumps(UMAP))

            def run(**kw):
                with patch.object(gt, "PAPERS_DIR", str(root / "papers")), \
                     patch.object(gt, "__file__", str(root / "generate_timelines.py")), \
                     patch.object(gt, "get_topic_dir", return_value=topic_dir), \
                     patch.object(gt, "build_category_narrative", side_effect=narrative), \
                     patch.object(gt, "opus_streaming_call", side_effect=opus), \
                     patch.object(gt, "generate_candidates") as images, \
                     patch.dict(os.environ, {"TIMELINE_NARRATIVE_PARALLEL": "1"}):
                    gt._run_timeline(topic="test", interaction_map=True, **kw)
                images.assert_not_called()

            run(narrative_only=True)  # the maps are drawn with their specs
            specs = imap.load_subtheme_specs(str(topic_dir))
            self.assertEqual(sorted(specs), ["Cat", "Solo"])
            self.assertIsNone(specs["Solo"])  # one sub-theme: nothing to link
            self.assertEqual(specs["Cat"]["unit"], "sub-theme")
            self.assertEqual([c["name"] for c in specs["Cat"]["categories"]], ["Big", "Mid", "Tiny"])
            self.assertEqual((topic_dir / imap.subtheme_image("Cat")).read_bytes()[:4], b"\x89PNG")
            self.assertFalse((topic_dir / imap.subtheme_image("Solo")).exists())
            self.assertEqual((topic_dir / imap.IMAGE_FILE).read_bytes()[:4], b"\x89PNG")
            sub_prompts = [p for p in prompts if "sub-themes of the research category" in p]
            self.assertEqual(len(sub_prompts), 1)
            self.assertIn('"Cat"', sub_prompts[0])
            self.assertIn('e.g. "B1"', sub_prompts[0])
            self.assertEqual(len(prompts), 3)  # sub-theme labels, map labels, summary

            (topic_dir / imap.subtheme_image("Cat")).unlink()
            run()  # inputs unchanged: no Opus call, the map is redrawn
            self.assertEqual(len(prompts), 3)
            self.assertTrue((topic_dir / imap.subtheme_image("Cat")).exists())

            (topic_dir / imap.subtheme_image("Cat")).unlink()
            run(images_only=True, category_only=True)
            self.assertEqual(len(prompts), 3)
            self.assertTrue((topic_dir / imap.subtheme_image("Cat")).exists())

    def test_figure_shows_recorded_counts_beside_the_relation_labels(self):
        spec = figure_spec() | {"unit": "sub-theme"}
        spec["edges"][0]["links"] = 1234
        visible = []
        import matplotlib.axes
        original = matplotlib.axes.Axes.text

        def spy(self, x, y, s, *a, **kw):
            if kw.get("bbox") or kw.get("ha") == "right":
                visible.append(s)
            return original(self, x, y, s, *a, **kw)

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(matplotlib.axes.Axes, "text", spy):
            fig.render(spec, Path(tmp, "m.png"))
        self.assertEqual(visible[:-1], [f"{e['label']}  · {e['links']:,}" for e in spec["edges"]])
        self.assertIn(visible[-1], (fig._legend("sub-theme", True), fig._legend("sub-theme", False)))


class ResumeArtifactsTest(unittest.TestCase):
    def test_map_topics_require_the_map_instead_of_the_timeline(self):
        import run_update_force as runner
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            for name in ("_category_summaries.json", "_category_narratives.json",
                         "_timeline_narrative.json"):
                (topic_dir / name).write_text("{}")
            with patch.object(runner, "get_topic_dir", return_value=topic_dir):
                self.assertIn("research_timeline.png",
                              runner._topic_default_artifacts_missing("t"))
                (topic_dir / imap.SPEC_FILE).write_text("{}")
                missing = runner._topic_default_artifacts_missing("t")
                self.assertIn(imap.IMAGE_FILE, missing)
                self.assertNotIn("research_timeline.png", missing)
                (topic_dir / imap.IMAGE_FILE).write_bytes(b"png")
                self.assertNotIn(imap.IMAGE_FILE, runner._topic_default_artifacts_missing("t"))

    def test_map_topic_categories_require_sub_theme_maps(self):
        import run_update_force as runner
        import validate_papers
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "_new_classification.json").write_text(json.dumps({
                "categories": [{"name": "A"}, {"name": "B"}, {"name": "Solo"}],
                "assignments": [{"primary_category": c} for c in ("A", "B", "Solo")]}))
            (topic_dir / "category_timeline_A.png").write_bytes(b"png")
            (topic_dir / imap.SPEC_FILE).write_text("{}")
            (topic_dir / imap.SUBTHEME_SPEC_FILE).write_text(json.dumps(
                {"A": {"categories": []}, "B": {"categories": []}, "Solo": None}))
            (topic_dir / imap.subtheme_image("B")).write_bytes(b"png")
            with patch.object(runner, "get_topic_dir", return_value=topic_dir), \
                 patch.object(validate_papers, "get_topic_dir", return_value=topic_dir):
                missing = runner._topic_default_artifacts_missing("t")
                self.assertIn(imap.subtheme_image("A"), missing)  # the old timeline does not count
                self.assertNotIn(imap.subtheme_image("B"), missing)
                self.assertNotIn(imap.subtheme_image("Solo"), missing)  # nothing to draw
                self.assertEqual(runner._split_cats_by_image_presence("t", ["A", "B", "Solo"]),
                                 (["B", "Solo"], ["A"]))
                self.assertEqual(validate_papers.check_timeline_mismatch("t"),
                                 ["  [timeline] MISSING image for category slug: A"])


def figure_spec():
    """Ten categories, two of them at the same spot, one without a position."""
    cats = [{"name": f"Category number {i}", "papers": 100 - 9 * i,
             "tagline": f"focus of category {i}", "x": 10 + (i % 5) * 20, "y": 20 + (i // 5) * 60}
            for i in range(10)]
    cats[1].update(x=cats[0]["x"], y=cats[0]["y"])
    del cats[9]["x"], cats[9]["y"]
    edges = [{"a": cats[i]["name"], "b": cats[j]["name"], "affinity": 1 / (k + 1),
              "links": 10 - k, "direction": d, "label": f"shared method {k}",
              "flow_ab": int(d == "a->b"), "flow_ba": int(d == "b->a"),
              "description_ko": "설명"}
             for k, (i, j, d) in enumerate([(0, 1, "both"), (0, 5, "a->b"), (2, 7, "b->a"),
                                            (3, 4, "both"), (6, 9, "a->b"), (8, 2, "both"),
                                            (1, 6, "both"), (4, 9, "b->a")])]
    return {"version": imap.SPEC_VERSION, "categories": cats, "edges": edges}


def card():
    """A typical card, relative to the canvas like the rendered ones."""
    return (0.16 * fig.W, 0.145 * fig.H)


def boxes_of(sizes, pos):
    return {k: (x - sizes[k][0] / 2, y - sizes[k][1] / 2, x + sizes[k][0] / 2, y + sizes[k][1] / 2)
            for k, (x, y) in pos.items()}


class FigureTest(unittest.TestCase):
    def test_width_uses_affinity_not_rank_or_raw_counts(self):
        widths = fig.strength_widths([{"affinity": a, "links": n}
                                      for a, n in [(0.1, 50), (0.1, 1), (0.11, 4), (0.8, 11)]])
        self.assertEqual(widths[0], widths[1])
        self.assertLess(widths[1], widths[2])
        self.assertLess(widths[2] - widths[1], widths[3] - widths[2])
        self.assertEqual(fig.strength_widths([]), {})
        self.assertGreater(fig.strength_widths([{"affinity": 0}])[0], 0)

    def test_legend_distinguishes_counts_strength_and_direction(self):
        for unit, ko, en in [(None, "범주", "categories"), ("sub-theme", "하위 주제", "sub-themes")]:
            for token in (ko, "링크 수", "크기를 보정", "방향 미확정", "→"):
                self.assertIn(token, fig._legend(unit, True))
            for token in (en, "paper links", "size-adjusted", "no single direction", "→"):
                self.assertIn(token, fig._legend(unit, False))

    def test_layout_keeps_cards_apart_and_on_the_canvas(self):
        spec = figure_spec()
        sizes = {c["name"]: card() for c in spec["categories"]}
        sizes["Category number 0"] = (0.21 * fig.W, 0.2 * fig.H)
        pos = fig.layout_nodes(sizes, fig._seeds(spec["categories"]),
                               [(e["a"], e["b"]) for e in spec["edges"]])
        boxes = boxes_of(sizes, pos)
        names = sorted(boxes)
        for i, a in enumerate(names):
            x0, y0, x1, y1 = boxes[a]
            self.assertTrue(0 <= x0 and x1 <= fig.W and 0 <= y0 and y1 <= fig.H, a)
            for b in names[i + 1:]:
                self.assertEqual(fig._overlap(boxes[a], boxes[b]), 0.0, (a, b))
        self.assertEqual(pos, fig.layout_nodes(sizes, fig._seeds(spec["categories"]),
                                               [(e["a"], e["b"]) for e in spec["edges"]]))

    def test_labels_avoid_cards_and_each_other(self):
        spec = figure_spec()
        sizes = {c["name"]: card() for c in spec["categories"]}
        pos = fig.layout_nodes(sizes, fig._seeds(spec["categories"]),
                               [(e["a"], e["b"]) for e in spec["edges"]])
        boxes = boxes_of(sizes, pos)
        lw, lh = 0.1 * fig.W, 0.05 * fig.H
        routes = fig.place_edges(boxes, spec["edges"], [(lw, lh)] * len(spec["edges"]))
        self.assertEqual(len(routes), len(spec["edges"]))
        labels = [(x - lw / 2, y - lh / 2, x + lw / 2, y + lh / 2)
                  for x, y in (r["label_at"] for r in routes)]
        for i, lb in enumerate(labels):
            self.assertFalse(any(fig._overlap(lb, b) for b in boxes.values()), i)
            self.assertFalse(any(fig._overlap(lb, other) for other in labels[i + 1:]), i)

    def test_arrange_keeps_the_layout_whose_arrows_fit_best(self):
        spec = figure_spec()
        sizes = {c["name"]: card() for c in spec["categories"]}
        seeds = fig._seeds(spec["categories"])
        label_sizes = [(0.1 * fig.W, 0.05 * fig.H)] * len(spec["edges"])
        costs = []
        for anchor in fig.ANCHORS:
            pos = fig.layout_nodes(sizes, seeds, [(e["a"], e["b"]) for e in spec["edges"]],
                                   anchor=anchor)
            routes = fig.place_edges(boxes_of(sizes, pos), spec["edges"], label_sizes)
            costs.append(sum(r["cost"] for r in routes))
        pos, boxes, routes = fig.arrange(sizes, seeds, spec["edges"], label_sizes)
        self.assertEqual(sum(r["cost"] for r in routes), min(costs))
        self.assertEqual(boxes, boxes_of(sizes, pos))

    def test_a_label_away_from_its_arrow_gets_a_tie(self):
        box = (1.0, 1.0, 2.0, 1.5)
        self.assertIsNone(fig.leader({"anchor": (1.5, 1.2), "box": box}))   # on the arrow
        self.assertIsNone(fig.leader({"anchor": (1.5, 1.6), "box": box}))   # hugging it
        self.assertEqual(fig.leader({"anchor": (2.5, 1.2), "box": box}), ((2.5, 1.2), (2.0, 1.2)))

    def test_render_draws_exactly_the_spec_arrows(self):
        spec = figure_spec()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "map.png")
            drawn = fig.render(spec, out)
            self.assertEqual(out.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        expected = [(e["b"], e["a"], "-|>") if e["direction"] == "b->a"
                    else (e["a"], e["b"], "-" if e["direction"] == "both" else "-|>")
                    for e in spec["edges"]]
        self.assertEqual(drawn, expected)


if __name__ == "__main__":
    unittest.main()
