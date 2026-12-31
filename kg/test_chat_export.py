"""Private note and audio exports with temporary files and fake Google calls."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from kg import chat_export as export
from kg.serve import create_server
from pipeline import generate_audio as audio


def audio_request(**changes):
    return {"allow_online": True, "transcript": "질문: 예시가 무엇인가요?\n답변: 합성 테스트입니다.",
            "language": "ko", "speakers": 1, "minutes": 3, **changes}


class FakeGoogle:
    def __init__(self, script="합성 테스트의 질문과 답변을 설명합니다.", *, pcm=None, mime=None, tts_reason="STOP"):
        self.script = script
        self.pcm = b"\x00\x00" * 6000 if pcm is None else pcm
        self.mime = mime or "audio/L16;codec=pcm;rate=24000"
        self.tts_reason = tts_reason
        self.calls = []
        self.models = self
        self.closed = False

    def generate_content(self, **request):
        self.calls.append(request)
        if request["model"] == audio.SCRIPT_MODEL:
            return SimpleNamespace(text=self.script, candidates=[SimpleNamespace(finish_reason="STOP")])
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=self.tts_reason, content=SimpleNamespace(parts=[
            SimpleNamespace(inline_data=SimpleNamespace(data=self.pcm, mime_type=self.mime))]))])

    def close(self):
        self.closed = True


class ChatExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.docs = self.root / "docs"
        self.papers = self.docs / "papers"
        self.papers.mkdir(parents=True)
        self.service = export.ChatExportService(self.papers)
        self.resolve_key = export._google_key
        self.key = self.enterContext(patch.object(export, "_google_key", return_value="fixture-google-key"))
        self.usage = self.enterContext(patch.object(audio.usage_log, "_post"))

    def fake_google(self, fake):
        return patch.object(audio.genai, "Client", return_value=fake)

    def test_long_unicode_note_is_private_utf8_and_only_relative_path_is_returned(self):
        markdown = "# 합성 대화\n\n한글과 Unicode 😀 내용.\n" * 10000
        response = self.service.request(export.OBSIDIAN, {"title": "../한글 제목 " * 10, "markdown": markdown})
        self.assertEqual(response.status, 200)
        result = json.loads(response.body)
        self.assertEqual(set(result), {"path", "vault"})
        self.assertEqual(result["vault"], "docs")
        path = self.docs / result["path"]
        self.assertEqual(path.parent, self.docs / "notes/kg")
        self.assertEqual(path.suffix, ".md")
        self.assertLess(len(path.name.encode()), 200)
        self.assertEqual(path.read_text(), markdown)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.key.assert_not_called()

    def test_note_never_overwrites_existing_file_or_follows_file_link(self):
        data = {"title": "same", "markdown": "original"}
        with patch.object(export, "_note_name", return_value="same.md"):
            self.assertEqual(self.service.request(export.OBSIDIAN, data).status, 200)
            path = self.docs / "notes/kg/same.md"
            self.assertEqual(self.service.request(export.OBSIDIAN, {**data, "markdown": "replacement"}).status, 409)
            self.assertEqual(path.read_text(), "original")
            target = self.root / "outside.md"
            target.write_text("outside")
            path.unlink()
            path.symlink_to(target)
            self.assertEqual(self.service.request(export.OBSIDIAN, data).status, 409)
            self.assertEqual(target.read_text(), "outside")

    def test_note_rejects_symlink_directories_and_swapped_docs(self):
        outside = self.root / "outside"
        outside.mkdir()
        notes = self.docs / "notes"
        notes.symlink_to(outside, target_is_directory=True)
        data = {"title": "test", "markdown": "body"}
        self.assertEqual(self.service.request(export.OBSIDIAN, data).status, 503)
        self.assertFalse(list(outside.iterdir()))
        notes.unlink()
        notes.mkdir()
        (notes / "kg").symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.service.request(export.OBSIDIAN, data).status, 503)
        self.assertFalse(list(outside.iterdir()))
        self.docs.rename(self.root / "old-docs")
        self.docs.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.service.request(export.OBSIDIAN, data).status, 409)
        self.assertFalse(list(outside.iterdir()))

    def test_limits_and_invalid_settings_precede_all_side_effects(self):
        with patch.object(export, "_audio") as generate:
            for value in (False, 1, "true", None):
                self.assertEqual(self.service.request(export.AUDIO, audio_request(allow_online=value)).status, 403)
            for changes in ({"language": "de"}, {"language": []}, {"speakers": True}, {"speakers": 3},
                            {"minutes": 4}, {"minutes": "3"}, {"minutes": False}, {"transcript": ""},
                            {"transcript": "bad\ud800"}, {"api_key": "untrusted"}):
                self.assertEqual(self.service.request(export.AUDIO, audio_request(**changes)).status, 400)
            self.assertEqual(self.service.request(export.AUDIO,
                audio_request(transcript="x" * (export.MAX_TRANSCRIPT + 1))).status, 413)
            generate.assert_not_called()
        for data in ({"title": "", "markdown": "body"}, {"title": "t", "markdown": ""},
                     {"title": "t", "markdown": "body", "path": "elsewhere"}, {"title": "t", "markdown": "\x00"}):
            self.assertEqual(self.service.request(export.OBSIDIAN, data).status, 400)
        self.assertEqual(self.service.request(export.OBSIDIAN, {"title": "t" * 161, "markdown": "body"}).status, 413)
        self.assertEqual(self.service.request(export.OBSIDIAN,
            {"title": "t", "markdown": "x" * (export.MAX_MARKDOWN + 1)}).status, 413)
        self.assertFalse((self.docs / "notes").exists())
        self.key.assert_not_called()

    def test_fake_gemini_and_real_mp3_encoder_for_solo_and_two_speakers(self):
        for language, speakers, minutes, script in (
            ("ko", 1, 3, "합성 대화의 핵심을 설명합니다. " * 250),
            ("en", 2, 10, "Expert: A synthetic result.\nReporter: What remains uncertain?\nExpert: The evidence is limited."),
        ):
            fake = FakeGoogle(script)
            with self.fake_google(fake) as client:
                result = self.service.request(export.AUDIO,
                    audio_request(language=language, speakers=speakers, minutes=minutes))
            self.assertEqual(result.status, 200, result.body)
            self.assertEqual(result.headers["Content-Type"], "audio/mpeg")
            self.assertGreater(len(result.body), 100)
            self.assertEqual(result.body[0], 0xff)
            self.assertEqual(result.body[1] & 0xe0, 0xe0)  # MPEG frame sync, encoded by real lameenc.
            self.assertTrue(fake.closed)
            self.assertEqual(fake.calls[0]["model"], audio.SCRIPT_MODEL)
            self.assertEqual(fake.calls[0]["config"].max_output_tokens, 32768)
            self.assertIn(str(minutes), fake.calls[0]["contents"])
            self.assertTrue(all(call["model"] == audio.TTS_MODEL for call in fake.calls[1:]))
            self.assertTrue(all(len(call["contents"]) <= 2200 for call in fake.calls[1:]))
            options = client.call_args.kwargs["http_options"]
            self.assertEqual(options.retry_options.attempts, 1)
            self.assertLessEqual(options.timeout, 90000)
            self.assertTrue(all(call["config"].http_options.retry_options.attempts == 1 for call in fake.calls))
            cfg = fake.calls[1]["config"].speech_config
            if speakers == 2:
                self.assertEqual(len(cfg.multi_speaker_voice_config.speaker_voice_configs), 2)
            else:
                self.assertIsNotNone(cfg.voice_config)
        self.usage.assert_not_called()
        self.assertFalse((self.docs / "notes").exists())

    def test_key_setup_guidance_and_upstream_errors_never_expose_inputs(self):
        with patch.object(export, "_google_key", side_effect=export.ExportError(503, export.KEY_HELP)), \
                patch.object(audio.genai, "Client") as client:
            response = self.service.request(export.AUDIO, audio_request())
        self.assertEqual(response.status, 503)
        self.assertIn("docs/setup-guide.md", json.loads(response.body)["error"])
        self.assertIn("credential:google", json.loads(response.body)["error"])
        client.assert_not_called()
        fake = FakeGoogle()
        fake.generate_content = Mock(side_effect=RuntimeError("fixture-secret-key and private transcript"))
        with self.fake_google(fake):
            response = self.service.request(export.AUDIO, audio_request())
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"fixture-secret", response.body)
        self.assertTrue(fake.closed)
        self.assertEqual(fake.generate_content.call_count, 1)
        self.assertTrue(self.service.audio_lock.acquire(blocking=False))
        self.service.audio_lock.release()

    def test_oversized_script_and_invalid_pcm_do_not_produce_audio(self):
        for fake in (FakeGoogle("x" * (export.MAX_SCRIPT + 1)), FakeGoogle("no speaker labels"),
                     FakeGoogle("Expert: Test.\nReporter: Yes.", pcm=b"odd"),
                     FakeGoogle("Expert: Test.\nReporter: Yes.", mime="audio/mpeg")):
            with self.fake_google(fake):
                response = self.service.request(export.AUDIO, audio_request(speakers=2, language="en"))
            self.assertEqual(response.status, 502)
            self.assertTrue(fake.closed)
        self.usage.assert_not_called()

    def test_truncated_tts_pcm_is_not_exported_as_complete_audio(self):
        import lameenc
        for reason in ("MAX_TOKENS", "SAFETY", "OTHER"):
            fake = FakeGoogle(tts_reason=reason)
            with self.fake_google(fake), patch.object(lameenc, "Encoder") as encode:
                response = self.service.request(export.AUDIO, audio_request())
            self.assertEqual(response.status, 502)
            self.assertIn("중단", json.loads(response.body)["error"])
            encode.assert_not_called()
            self.assertTrue(fake.closed)
            self.assertEqual(len(fake.calls), 2)

    def test_audio_concurrency_is_rejected_without_a_second_paid_job(self):
        entered, release = threading.Event(), threading.Event()

        def delayed(data):
            entered.set()
            self.assertTrue(release.wait(3))
            return b"fixture"

        with patch.object(export, "_audio", side_effect=delayed) as generate, ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.service.request, export.AUDIO, audio_request())
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.service.request(export.AUDIO, audio_request()).status, 409)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=3).status, 200)
            self.assertEqual(generate.call_count, 1)

    def test_shared_google_credential_resolver_and_bounded_audio_duration(self):
        from pipeline.lib import credentials
        with patch.object(credentials, "resolve_credential", return_value="fixture-key") as resolve:
            self.assertEqual(self.resolve_key(), "fixture-key")
            resolve.assert_called_once_with("google")
        fake = FakeGoogle(pcm=b"\x00\x00" * 24001)
        with self.fake_google(fake), patch.object(export, "MAX_PCM_SECONDS", 1):
            self.key.side_effect = None
            self.key.return_value = "fixture"
            self.assertEqual(self.service.request(export.AUDIO, audio_request()).status, 502)
        with self.fake_google(FakeGoogle()) as client, patch.object(export, "AUDIO_SECONDS", -1):
            self.assertEqual(self.service.request(export.AUDIO, audio_request()).status, 503)
            client.assert_not_called()


class ChatExportHTTPTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "kg").mkdir()
        self.papers = self.root / "docs/papers"
        self.papers.mkdir(parents=True)
        self.server = create_server(0, kg_root=self.root / "kg", papers_root=self.papers)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, path, data=None, method="POST", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=json.dumps(data).encode() if data is not None else b"{}",
                headers=headers if headers is not None else {
                    "Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def test_origin_json_size_and_post_only_boundaries(self):
        with patch.object(self.server.chat_exports, "request") as generate:
            for route in export.ROUTES:
                for headers in ({"Content-Type": "application/json"},
                                {"Origin": "https://example.org", "Content-Type": "application/json"},
                                {"Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "text/plain"}):
                    self.assertEqual(self.request(route, headers=headers)[0], 403)
                self.assertEqual(self.request(route, method="GET")[0], 405)
                self.assertEqual(self.request(route, method="HEAD")[0], 405)
                self.assertEqual(self.request(route, [])[0], 400)
                headers = {"Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json",
                           "Content-Length": str(export.REQUEST_LIMITS[route] + 1)}
                self.assertEqual(self.request(route, headers=headers)[0], 413)
            self.assertEqual(self.request("/api/chat/export/other")[0], 404)
            generate.assert_not_called()

    def test_http_note_and_audio_return_expected_payloads(self):
        status, body, headers = self.request(export.OBSIDIAN, {"title": "Example", "markdown": "# Notes\n합성 자료"})
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual((self.papers.parent / result["path"]).read_text(), "# Notes\n합성 자료")
        fake = FakeGoogle()
        with patch.object(export, "_google_key", return_value="fixture"), \
                patch.object(audio.genai, "Client", return_value=fake):
            status, body, headers = self.request(export.AUDIO, audio_request())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "audio/mpeg")
        self.assertIn(".mp3", headers["Content-Disposition"])
        self.assertGreater(len(body), 100)
        self.assertEqual(body[0], 0xff)
        self.assertEqual(self.request(export.AUDIO, audio_request(allow_online=False))[0], 403)

    def test_standalone_from_unrelated_directory_with_fake_google(self):
        # A code-only temporary checkout avoids the real server, corpus and
        # enabled watcher. Execute the real __main__ bootstrap from another cwd.
        source = Path(__file__).resolve().parents[1]
        checkout = self.root / "checkout"
        kg = checkout / "kg"
        kg.mkdir(parents=True)
        for path in (source / "kg").iterdir():
            if path.is_file() and path.suffix in {".py", ".js", ".css", ".html"}:
                shutil.copyfile(path, kg / path.name)
        (checkout / "pipeline").symlink_to(source / "pipeline", target_is_directory=True)
        (checkout / "docs/papers").mkdir(parents=True)
        elsewhere = self.root / "unrelated"
        elsewhere.mkdir()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        bootstrap = r'''
import os,runpy,sys
from types import SimpleNamespace as N
from google import genai
class FakeClient:
    def __init__(self, **kw): self.models=self
    def close(self): pass
    def generate_content(self, **kw):
        if kw['config'].response_modalities:
            return N(candidates=[N(content=N(parts=[N(inline_data=N(
                data=b'\x00\x00'*6000,mime_type='audio/L16;rate=24000'))]))])
        return N(text='Synthetic conversation only.',candidates=[N(finish_reason='STOP')])
genai.Client=FakeClient
os.environ['GOOGLE_API_KEY']='fixture-key'
script=sys.argv.pop(1)
sys.argv[0]=script
sys.path.insert(0,os.path.dirname(script))  # Match Python's direct-file sys.path[0].
runpy.run_path(script,run_name='__main__')
'''
        compile(bootstrap, "<standalone-fixture>", "exec")
        child = subprocess.Popen([sys.executable, "-B", "-c", bootstrap, str(kg / "serve.py"), "--port", str(port)],
            cwd=elsewhere, env={k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            ready = False
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and child.poll() is None:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        ready = True
                        break
                except OSError:
                    time.sleep(0.05)
            if not ready and child.poll() is not None:
                self.fail("temporary standalone server failed: " + child.stderr.read().decode()[-2000:])
            self.assertTrue(ready, "temporary standalone server did not start")
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request("POST", export.AUDIO, json.dumps(audio_request()),
                    {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
                response = connection.getresponse()
                body = response.read()
                self.assertEqual(response.status, 200, body)
                self.assertEqual(response.getheader("Content-Type"), "audio/mpeg")
                self.assertEqual(body[0], 0xff)
            finally:
                connection.close()
            for path in sorted(kg.glob("*export*.js")) + sorted(kg.glob("*export*.css")):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    connection.request("GET", "/" + path.name)
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.read(), path.read_bytes())
                finally:
                    connection.close()
            self.assertFalse((checkout / ".cache/auto-review").exists())
            self.assertFalse((checkout / "docs/notes").exists())
        finally:
            child.terminate()
            try:
                child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate(timeout=3)


if __name__ == "__main__":
    unittest.main()
