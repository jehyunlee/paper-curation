"""Offline publication tests using disposable files only."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from pipeline.lib.public_assets import plan_assets, stage_assets


class PublicAssetsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "docs"
        self.stage = self.root / "upload"
        self.put(".assetsignore", "local/\npublic/not-for-cloud.pdf\npapers/_papers_index.json\n")
        self.put("papers/_papers_index.json", [
            {"slug": "p", "topics": ["pub", "local"], "license": "cc-by"},
            {"slug": "q", "topics": ["local"]},
            {"slug": "r", "topics": ["pub"], "license": "unknown"},
        ])
        for rel in ("index.html", "pub/index.html", "local/index.html", "papers/p/index.html",
                    "papers/r/index.html", "papers/q/index.html", "pub/network.html", "_local_keys.json",
                    "_papers_index.json", "papers/p/notes.md", "papers/p/bibliography.json",
                    "pub/_search_index.offline.json", "pub/_search_index_offline_emb.bin",
                    "papers/p/figures/fig1.webp", "papers/r/figures/fig1.webp", "papers/p/figures/fig1_backup.webp",
                    "public/not-for-cloud.pdf", "public/slides.pdf", "pub/_zotero_keys.json",
                    "papers/p/index.html.bak", "pub/rogue.html", "pub/_papers_index.json"):
            self.put(rel, "example")
        self.search = {"papers": {"p": {}}, "chunks": [{"slug": "p", "section": "Essence"}],
                       "source_options": {"include_text": False, "include_personal_notes": False}}
        self.put("pub/_search_index.json", self.search)
        self.put("pub/_paper_connections.json", {"p": [{"slug": "r"}, {"slug": "q"}], "q": []})

    def put(self, rel, value):
        p = self.docs / rel
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
        return p

    def test_exact_publish_scope_and_no_source_changes(self):
        before = {p: p.read_bytes() for p in self.docs.rglob("*") if p.is_file()}
        plan = plan_assets(self.docs, ["pub"])
        self.assertEqual(set(plan), {"index.html", "pub/index.html", "pub/network.html", "pub/_search_index.json",
                                     "pub/_paper_connections.json", "papers/p/index.html", "papers/r/index.html",
                                     "papers/p/figures/fig1.webp", "public/slides.pdf"})
        self.assertEqual(plan, stage_assets(self.docs, self.stage, ["pub"]))
        self.assertEqual(plan, sorted(p.relative_to(self.stage).as_posix() for p in self.stage.rglob("*") if p.is_file()))
        self.assertEqual({"p": [{"slug": "r"}]}, json.loads((self.stage / "pub/_paper_connections.json").read_text()))
        self.assertEqual(before, {p: p.read_bytes() for p in self.docs.rglob("*") if p.is_file()})

    def test_stale_public_primary_cannot_publish_local_only_or_unassigned_paper(self):
        source = "papers/_papers_index.json"
        records = json.loads((self.docs / source).read_text())
        for fields in ({"topics": ["local"]}, {"topics": []}, {}):
            with self.subTest(fields=fields):
                records[1] = {"slug": "q", "primary_topic": "pub", **fields}
                self.put(source, records)
                with self.assertRaisesRegex(ValueError, "primary_topic 'pub' missing from topics"):
                    plan_assets(self.docs, ["pub"])
                with self.assertRaisesRegex(ValueError, "primary_topic"):
                    stage_assets(self.docs, self.stage, ["pub"])
                self.assertFalse(self.stage.exists())

    def test_only_public_primary_must_be_an_explicit_member(self):
        source = "papers/_papers_index.json"
        records = json.loads((self.docs / source).read_text())
        records[0]["primary_topic"] = "pub"
        records[1].update(primary_topic="local", topics=[])
        records[2]["primary_topic"] = "local"
        self.put(source, records)
        plan = plan_assets(self.docs, ["pub"])
        self.assertIn("papers/p/index.html", plan)
        self.assertIn("papers/r/index.html", plan)
        self.assertNotIn("papers/q/index.html", plan)

    def test_reject_private_ambiguous_and_malformed_search(self):
        for invalid in ({"source_options": {}}, {"source_options": {**self.search["source_options"], "include_text": True}},
                        {"source_options": {**self.search["source_options"], "include_personal_notes": True}},
                        {"papers": {"q": {}}}, {"chunks": [{"slug": "p", "section": "Personal Note"}]},
                        {"chunks": [{"slug": "q", "section": "Essence"}]}, {"emb_file": "../notes/private"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.put("pub/_search_index.json", {**self.search, **invalid})
                plan_assets(self.docs, ["pub"])

    def test_forbidden_scope_and_symlink(self):
        for topics in ([], ["local"], ["pub", "local"], ["../pub"], ["_cross"], ["papers"]):
            with self.subTest(topics=topics), self.assertRaises(ValueError):
                plan_assets(self.docs, topics)
        (self.docs / "pub/feed.xml").symlink_to(self.docs / "_local_keys.json")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            plan_assets(self.docs, ["pub"])

    def test_preexisting_or_nested_destination_forbidden(self):
        self.stage.mkdir()
        (self.stage / "secret").touch()
        for dst in (self.docs / "out", self.stage):
            with self.assertRaises(ValueError):
                stage_assets(self.docs, dst, ["pub"])

    def test_reject_residual_local_values(self):
        for i, marker in enumerate(('{"pdf_path":"/my/file"}', '/Users/example/data/file',
                                     'zotero://open-pdf/library/items/ABCDEFGH',
                                     'window._LOCAL_EMAILS = ["recipient@example.com"]',
                                     'const _LLM_KEY = "example-private-value"')):
            self.put("pub/index.html", marker)
            with self.subTest(marker=i), self.assertRaisesRegex(ValueError, "Sensitive content"):
                stage_assets(self.docs, self.root / str(i), ["pub"])

    def test_hybrid_pair_must_exist(self):
        self.put("pub/_search_index.json", {**self.search, "emb_file": "_search_index_emb.bin"})
        with self.assertRaisesRegex(ValueError, "Missing"):
            plan_assets(self.docs, ["pub"])
        self.put("pub/_search_index_emb.bin", "vectors")
        self.assertIn("pub/_search_index_emb.bin", plan_assets(self.docs, ["pub"]))

    @patch.dict("os.environ", {"PC_ND_POLICY": "suppress"})
    def test_staged_atom_uses_current_members_and_omits_nd_summary(self):
        self.put("papers/_papers_index.json", [
            {"slug": "p", "topics": ["pub"], "title": "Public", "essence": "Visible & allowed"},
            {"slug": "q", "topics": ["local"], "title": "Local only"},
            {"slug": "r", "topics": ["pub"], "title": "Protected", "license": "cc-by-nd",
             "essence": "Suppressed summary"},
        ])
        self.put("pub/_new_classification.json", {"assignments": [{"slug": "q"}]})
        self.put("pub/feed.xml", "<feed>stale private entry</feed>")
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.docs.rglob("*") if p.is_file()}
        stage_assets(self.docs, self.stage, ["pub"])
        xml = (self.stage / "pub/feed.xml").read_text()
        feed = ElementTree.fromstring(xml)
        entries = {entry.findtext("{*}title"): entry for entry in feed.findall("{*}entry")}
        self.assertEqual(set(entries), {"Public", "Protected"})
        self.assertEqual(entries["Public"].findtext("{*}summary"), "Visible & allowed")
        self.assertIsNone(entries["Protected"].find("{*}summary"))
        self.assertNotIn("Suppressed summary", xml)
        self.assertNotIn("stale private entry", xml)
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.read_bytes())
                                  for p in self.docs.rglob("*") if p.is_file()})

    def test_search_only_references_each_papers_own_public_assets(self):
        visible = {"url": "../papers/p/figures/fig1.webp", "caption": "Visible"}
        private = {"url": "../papers/r/figures/fig1.webp", "caption": "Private"}
        self.search.update({
            "papers": {"p": {"figures": [visible, private, {"url": "../papers/p/figures/fig2.webp"},
                                          {"url": "https://example.org"}, {"url": None}]},
                       "r": {"figures": [visible, private]}},
            "emb_file": "_search_index_emb.bin",
        })
        source = self.put("pub/_search_index.json", self.search)
        self.put("pub/_search_index_emb.bin", "original vectors")
        stage_assets(self.docs, self.stage, ["pub"])
        staged = json.loads((self.stage / "pub/_search_index.json").read_text())
        self.assertEqual(staged["papers"], {"p": {"figures": [visible]}, "r": {"figures": []}})
        self.assertEqual(staged["chunks"], self.search["chunks"])
        self.assertEqual((self.stage / "pub/_search_index_emb.bin").read_text(), "original vectors")
        self.assertEqual(json.loads(source.read_text()), self.search)

    @patch.dict("os.environ", {"PC_ND_POLICY": "suppress"})
    def test_stale_nd_search_is_blocked_until_rebuilt(self):
        self.put("papers/_papers_index.json", [{"slug": "p", "topics": ["pub"], "license": "cc-by-nd"}])
        with self.assertRaisesRegex(ValueError, "chunks"):
            plan_assets(self.docs, ["pub"])
        self.search["chunks"][0]["section"] = "Title"
        self.search["papers"]["p"]["figures"] = [{"url": "../papers/p/figures/fig1.webp"}]
        self.put("pub/_search_index.json", self.search)
        stage_assets(self.docs, self.stage, ["pub"])
        staged = json.loads((self.stage / "pub/_search_index.json").read_text())
        self.assertEqual(staged["papers"]["p"]["figures"], [])

    def test_unplanned_renderer_output_is_rejected(self):
        def render(stage, members, licenses):
            for folder in ("pub", "papers/p", "papers/r"):
                (stage / folder / "index.html").touch()
            (stage / "_internal.json").touch()
        with self.assertRaisesRegex(ValueError, "public plan"):
            stage_assets(self.docs, self.stage, ["pub"], render=render)

    def test_license_change_during_render_is_rejected_even_if_file_list_matches(self):
        def render(stage, members, licenses):
            for folder in ("pub", "papers/p", "papers/r"):
                (stage / folder / "index.html").touch()
            source = "papers/_papers_index.json"
            records = json.loads((self.docs / source).read_text())
            records[0]["license"] = "cc-by-nc"
            self.put(source, records)
        with self.assertRaisesRegex(ValueError, "licenses changed"):
            stage_assets(self.docs, self.stage, ["pub"], render=render)

    def test_only_authorized_webp_targets_are_converted_and_scanned(self):
        self.put(".assetsignore", "local/\npapers/p/figures/fig2.webp\n")
        self.put("papers/p/figures/fig2.png", "unchanged")
        self.put("papers/p/figures/fig3.png", "convert")
        def convert(pngs):
            self.assertEqual(pngs, [str(self.stage / "papers/p/figures/fig3.png")])
            png = Path(pngs[0])
            png.rename(png.with_suffix(".webp"))
        staged = stage_assets(self.docs, self.stage, ["pub"], prepare_figures=convert)
        self.assertIn("papers/p/figures/fig2.png", staged)
        self.assertNotIn("papers/p/figures/fig2.webp", staged)
        self.assertIn("papers/p/figures/fig3.webp", staged)
        self.assertNotIn("papers/p/figures/fig3.png", staged)

    def test_unredacted_relationships_are_rejected(self):
        self.put("pub/_paper_connections.json", {"p": [{"slug": "r", "evidence": {"quote": "private"}}]})
        with self.assertRaisesRegex(ValueError, "Unredacted"):
            stage_assets(self.docs, self.stage, ["pub"])

    def test_root_html_receives_same_scrub_check(self):
        self.put("index.html", "file:///Users/author/data")
        with self.assertRaisesRegex(ValueError, "Sensitive"):
            stage_assets(self.docs, self.stage, ["pub"])

    def test_custom_topic_exclusion_with_no_trailing_slash(self):
        self.put(".assetsignore", "pub\n")
        with self.assertRaisesRegex(ValueError, "excluded topic"):
            plan_assets(self.docs, ["pub"])


if __name__ == "__main__":
    unittest.main()
