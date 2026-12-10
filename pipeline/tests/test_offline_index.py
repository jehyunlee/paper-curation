"""Offline Deep Research index: local embeddings, derived index, query proxy.

No Ollama process is contacted: the embedder is injected or patched.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

PIPELINE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE_DIR))

import build_offline_index as offline  # noqa: E402
import serve_local  # noqa: E402
from lib import local_embed, local_llm  # noqa: E402


class LocalEmbedTests(unittest.TestCase):
    def test_truncates_to_leading_dimensions_and_renormalises(self):
        vec = [3.0, 4.0] + [100.0] * 10
        out = local_embed.truncate_normalize(vec, dim=2)
        self.assertEqual(out, [0.6, 0.8])

    def test_rejects_short_zero_and_non_finite_vectors(self):
        for bad in ([1.0], [0.0, 0.0], [math.nan, 1.0]):
            with self.assertRaises(local_embed.LocalEmbedError):
                local_embed.truncate_normalize(bad, dim=2)

    def test_query_carries_instruction_documents_do_not(self):
        q = local_embed.query_text("인용 지표")
        self.assertTrue(q.startswith("Instruct: "))
        self.assertTrue(q.endswith("\nQuery: 인용 지표"))

    def test_only_loopback_ollama_is_allowed(self):
        with patch.dict(os.environ, {"OLLAMA_URL": "http://example.test:11434"}):
            with self.assertRaises(local_embed.LocalEmbedError):
                local_embed.ollama_url()

    def test_model_availability_requires_a_reachable_ollama_with_the_model(self):
        class Resp:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(self.body).encode()
        pulled = {"models": [{"name": "other:1b"}, {"name": local_embed.LOCAL_EMBED_MODEL}]}
        cases = ((Resp(pulled), True), (Resp({"models": [{"name": "other:1b"}]}), False),
                 (Resp([]), False), (urllib.error.URLError("refused"), False))
        for response, expected in cases:
            with self.subTest(expected=expected), \
                 patch.object(local_embed, "urlopen",
                              side_effect=response if isinstance(response, Exception) else None,
                              return_value=response):
                self.assertIs(local_embed.local_model_available(), expected)

    def test_batch_size_mismatch_is_rejected(self):
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"embeddings": [[1.0] * 768]}).encode()
        with patch.object(local_embed, "urlopen", return_value=Resp()):
            with self.assertRaises(local_embed.LocalEmbedError):
                local_embed.embed_texts(["a", "b"])


def _fake_embedder(calls):
    def embed(texts, *, model):
        calls.append(list(texts))
        out = []
        for t in texts:
            vec = [0.0] * local_embed.LOCAL_EMBED_DIM
            vec[len(t) % local_embed.LOCAL_EMBED_DIM] = 1.0
            out.append(vec)
        return out
    return embed


class BuildOfflineIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.docs = self.tmp / "docs"
        self.cache = self.tmp / "cache.sqlite"
        (self.docs / "t").mkdir(parents=True)
        self.source = {
            "retrieval_mode": "bm25", "model": None, "dim": 0, "quant": None, "count": 3,
            "source_fingerprint": "fp",
            "papers": {"p": {"title": "P"}},
            "chunks": [
                {"slug": "p", "section": "Essence", "text": "alpha", "text_sha": "x"},
                {"slug": "p", "section": "How", "text": "beta text", "text_sha": "y"},
                {"slug": "p", "section": "Again", "text": "alpha", "text_sha": "z"},
            ],
        }
        (self.docs / "t" / "_search_index.json").write_text(json.dumps(self.source), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build(self, calls):
        return offline.build_offline_index("t", docs_dir=self.docs, cache_path=self.cache,
                                           embed=_fake_embedder(calls), model="m")

    def test_writes_hybrid_index_aligned_with_source_chunks(self):
        calls = []
        out = self._build(calls)
        written = json.loads((self.docs / "t" / offline.OFFLINE_NAME).read_text(encoding="utf-8"))
        blob = (self.docs / "t" / offline.OFFLINE_BIN).read_bytes()
        dim = local_embed.LOCAL_EMBED_DIM
        self.assertEqual(written, out)
        self.assertEqual((written["retrieval_mode"], written["model"], written["dim"], written["quant"]),
                         ("hybrid", "m", dim, "int8-l2norm"))
        self.assertEqual(written["emb_file"], offline.OFFLINE_BIN)
        self.assertEqual([c["text"] for c in written["chunks"]], ["alpha", "beta text", "alpha"])
        self.assertEqual(written["source_fingerprint"], "fp")
        self.assertEqual(len(blob), dim * 3)
        # Duplicate texts are embedded once and share the same vector bytes.
        self.assertEqual(sorted(len(b) for b in calls), [2])
        self.assertEqual(blob[:dim], blob[2 * dim:])
        self.assertNotEqual(blob[:dim], blob[dim:2 * dim])

    def test_rebuild_is_served_from_the_shared_cache(self):
        self._build([])
        (self.docs / "t" / offline.OFFLINE_NAME).unlink()
        calls = []
        self._build(calls)
        self.assertEqual(calls, [])
        self.assertTrue((self.docs / "t" / offline.OFFLINE_NAME).is_file())

    def test_index_built_from_the_current_source_is_not_rewritten(self):
        first = self._build([])
        path = self.docs / "t" / offline.OFFLINE_NAME
        before = path.read_bytes()
        os.utime(path, (1, 1))
        calls = []
        self.assertEqual(self._build(calls), first)
        self.assertEqual(calls, [])
        self.assertEqual((path.read_bytes(), path.stat().st_mtime), (before, 1))

    def test_source_rewritten_during_the_build_restarts_from_the_new_source(self):
        # A review refresh can publish a newer index while a long --all run
        # is still embedding the old snapshot; the old one must not win.
        source_path = self.docs / "t" / "_search_index.json"
        newer = json.loads(json.dumps(self.source))
        newer["chunks"].append({"slug": "p", "section": "New", "text": "gamma!", "text_sha": "w"})
        calls = []
        embed = _fake_embedder(calls)

        def embed_while_publishing(texts, *, model):
            if not calls:
                source_path.write_text(json.dumps(newer), encoding="utf-8")
            return embed(texts, model=model)
        out = offline.build_offline_index("t", docs_dir=self.docs, cache_path=self.cache,
                                          embed=embed_while_publishing, model="m")
        self.assertEqual([c["text"] for c in out["chunks"]], ["alpha", "beta text", "alpha", "gamma!"])
        self.assertEqual(calls, [["alpha", "beta text"], ["gamma!"]])
        written = json.loads((self.docs / "t" / offline.OFFLINE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(written["count"], 4)

    def _refresh(self, calls, *, available):
        return offline.refresh_offline_index("t", docs_dir=self.docs, cache_path=self.cache,
                                             embed=_fake_embedder(calls), model="m",
                                             available=lambda: available)

    def _opt_in(self):
        (self.docs / "_cross").mkdir()
        (self.docs / "_cross" / offline.OFFLINE_NAME).write_text("{}", encoding="utf-8")

    def test_refresh_never_starts_offline_mode_on_a_machine_without_it(self):
        # Even with the model pulled, a first build is an explicit --all run.
        calls = []
        self.assertEqual(self._refresh(calls, available=True), "skipped")
        self.assertEqual(calls, [])
        self.assertFalse((self.docs / "t" / offline.OFFLINE_NAME).exists())

    def test_refresh_embeds_only_new_chunks_of_an_existing_index(self):
        self._build([])
        self.source["chunks"].append({"slug": "p", "section": "New", "text": "gamma!", "text_sha": "w"})
        (self.docs / "t" / "_search_index.json").write_text(json.dumps(self.source), encoding="utf-8")
        calls = []
        self.assertEqual(self._refresh(calls, available=True), "built")
        self.assertEqual(calls, [["gamma!"]])
        written = json.loads((self.docs / "t" / offline.OFFLINE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(written["count"], 4)

    def test_refresh_creates_a_new_topic_index_once_the_machine_uses_offline_mode(self):
        self._opt_in()
        self.assertEqual(self._refresh([], available=True), "built")
        self.assertTrue((self.docs / "t" / offline.OFFLINE_NAME).is_file())

    def test_unreachable_model_skips_a_topic_that_falls_back_to_the_published_index(self):
        self._opt_in()
        calls = []
        self.assertEqual(self._refresh(calls, available=False), "skipped")
        self.assertEqual(calls, [])

    def test_unreachable_model_fails_rather_than_leave_an_existing_index_stale(self):
        self._build([])
        with self.assertRaises(SystemExit) as raised:
            self._refresh([], available=False)
        self.assertIn("Ollama", str(raised.exception))

    def test_new_chunk_embeds_only_the_new_text(self):
        self._build([])
        self.source["chunks"].append({"slug": "p", "section": "New", "text": "gamma!", "text_sha": "w"})
        (self.docs / "t" / "_search_index.json").write_text(json.dumps(self.source), encoding="utf-8")
        calls = []
        self._build(calls)
        self.assertEqual(calls, [["gamma!"]])

    def test_missing_source_index_fails_loudly(self):
        with self.assertRaises(SystemExit):
            offline.build_offline_index("absent", docs_dir=self.docs, cache_path=self.cache,
                                        embed=_fake_embedder([]), model="m")

    def test_wrong_dimension_aborts_without_writing(self):
        def bad(texts, *, model):
            return [[1.0] * 3 for _ in texts]
        with self.assertRaises(SystemExit):
            offline.build_offline_index("t", docs_dir=self.docs, cache_path=self.cache, embed=bad, model="m")
        self.assertFalse((self.docs / "t" / offline.OFFLINE_NAME).exists())

    def test_all_topics_embeds_cross_first(self):
        for name in ("a", "_cross"):
            (self.docs / name).mkdir()
            (self.docs / name / "_search_index.json").write_text("{}", encoding="utf-8")
        self.assertEqual(offline._all_topics(self.docs)[0], "_cross")


class _ServeLocalCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        handler = partial(serve_local.LocalHandler, directory=str(cls.tmp))
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)


class HealthRouteTests(_ServeLocalCase):
    def _health(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health", timeout=10) as resp:
            return json.loads(resp.read())

    def test_reports_the_local_query_model_only_while_it_answers(self):
        for available, expected in ((True, local_embed.LOCAL_EMBED_MODEL), (False, None)):
            with self.subTest(available=available), \
                 patch.object(serve_local, "local_model_available", return_value=available):
                self.assertEqual(self._health()["offline_embed_model"], expected)

    def test_code_version_tracks_the_loaded_repo_sources(self):
        version = self._health()["code_version"]
        self.assertRegex(version, r"^[0-9a-f]{16}$")
        serve_local.code_version.cache_clear()
        self.addCleanup(serve_local.code_version.cache_clear)
        self.assertEqual(serve_local.code_version(), version)
        source = Path(serve_local.__file__).read_bytes()
        with patch.object(Path, "read_bytes", lambda path: (source + b"# edited") if path.name == "serve_local.py"
                          else open(path, "rb").read()):
            serve_local.code_version.cache_clear()
            self.assertNotEqual(serve_local.code_version(), version)


class EmbedRouteTests(_ServeLocalCase):
    def _post(self, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/embed", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_local_model_request_uses_ollama_and_no_google_key(self):
        with patch.object(serve_local, "local_embed_query", return_value=[1.0, 0.0]) as local, \
             patch.object(serve_local, "resolve_google_key") as google:
            status, body = self._post({"text": "질문", "model": local_embed.LOCAL_EMBED_MODEL})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"embedding": [1.0, 0.0], "model": local_embed.LOCAL_EMBED_MODEL, "dim": 2})
        local.assert_called_once_with("질문")
        google.assert_not_called()

    def test_local_failure_is_a_502_not_a_proxy_outage(self):
        with patch.object(serve_local, "local_embed_query",
                          side_effect=local_embed.LocalEmbedError("down")):
            status, body = self._post({"text": "q", "model": local_embed.LOCAL_EMBED_MODEL})
        self.assertEqual(status, 502)
        self.assertIn("Ollama", body["error"])

    def test_other_models_keep_the_gemini_path(self):
        with patch.object(serve_local, "local_embed_query") as local, \
             patch.object(serve_local, "resolve_google_key", return_value=""):
            status, _ = self._post({"text": "q", "model": "gemini-embedding-001"})
        self.assertEqual(status, 503)
        local.assert_not_called()


class _FakeUpstream:
    def __init__(self, chunks, content_type="text/event-stream"):
        self.chunks = list(chunks)
        self.headers = {"Content-Type": content_type}
        self.closed = False

    def read1(self, _n):
        return self.chunks.pop(0) if self.chunks else b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False


class LocalLLMClientTests(unittest.TestCase):
    def setUp(self):
        local_llm._keychain_cache = ""
        self.addCleanup(setattr, local_llm, "_keychain_cache", "")

    def test_keychain_read_is_cached_and_a_401_clears_it(self):
        with patch.dict(os.environ, {"OMLX_API_KEY": ""}), \
             patch.object(local_llm, "os_keyring_secret", return_value="k1") as chain:
            local_llm.api_key()
            local_llm.api_key()
            self.assertEqual(chain.call_count, 1)
            unauthorized = urllib.error.HTTPError("u", 401, "x", {}, None)
            with patch.object(local_llm._OPENER, "open", side_effect=unauthorized):
                with self.assertRaises(urllib.error.HTTPError):
                    local_llm.open_chat("s", "u", 1, False)
            local_llm.api_key()
            self.assertEqual(chain.call_count, 2)

    def test_request_fixes_model_disables_thinking_and_sends_key(self):
        with patch.dict(os.environ, {"OMLX_API_KEY": "k-test"}):
            req = local_llm.chat_request("sys", "user", 512, True)
        body = json.loads(req.data)
        self.assertEqual(req.full_url, "http://127.0.0.1:8001/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer k-test")
        self.assertEqual(body["model"], local_llm.LOCAL_LLM_MODEL)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(body["messages"], [{"role": "system", "content": "sys"},
                                            {"role": "user", "content": "user"}])
        self.assertEqual((body["max_tokens"], body["stream"]), (512, True))
        self.assertNotIn("thinking_budget", body)

    def test_thinking_budget_turns_thinking_on_and_extends_the_cap(self):
        # oMLX closes the reasoning after thinking_budget tokens; the visible
        # answer keeps its own max_tokens on top.
        with patch.dict(os.environ, {"OMLX_API_KEY": "k-test"}):
            body = json.loads(local_llm.chat_request("sys", "user", 512, True, thinking_budget=2048).data)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": True})
        self.assertEqual((body["thinking_budget"], body["max_tokens"]), (2048, 512 + 2048))

    def test_thinking_is_refused_with_a_json_schema(self):
        # oMLX's grammar suppresses reasoning, so the combination would bill
        # nothing and silently answer without thinking.
        with patch.dict(os.environ, {"OMLX_API_KEY": "k-test"}), self.assertRaises(ValueError):
            local_llm.chat_request("sys", "user", 512, False, {"type": "object"}, thinking_budget=64)

    def test_key_falls_back_to_the_omlx_keychain_item(self):
        with patch.dict(os.environ, {"OMLX_API_KEY": ""}), \
             patch.object(local_llm, "os_keyring_secret", return_value="k-chain") as chain:
            self.assertEqual(local_llm.api_key(), "k-chain")
        self.assertEqual(chain.call_args.args[0], "omlx-local")

    def test_missing_key_is_a_local_llm_error(self):
        with patch.dict(os.environ, {"OMLX_API_KEY": ""}), \
             patch.object(local_llm, "os_keyring_secret", return_value=""):
            with self.assertRaises(local_llm.LocalLLMError):
                local_llm.api_key()

    def test_only_loopback_omlx_is_allowed(self):
        with patch.dict(os.environ, {"OMLX_URL": "http://example.test:8001"}):
            with self.assertRaises(local_llm.LocalLLMError):
                local_llm.omlx_url()

    def test_model_info_reads_the_served_context_window(self):
        listing = {"data": [{"id": "other", "max_model_len": 1},
                            {"id": local_llm.LOCAL_LLM_MODEL, "max_model_len": 32768}]}
        upstream = _FakeUpstream([])
        upstream.read = lambda: json.dumps(listing).encode()
        with patch.dict(os.environ, {"OMLX_API_KEY": "k"}), \
             patch.object(local_llm._OPENER, "open", return_value=upstream):
            self.assertEqual(local_llm.model_info(),
                             {"model": local_llm.LOCAL_LLM_MODEL, "context_window": 32768})

    def test_model_info_requires_the_configured_model(self):
        upstream = _FakeUpstream([])
        upstream.read = lambda: b'{"data": [{"id": "other", "max_model_len": 4096}]}'
        with patch.dict(os.environ, {"OMLX_API_KEY": "k"}), \
             patch.object(local_llm._OPENER, "open", return_value=upstream):
            with self.assertRaises(local_llm.LocalLLMError):
                local_llm.model_info()


class LocalLLMRouteTests(_ServeLocalCase):
    def _call(self, method, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/local-llm", data=data,
                                     headers={"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type"), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type"), e.read()

    def test_get_reports_model_and_window(self):
        with patch.object(local_llm, "model_info", return_value={"model": "m", "context_window": 8}):
            status, _, body = self._call("GET")
        self.assertEqual((status, json.loads(body)), (200, {"model": "m", "context_window": 8}))

    def test_get_is_503_when_omlx_is_unavailable(self):
        with patch.object(local_llm, "model_info", side_effect=local_llm.LocalLLMError("down")):
            status, _, _ = self._call("GET")
        self.assertEqual(status, 503)

    def test_post_relays_the_stream_unchanged(self):
        chunks = [b'data: {"choices":[{"delta":{"content":"\xec\x95\x88"}}]}\n\n', b"data: [DONE]\n\n"]
        upstream = _FakeUpstream(chunks)
        with patch.object(local_llm, "open_chat", return_value=upstream) as opened:
            status, ctype, body = self._call("POST", {"system": "s", "user": "u", "max_tokens": 64, "stream": True,
                                                      "thinking_budget": 4096})
        self.assertEqual((status, ctype), (200, "text/event-stream"))
        self.assertEqual(body, b"".join(chunks))
        opened.assert_called_once_with("s", "u", 64, True, thinking_budget=4096)
        self.assertTrue(upstream.closed)

    def test_post_relays_omlx_errors_with_status(self):
        error = urllib.error.HTTPError("u", 400, "Bad", {"Content-Type": "application/json"},
                                       __import__("io").BytesIO(b'{"error":{"message":"Prompt is too long: 5 tokens > 4 maximum"}}'))
        with patch.object(local_llm, "open_chat", side_effect=error):
            status, _, body = self._call("POST", {"system": "s", "user": "u", "max_tokens": 64, "stream": False,
                                                  "thinking_budget": 0})
        self.assertEqual(status, 400)
        self.assertIn(b"5 tokens > 4", body)

    def test_post_is_503_when_omlx_is_unreachable(self):
        with patch.object(local_llm, "open_chat", side_effect=local_llm.LocalLLMError("no key")):
            status, _, body = self._call("POST", {"system": "s", "user": "u", "max_tokens": 64, "stream": False,
                                                  "thinking_budget": 0})
        self.assertEqual(status, 503)
        self.assertIn("oMLX", json.loads(body)["error"])

    def test_post_rejects_malformed_requests_before_calling_omlx(self):
        with patch.object(local_llm, "open_chat") as opened:
            ok = {"system": "s", "user": "u", "max_tokens": 1, "stream": True, "thinking_budget": 0}
            for bad in ({**ok, "system": None},
                        {**ok, "user": " "},
                        {**ok, "max_tokens": True},
                        {**ok, "max_tokens": 0},
                        {**ok, "stream": "yes"},
                        {k: v for k, v in ok.items() if k != "thinking_budget"},
                        {**ok, "thinking_budget": True},
                        {**ok, "thinking_budget": -1}):
                status, _, _ = self._call("POST", bad)
                self.assertEqual(status, 400, bad)
        opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
