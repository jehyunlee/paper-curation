"""Offline regression tests for the end-to-end public staging boundary."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_deploy as deploy


class DeploymentFlowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.docs = self.root / "docs"
        self.papers = self.docs / "papers"
        self.review = self.papers / "001_Review"
        self.figures = self.review / "figures"
        self.figures.mkdir(parents=True)
        (self.review / "review.md").write_text("# Paper")
        (self.review / "index.html").write_text("local view")
        (self.papers / "_papers_index.json").write_text(json.dumps([
            {"slug": self.review.name, "topics": ["demo"]}]))
        (self.docs / "index.html").write_text("home")
        (self.docs / ".assetsignore").write_text("local/\npapers/_papers_index.json\n")
        for topic in ("demo", "local"):
            (self.docs / topic).mkdir()
            (self.docs / topic / "index.html").write_text("topic view")
        for key, value in (("DOCS_DIR", self.docs), ("PAPERS_DIR", str(self.papers)),
                           ("get_topic_dir", lambda topic: self.docs / topic)):
            self.enterContext(patch.object(deploy, key, value))
        self.enterContext(patch.object(deploy, "ensure_gitignore"))
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.multiple("review_to_html", PAPERS=str(self.papers),
                                         _PIDX=None, _MEMBERS=None, _DEPLOY_TOPICS=None,
                                         _connections_cache={}, _ZOTERO_KEYS={}))
        self.enterContext(patch.multiple("build_topic_index", PAPERS_DIR=str(self.papers),
                                         DOCS_DIR=self.docs, get_topic_dir=lambda t: self.docs / t))
        self.enterContext(patch.multiple("generate_network", PAPERS_DIR=str(self.papers),
                                         get_topic_dir=lambda t: self.docs / t))
        self.enterContext(patch("config_loader.load_config", return_value={}))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))

    def render_topic(self, topic, *, output_docs):
        (output_docs / topic / "index.html").write_text('window._LOCAL_EMAILS = ["test"];')

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.docs.rglob("*") if p.is_file()}

    def set_license(self, license):
        (self.papers / "_papers_index.json").write_text(json.dumps([
            {"slug": self.review.name, "title": "Paper", "topics": ["demo"], "license": license}]))

    def test_discovery_fails_closed(self):
        self.assertEqual(deploy._discover_deployable_topics(), ["demo"])
        alias = self.docs / "alias"
        alias.symlink_to(self.docs / "local")
        with self.assertRaises(ValueError):
            deploy._discover_deployable_topics()
        alias.unlink()
        (self.docs / ".assetsignore").unlink()
        with self.assertRaises(ValueError):
            deploy._discover_deployable_topics(self.docs)

    def test_reject_incomplete_scope_before_conversion(self):
        with patch.object(deploy, "ensure_gitignore") as prepare:
            with self.assertRaises(SystemExit):
                deploy._run_deploy(push=True, topics=["local"])
            prepare.assert_not_called()

    def test_sample_preserves_both_files(self):
        from PIL import Image
        png = self.figures / "fig1.png"
        sibling = png.with_suffix(".webp")
        Image.effect_noise((128, 128), 28).save(png)
        sibling.write_bytes(b"prior webp")
        before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in (png, sibling)]
        deploy._run_deploy(dry_run=True)
        self.assertEqual(before, [(p.stat().st_mtime_ns, p.read_bytes()) for p in (png, sibling)])
        self.assertEqual(len(list(self.figures.iterdir())), 2)

    def test_failed_conversion_keeps_old_webp_png_and_references(self):
        from PIL import Image
        good, broken = self.figures / "fig1.png", self.figures / "fig2.png"
        Image.effect_noise((128, 128), 28).save(good)
        broken.write_bytes(b"invalid")
        sibling = broken.with_suffix(".webp")
        sibling.write_bytes(b"x" * 300)
        refs = "![one](figures/fig1.png) ![two](figures/fig2.png)"
        (self.review / "review.md").write_text(refs)
        index = self.docs / "demo/index.html"
        index.write_text(refs.replace("figures/", "../papers/001_Review/figures/"))
        deploy._run_deploy(topic="demo")
        self.assertFalse(good.exists())
        self.assertTrue(good.with_suffix(".webp").exists())
        self.assertEqual(broken.read_bytes(), b"invalid")
        self.assertEqual(sibling.read_bytes(), b"x" * 300)
        for p in (self.review / "review.md", index):
            self.assertIn("fig1.webp", p.read_text())
            self.assertIn("fig2.png", p.read_text())

    def test_stage_never_touches_originals_even_during_interrupt(self):
        before = self.snapshot()
        def interrupted(topics, *, docs_dir):
            self.assertEqual(before, self.snapshot())
            self.assertIn("window._LOCAL_EMAILS = []", (docs_dir / "demo/index.html").read_text())
            raise KeyboardInterrupt

        with patch.object(deploy, "_preflight_search_indexes"), \
             patch.object(deploy, "_preflight_topics", side_effect=interrupted), \
             patch("review_to_html.convert_review", return_value="public page"), \
             patch("build_topic_index._run_topic_index", side_effect=self.render_topic):
            with self.assertRaises(KeyboardInterrupt):
                deploy._stage_public_site(self.root / "dist-public", ["demo"])
        self.assertEqual(before, self.snapshot())

    def test_nd_index_without_frontmatter_gates_topic_review_audio_and_social_card(self):
        self.set_license("cc-by-nc-nd")
        (self.review / "review.md").write_text("# Paper\n\n## Essence\nSuppressed passage.\n")
        (self.figures / "fig1.webp").write_bytes(b"mock")
        (self.docs / "demo/network.html").write_text("Suppressed passage.")
        stage = self.root / "dist-public"
        before = self.snapshot()
        with patch.object(deploy, "_preflight_search_indexes"), \
             patch.dict(os.environ, PC_ND_POLICY="suppress"), \
             patch("review_to_html._portable_url", return_value="https://example.org"), \
             patch("build_topic_index._refresh_zotero_keys") as refresh:
            deploy._stage_public_site(stage, ["demo"])
        refresh.assert_not_called()
        html = (stage / "papers" / self.review.name / "index.html").read_text()
        self.assertIn("NoDerivatives", html)
        self.assertNotIn("Suppressed passage", html)
        self.assertNotIn("og:description", html)
        self.assertNotIn("og:image", html)
        self.assertNotIn("window._GEMINI_KEY", html)
        self.assertNotIn("Suppressed passage", (stage / "demo/index.html").read_text())
        network = (stage / "demo/network.html").read_text()
        self.assertIn(self.review.name, network)
        self.assertNotIn("Suppressed passage", network)
        self.assertEqual(before, self.snapshot())

    def test_neurips_render_only_updates_staged_network_and_home(self):
        topic = "ai4s-neurips2026"
        (self.docs / "demo").rename(self.docs / topic)
        (self.docs / topic / "network.html").write_text("local network")
        (self.docs / "index.html").write_text('<span data-neurips-stats>local stats</span>')
        (self.papers / "_papers_index.json").write_text(json.dumps([
            {"slug": self.review.name, "title": "Paper", "topics": [topic]}]))
        stage = self.root / "dist-public"
        before = self.snapshot()
        with patch.object(deploy, "_preflight_search_indexes"):
            deploy._stage_public_site(stage, [topic])
        self.assertEqual(before, self.snapshot())
        self.assertIn("1건", (stage / "index.html").read_text())
        self.assertIn(self.review.name, (stage / topic / "network.html").read_text())

    def test_conflicting_frontmatter_cannot_relax_public_policy(self):
        self.set_license("cc-by")
        (self.review / "review.md").write_text("---\nlicense: cc-by-nd\n---\n# Paper\n")
        with patch.object(deploy, "_preflight_search_indexes"), \
             self.assertRaisesRegex(ValueError, "Conflicting public license"):
            deploy._stage_public_site(self.root / "dist-public", ["demo"])

    def test_public_navigation_is_limited_to_approved_topics_and_caches_are_restored(self):
        import review_to_html as renderer
        (self.docs / "_hidden").mkdir()
        (self.docs / "_hidden/index.html").write_text("private topic")
        (self.papers / "_papers_index.json").write_text(json.dumps([
            {"slug": self.review.name, "title": "Paper", "topics": ["demo", "_hidden"]}]))
        stage = self.root / "dist-public"
        previous = {"_hidden"}
        with patch.object(deploy, "_preflight_search_indexes"), \
             patch.object(renderer, "_DEPLOY_TOPICS", previous):
            deploy._stage_public_site(stage, ["demo"])
            self.assertIs(renderer._DEPLOY_TOPICS, previous)
        html = (stage / "papers" / self.review.name / "index.html").read_text()
        self.assertIn("../../demo/index.html", html)
        self.assertNotIn("_hidden", html)

    def test_stage_converts_public_png_and_rewrites_review_card_and_search_only_in_copy(self):
        from PIL import Image
        self.set_license("cc-by")
        (self.review / "review.md").write_text("# Paper\n\n## Essence\n![Plot](figures/fig1.png)\n")
        png = self.figures / "fig1.png"
        Image.effect_noise((128, 128), 28).save(png)
        url = f"../papers/{self.review.name}/figures/fig1.png"
        search = {"papers": {self.review.name: {"figures": [{"url": url}]}}, "chunks": [],
                  "source_options": {"include_text": False, "include_personal_notes": False}}
        (self.docs / "demo/_search_index.json").write_text(json.dumps(search))
        stage = self.root / "dist-public"
        before = self.snapshot()
        with patch.object(deploy, "_preflight_search_indexes"):
            deploy._stage_public_site(stage, ["demo"])
        self.assertEqual(before, self.snapshot())
        self.assertTrue((stage / png.relative_to(self.docs).with_suffix(".webp")).is_file())
        self.assertFalse((stage / png.relative_to(self.docs)).exists())
        html = (stage / "papers" / self.review.name / "index.html").read_text()
        self.assertIn('property="og:image"', html)
        self.assertIn("figures/fig1.webp", html)
        self.assertNotIn("fig1.png", html)
        topic = (stage / "demo/index.html").read_text()
        self.assertIn(url.replace(".png", ".webp"), topic)
        staged_search = json.loads((stage / "demo/_search_index.json").read_text())
        self.assertEqual(staged_search["papers"][self.review.name]["figures"],
                         [{"url": url.replace(".png", ".webp")}])

    def test_ordinary_public_render_omits_zotero_and_preserves_local_figure_payload(self):
        import review_to_html as renderer
        with patch.dict(os.environ, PC_PUBLIC_BUILD="1"), \
             patch.object(renderer, "_zotero_keys", return_value={self.review.name: "TEST1234"}), \
             patch.object(renderer, "_paper_topics", return_value=["demo"]), \
             patch.object(renderer, "_deploy_topics", return_value={"demo"}), \
             patch.object(renderer, "_portable_url", return_value="https://example.org"), \
             patch.object(renderer, "write_figure_payload") as payload:
            html = renderer.convert_review(str(self.review / "review.md"), "demo", str(self.review))
        self.assertNotIn("TEST1234", html)
        self.assertNotIn("zotero://open-pdf", html)
        payload.assert_not_called()

    def test_push_uses_staged_public_view_without_touching_local_files(self):
        topic = self.docs / "demo/index.html"
        (self.docs / "_papers_index.json").write_text("PRIVATE")
        def upload(work):
            stage = work / "dist-public"
            self.assertEqual(topic.read_text(), "topic view")
            self.assertEqual((self.review / "index.html").read_text(), "local view")
            self.assertEqual((stage / "papers/001_Review/index.html").read_text(), "public page")
            self.assertEqual((stage / "demo/index.html").read_text(), "window._LOCAL_EMAILS = [];")
            self.assertFalse((stage / "_papers_index.json").exists())
            self.assertFalse((stage / "local").exists())

        with patch.object(deploy, "_preflight_search_indexes"), \
             patch.object(deploy, "_preflight_topics"), \
             patch("review_to_html._deploy_topics", return_value={"demo"}), \
             patch("review_to_html._paper_topics", return_value=["demo"]), \
             patch("review_to_html.convert_review", return_value="public page"), \
             patch("build_topic_index._run_topic_index", side_effect=self.render_topic), \
             patch.object(deploy, "_wrangler_deploy", side_effect=upload) as wrangler, \
             patch.object(deploy, "_sync_gh_pages_stubs") as stubs, \
             patch.object(deploy, "_verify_cloudflare", return_value=True) as probe:
            deploy._run_deploy(topic="local", push=True, topics=["demo"])
        wrangler.assert_called_once()
        stubs.assert_called_once_with(["demo"])
        probe.assert_called_once_with(["demo"])

    def test_wrangler_receives_only_isolated_workspace(self):
        stage = self.root / "stage"
        (stage / "dist-public").mkdir(parents=True)
        (stage / "dist-public/index.html").write_text("hello")
        with patch.object(deploy, "_wrangler_env", return_value={}), \
             patch.object(deploy.subprocess, "run", return_value=SimpleNamespace(stdout="", returncode=0)) as run:
            deploy._wrangler_deploy(stage)
        self.assertEqual(run.call_args.kwargs["cwd"], stage)
        self.assertIn('directory = "./dist-public"', (stage / "wrangler.toml").read_text())
        self.assertTrue((stage / "worker/index.js").is_file())
        self.assertFalse((stage / "docs").exists())

    def test_probe_every_and_only_requested_public_topic(self):
        with patch("urllib.request.urlopen", return_value=SimpleNamespace(status=200, headers={})) as get:
            self.assertTrue(deploy._verify_cloudflare(["gamma", "delta"]))
        self.assertEqual({call.args[0].full_url for call in get.call_args_list}, {
            deploy.CF_BASE_URL + p for p in ("/", "/index.html", "/gamma/", "/delta/")})


if __name__ == "__main__":
    unittest.main()
