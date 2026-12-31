"""Builder contracts for keyless BM25 and opt-in hybrid search indexes."""
from __future__ import annotations

import builtins
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import api as public_api  # noqa: E402
import build_search_index as builder  # noqa: E402
import query_search_index as query_engine  # noqa: E402


@contextmanager
def _block_dense_dependencies():
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "numpy" or name == "google" or name.startswith("google."):
            raise AssertionError(f"dense dependency imported during BM25 build: {name}")
        return real_import(name, *args, **kwargs)

    with patch("builtins.__import__", side_effect=guarded_import), patch.object(
            builder, "_resolve_google_key",
            side_effect=AssertionError("credential lookup during BM25 build")):
        yield


class ExternalLinkTests(unittest.TestCase):
    def test_malformed_arxiv_values_cannot_become_partial_identifiers(self):
        with patch.object(builder, "_ZMETA_CACHE", {}):
            for raw in ("N/A", "미제공", "arXiv:2606.126839", "arXiv:2606.12683v0",
                        "https://arxiv.org/abs/2606.12683suffix", "10.48550/arXiv.2606.126839",
                        "https://example.org/arxiv/2606.12683"):
                with self.subTest(raw=raw):
                    self.assertEqual(builder._resolve_external("Same", raw, "N/A"), ("", "", ""))
                    self.assertEqual(builder._resolve_external("Same", "", raw), ("", "", ""))
            doi = "10.48550/arXiv.hep-th/9901001v2"
            self.assertEqual(builder._resolve_external("Same", doi, "N/A"),
                             (doi, "hep-th/9901001v2", f"https://doi.org/{doi}"))

    def test_prefixed_and_linked_arxiv_ids_preserve_versions_over_title_matches(self):
        cases = (
            ("arXiv: 2606.12683v2", "2606.12683v2"),
            ("https://arxiv.org/abs/2606.12683", "2606.12683"),
            ("https://arxiv.org/pdf/2606.12683v2.pdf", "2606.12683v2"),
            ("https://arxiv.org/pdf/hep-th/9901001v3.pdf#page=5", "hep-th/9901001v3"),
        )
        with patch.object(builder, "_ZMETA_CACHE", {"same": {"doi": "10.1234/other"}}):
            for raw, identifier in cases:
                for doi, arxiv in (("", raw), (raw, "")):
                    with self.subTest(doi=doi, arxiv=arxiv):
                        self.assertEqual(builder._resolve_external("Same", doi, arxiv),
                                         ("", identifier, f"https://arxiv.org/abs/{identifier}"))

    def test_wrapped_arxiv_keeps_explicit_doi_and_missing_ids_keep_url_fallback(self):
        url = "https://example.org/article"
        with patch.object(builder, "_ZMETA_CACHE", {"same": {"url": url}}):
            self.assertEqual(
                builder._resolve_external("Same", "10.1234/paper", "arXiv:2606.12683v2"),
                ("10.1234/paper", "2606.12683v2", "https://doi.org/10.1234/paper"))
            self.assertEqual(builder._resolve_external("Same", "", ""), ("", "", url))

    def test_explicit_arxiv_blocks_unrelated_title_match(self):
        for cached in ("10.1007/s11023-007-9079-x", "10.48550/arXiv.2606.12684"):
            with self.subTest(cached=cached), patch.object(
                    builder, "_ZMETA_CACHE", {"same": {"doi": cached}}):
                for identifier in ("2606.12683", "2606.12683v2", "hep-th/9901001"):
                    self.assertEqual(builder._resolve_external("Same", "", identifier),
                                     ("", identifier, f"https://arxiv.org/abs/{identifier}"))

    def test_exact_arxiv_doi_explicit_doi_and_cache_fallback(self):
        cached = "10.48550/arXiv.2606.12683"
        explicit = "10.1234/article"
        with patch.object(builder, "_ZMETA_CACHE", {"same": {"doi": cached}}):
            self.assertEqual(builder._resolve_external("Same", "", "2606.12683"),
                             (cached, "2606.12683", f"https://doi.org/{cached}"))
            self.assertEqual(builder._resolve_external("Same", explicit, "2606.12683"),
                             (explicit, "2606.12683", f"https://doi.org/{explicit}"))
        with patch.object(builder, "_ZMETA_CACHE", {"same": {"doi": explicit}}):
            self.assertEqual(builder._resolve_external("Same", "N/A", ""),
                             (explicit, "", f"https://doi.org/{explicit}"))


class BuildSearchIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.docs = self.root / "docs"
        self.topic_dir = self.docs / "demo"
        self.papers = self.docs / "papers"
        self.paper_dir = self.papers / "alpha-paper"
        self.topic_dir.mkdir(parents=True)
        (self.paper_dir / "figures").mkdir(parents=True)
        (self.paper_dir / "figures" / "fig1.png").write_bytes(b"not-an-image")

        review = """# Alpha Catalyst Discovery

> **저자**: Ada Example, Bob Example | **날짜**: 2024-01-02

## How
The alpha catalyst method uses a graph search to identify stable reaction pathways efficiently.

## Achievement
Alpha catalyst retrieval improves the measured reaction yield over the baseline experiment.
"""
        (self.paper_dir / "review.md").write_text(review, encoding="utf-8")
        (self.paper_dir / "text.md").write_text(
            "Figure 1: SOURCE-CAPTION-SECRET from the licensed paper body.\n"
            "SOURCE-TEXT-SECRET method proposes an algorithm model trained on a "
            "dataset and reports experiment accuracy of 91.7 percent.",
            encoding="utf-8",
        )
        (self.paper_dir / "notes.md").write_text(
            "COLOCATED-NOTE-SECRET is a private hypothesis that must remain local.",
            encoding="utf-8",
        )
        notes_dir = self.docs / "notes" / "demo"
        notes_dir.mkdir(parents=True)
        (notes_dir / "private.md").write_text(
            "# Private idea\n\nDOCS-NOTE-SECRET is another private research hypothesis.",
            encoding="utf-8",
        )
        self.papers_index = self.papers / "_papers_index.json"
        self.papers_index.write_text(json.dumps([{
            "slug": "alpha-paper",
            "title": "Alpha Catalyst Discovery",
            "date": "2024",
            "primary_topic": "demo",
            "classifications": {
                "demo": {"primary_category": "Catalysis"},
            },
        }]), encoding="utf-8")

        self.topic_lookup = Mock(side_effect=lambda topic: self.docs / topic)
        self.patchers = [
            patch.object(builder, "DOCS_DIR", self.docs),
            patch.object(builder, "PAPERS_DIR", self.papers),

            patch.object(builder, "get_topic_dir", self.topic_lookup),
            patch.object(builder, "get_papers_index_path",
                         return_value=self.papers_index),
            patch.object(builder, "_ZMETA_CACHE", {}),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.tmp.cleanup()

    def test_arxiv_fallback_is_limited_to_the_review_header(self):
        review = self.paper_dir / "review.md"
        for link, expected in (
                ("", ""),
                ("https://arxiv.org/abs/2606.12683v2", "2606.12683v2"),
                ("http://arxiv.org/pdf/hep-th/9901001v3.pdf#page=5", "hep-th/9901001v3"),
                ("https://arxiv.org/abs/2606.126839", "")):
            with self.subTest(link=link):
                review.write_text(
                    '---\narxiv: "N/A"\n---\n# Alpha\n'
                    f'> [원문]({link})\n\n## Essence\n'
                    'See [related](https://arxiv.org/abs/2501.00001).\n\n'
                    '## Related Papers\n> **DOI**: 10.1234/unrelated\n',
                    encoding="utf-8")
                record = builder.parse_review(review, "alpha-paper")
                self.assertEqual(record["arxiv"], expected)
                self.assertEqual(record["doi"], "")

    def test_related_paper_arxiv_link_is_not_a_source_without_frontmatter(self):
        review = self.paper_dir / "review.md"
        review.write_text("# Alpha\n\n## How\n[Other](https://arxiv.org/abs/2501.00001)\n",
                          encoding="utf-8")
        self.assertEqual(builder.parse_review(review, "alpha-paper")["arxiv"], "")

    def test_standalone_review_caption_replaces_only_matching_image_labels(self):
        examples = (
            ("fig1.webp", "Figure 1", "Figure 1. 한국어 내용"),
            ("table1.webp", "Table 1", "Table 1. 모델별 지표"),
            ("fig2.webp", "", "Fig. 2: 정확도 비교"),
            ("table3.webp", "", "표 3. 연도별 결과"),
            ("fig4.png", "그림 4", "Fig. 4. 오차 범위"),
            ("fig5.webp", "Fig. 5", "그림 5. 추세"),
            ("table6.webp", "표 6", "Table 6. 조건별 차이"),
            ("table1.png", "Table I", "Table I. 행성별 공전 주기"),
            ("table2.png", "Table II", "Table II. 관측 변수"),
            ("table3.png", "Table III", "Table III. 오차 비교"),
            ("review-chart.webp", "기사 수치로 재구성", "기사 수치로 재구성. 참여 규모"),
        )
        blocks = []
        for name, alt, caption in examples:
            (self.paper_dir / "figures" / name).touch()
            blocks.append(f"![{alt}](figures/{name})\n\n*{caption}*")
        for include_source in (False, True):
            items = builder.extract_figures(
                "\n\n".join(blocks), "alpha-paper", include_source_text=include_source)
            captions = {Path(item["url"]).name: item["caption"] for item in items}
            for name, _, expected in examples:
                self.assertEqual(captions[name], expected)
            if not include_source:
                self.assertNotIn("SOURCE-CAPTION-SECRET", str(items))

    def test_ambiguous_captions_preserve_alt_and_source_fallbacks(self):
        image = "![Figure 1](figures/fig1.png)"
        for markdown in (
            image + "\n*Figure 10. 다른 번호*",
            image + "\n*Table 1. 다른 종류*",
            image + "\n*Figure 1, 2. 묶음*",
            image + "\n*Figure 1. 한 그림, Figure 2. 다른 그림*",
            "![Figure 2](figures/fig2.png) " + image + "\n*Figure 1. 묶음*",
            "![Figure 2](figures/fig2.png)\n" + image + "\n*Figure 1. 묶음*",
            image + " ![Figure 2](figures/fig2.png)\n*Figure 1. 묶음*",
            "본문 " + image + "\n*Figure 1. 문단*",
            image + "\n본문\n*Figure 1. 다른 문단*",
            image + "\n*Figure 1. 문장* 뒤에 이어지는 본문",
            image + "\n**Figure 1. 굵은 글씨**",
            image + "\n*노트: Figure 1. 메모*",
        ):
            with self.subTest(markdown=markdown):
                self.assertEqual(builder.extract_figures(markdown, "alpha-paper")[0]["caption"],
                                 "Figure 1")
        descriptive = "![원래 설명](figures/fig1.png)\n*Figure 1. 추가 설명*"
        self.assertEqual(builder.extract_figures(descriptive, "alpha-paper")[0]["caption"],
                         "원래 설명")
        roman = "![Table I](figures/fig1.png)\n*Table II. 다른 번호*"
        self.assertEqual(builder.extract_figures(roman, "alpha-paper")[0]["caption"], "Table I")
        empty = "![](figures/fig1.png)\n*Figure 2. 다른 번호*"
        self.assertIn("SOURCE-CAPTION-SECRET",
                      builder.extract_figures(empty, "alpha-paper")[0]["caption"])
        self.assertEqual(builder.extract_figures(
            empty, "alpha-paper", include_source_text=False)[0]["caption"], "Figure 1")

    def test_numbered_figure_keeps_linked_format_and_distinct_sizes(self):
        from PIL import Image
        directory = self.paper_dir / "figures"
        for n in (1, 2, 3, 4):
            Image.new("RGB", (64, 32)).save(directory / f"fig{n}.png")
            Image.new("RGB", (64, 48 if n == 4 else 32)).save(directory / f"fig{n}.webp")
        Image.new("RGB", (64, 32), "white").save(directory / "fig5.png")
        Image.new("RGB", (64, 32), "black").save(directory / "fig5.webp")
        items = builder.extract_figures(
            "![A](figures/fig1.png)\n![B](figures/fig2.webp)\n", "alpha-paper",
            include_source_text=False)
        self.assertEqual([Path(f["url"]).name for f in items],
                         ["fig1.png", "fig2.webp", "fig3.webp", "fig4.png", "fig4.webp",
                          "fig5.png", "fig5.webp"])
        self.assertEqual([f["caption"] for f in items[:2]], ["A", "B"])

    def _snapshot(self):
        return {
            path.relative_to(self.root).as_posix(): path.read_bytes()
            for path in self.root.rglob("*")
            if path.is_file()
        }

    def test_local_sparse_freshness_uses_the_build_source_options(self):
        import prepare_deploy

        (self.docs / ".assetsignore").write_text("demo/\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True), _block_dense_dependencies():
            built = builder.build_index(
                "demo", "gemini-embedding-001", None, False, mode="bm25")
        self.assertTrue(built["source_options"]["include_text"])
        with (
            patch.object(prepare_deploy, "DOCS_DIR", self.docs),
            patch.object(prepare_deploy, "PAPERS_DIR", self.papers),
        ):
            self.assertTrue(prepare_deploy._search_index_freshness("demo")["fresh"])
            with (self.paper_dir / "text.md").open("a") as handle:
                handle.write("\nNew source evidence.")
            self.assertFalse(prepare_deploy._search_index_freshness("demo")["fresh"])

    def test_local_explicit_notes_exclusion_preserves_private_source_policy(self):
        (self.docs / ".assetsignore").write_text("demo/\n", encoding="utf-8")
        with _block_dense_dependencies():
            built = builder._run_search_index(
                "demo", mode="bm25", include_text="no", include_personal_notes="no")
        payload = json.dumps(built)
        self.assertNotIn("COLOCATED-NOTE-SECRET", payload)
        self.assertNotIn("DOCS-NOTE-SECRET", payload)
        self.assertEqual(built["source_options"],
                         {"include_text": False, "include_personal_notes": False})
        self.assertEqual(set(built["papers"]), {"alpha-paper"})
        fingerprint = built["source_fingerprint"]
        (self.paper_dir / "notes.md").write_text("Changed private note.", encoding="utf-8")
        with _block_dense_dependencies():
            rebuilt = builder._run_search_index(
                "demo", mode="bm25", include_text="no", include_personal_notes="no")
        self.assertEqual(rebuilt["source_fingerprint"], fingerprint)

    def test_public_explicit_notes_inclusion_fails_before_publication(self):
        before = self._snapshot()
        with _block_dense_dependencies(), self.assertRaisesRegex(ValueError, "public topic"):
            builder._run_search_index("demo", mode="bm25", include_personal_notes="yes")
        self.assertEqual(self._snapshot(), before)

    def test_public_nd_paper_is_searchable_only_by_title(self):
        rows = json.loads(self.papers_index.read_text())
        rows[0]["license"] = "CC BY-NC-ND 4.0"
        self.papers_index.write_text(json.dumps(rows))
        with _block_dense_dependencies(), patch.dict(os.environ, {"PC_ND_POLICY": "suppress"}):
            built = builder._run_search_index("demo", mode="bm25")
        self.assertEqual(built["papers"]["alpha-paper"]["figures"], [])
        self.assertEqual([c["text"] for c in built["chunks"]], ["Alpha Catalyst Discovery"])

    def test_invalid_notes_policy_is_rejected_before_filesystem_access(self):
        self.topic_lookup.reset_mock()
        with self.assertRaisesRegex(ValueError, "include_personal_notes"):
            builder._run_search_index("demo", include_personal_notes="maybe")
        self.topic_lookup.assert_not_called()

    def test_sparse_builder_to_query_is_keyless_and_has_real_no_match(self):
        binary_path = self.topic_dir / builder.EMB_BIN_NAME
        cache_path = self.topic_dir / builder.EMBED_CACHE_NAME
        binary_path.write_bytes(b"prior-dense-binary")
        cache_path.write_bytes(b"prior-dense-cache")

        with patch.dict(os.environ, {}, clear=True), patch.object(
                builder, "load_embedding_cache",
                side_effect=AssertionError("BM25 loaded embedding cache")), patch.object(
                builder, "save_embedding_cache",
                side_effect=AssertionError("BM25 saved embedding cache")), _block_dense_dependencies():
            built = builder._run_search_index(
                "demo", mode="bm25", include_text="no")
            with patch.object(
                    query_engine, "_embed_query",
                    side_effect=AssertionError("BM25 queried an embedding provider")):
                match = query_engine.query_search_index(
                    "demo", "alpha catalyst", mode="bm25", docs_dir=self.docs)
                no_match = query_engine.query_search_index(
                    "demo", "zzznomatchtoken", mode="bm25", docs_dir=self.docs)

        index = json.loads(
            (self.topic_dir / "_search_index.json").read_text(encoding="utf-8"))
        self.assertEqual(built, index)
        self.assertEqual(index["retrieval_mode"], "bm25")
        self.assertIsNone(index["model"])
        self.assertEqual(index["dim"], 0)
        self.assertIsNone(index["quant"])
        self.assertEqual(index["count"], len(index["chunks"]))
        self.assertNotIn("emb_file", index)
        for chunk in index["chunks"]:
            self.assertNotIn("emb", chunk)
            self.assertEqual(
                chunk["text_sha"],
                hashlib.sha256(chunk["text"].encode("utf-8")).hexdigest(),
            )
        self.assertEqual(match["results"][0]["slug"], "alpha-paper")
        self.assertEqual(no_match["results"], [])
        self.assertEqual(binary_path.read_bytes(), b"prior-dense-binary")
        self.assertEqual(cache_path.read_bytes(), b"prior-dense-cache")

    def test_public_sparse_index_excludes_source_text_and_personal_notes(self):
        with _block_dense_dependencies():
            builder._run_search_index("demo", mode="bm25")

        payload = (self.topic_dir / "_search_index.json").read_text(encoding="utf-8")
        for secret in (
                "SOURCE-CAPTION-SECRET", "SOURCE-TEXT-SECRET",
                "COLOCATED-NOTE-SECRET", "DOCS-NOTE-SECRET"):
            self.assertNotIn(secret, payload)
        self.assertNotIn("_note_private", json.loads(payload)["papers"])

        before = self._snapshot()
        with self.assertRaises(SystemExit) as raised:
            builder._run_search_index(
                "demo", mode="bm25", include_text="yes")
        self.assertEqual(raised.exception.code, 4)
        self.assertEqual(self._snapshot(), before)

    def test_local_sparse_index_keeps_local_source_and_notes(self):
        (self.docs / ".assetsignore").write_text("demo/\n", encoding="utf-8")
        with _block_dense_dependencies():
            builder._run_search_index("demo", mode="bm25")
        payload = (self.topic_dir / "_search_index.json").read_text(encoding="utf-8")
        self.assertIn("SOURCE-TEXT-SECRET", payload)
        self.assertIn("COLOCATED-NOTE-SECRET", payload)
        self.assertIn("DOCS-NOTE-SECRET", payload)

    def test_dry_run_is_read_only_for_both_modes(self):
        (self.topic_dir / "_search_index.json").write_bytes(b"existing-json")
        (self.topic_dir / builder.EMB_BIN_NAME).write_bytes(b"existing-binary")
        (self.topic_dir / builder.EMBED_CACHE_NAME).write_bytes(b"existing-cache")
        expected = self._snapshot()

        for mode in ("hybrid", "bm25"):
            with self.subTest(mode=mode), patch.dict(
                    os.environ, {}, clear=True), _block_dense_dependencies():
                plan = builder._run_search_index(
                    "demo", mode=mode, dry_run=True, include_text="no")
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["retrieval_mode"], mode)
            self.assertEqual(self._snapshot(), expected)

    def test_default_mode_remains_hybrid_with_mocked_embeddings(self):
        fake_google = types.ModuleType("google")
        fake_genai = types.ModuleType("google.genai")
        client = object()
        fake_genai.Client = Mock(return_value=client)
        fake_google.genai = fake_genai

        def fake_embed(actual_client, texts, model):
            self.assertIs(actual_client, client)
            self.assertEqual(model, "gemini-embedding-001")
            return [[1.0] + [0.0] * 767 for _ in texts]

        with patch.dict(
                sys.modules,
                {"google": fake_google, "google.genai": fake_genai}), patch.dict(
                os.environ, {"GOOGLE_API_KEY": "test-only"}, clear=True), patch.object(
                builder, "embed_batch", side_effect=fake_embed), patch.object(
                builder, "_resolve_google_key",
                return_value="test-only"):
            built = builder._run_search_index("demo", include_text="no")

        self.assertEqual(built["retrieval_mode"], "hybrid")
        self.assertEqual(built["model"], "gemini-embedding-001")
        self.assertEqual(built["dim"], 768)
        self.assertEqual(built["quant"], "int8-l2norm")
        self.assertEqual(built["emb_file"], builder.EMB_BIN_NAME)
        self.assertEqual(
            (self.topic_dir / builder.EMB_BIN_NAME).stat().st_size,
            built["count"] * built["dim"],
        )
        cache = json.loads(
            (self.topic_dir / builder.EMBED_CACHE_NAME).read_text(encoding="utf-8"))
        self.assertEqual((cache["model"], cache["dim"]),
                         ("gemini-embedding-001", 768))

    def test_unsupported_mode_is_rejected_before_filesystem_access(self):
        self.topic_lookup.reset_mock()
        with self.assertRaisesRegex(ValueError, "mode must be one of"):
            builder._run_search_index("demo", mode="semantic")
        self.topic_lookup.assert_not_called()

    def test_public_api_passes_mode_to_builder(self):
        with patch.object(
                builder, "_run_search_index", return_value={"ok": True}) as run:
            self.assertEqual(
                public_api.build_search_index("demo", mode="bm25"),
                {"ok": True},
            )
            run.assert_called_once_with(
                topic="demo", mode="bm25", model="gemini-embedding-001",
                limit=None, dry_run=False, include_text="auto")


if __name__ == "__main__":
    unittest.main()
