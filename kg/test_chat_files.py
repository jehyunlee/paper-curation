"""File references stay explicit, bounded, read-only, and same-origin."""
from __future__ import annotations

import base64
import concurrent.futures
import http.client
import io
import json
import os
import subprocess
import tempfile
import threading
import types
import unicodedata
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from kg import chat_files
from kg.chat_files import FileError, FileStore
from kg.serve import create_server


def encoded(value):
    return base64.b64encode(value.encode() if isinstance(value, str) else value).decode()


def office(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class FileStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.outer = Path(self.temp.name).resolve()
        self.root = self.outer / "repo"
        self.root.mkdir()
        self.store = FileStore(self.root)
        self.source = self.root / "notes.md"
        self.source.write_text("# 연구 근거\n파일의 실제 내용입니다.", encoding="utf-8")

    def assert_error(self, status, call, *args):
        with self.assertRaises(FileError) as caught:
            call(*args)
        self.assertEqual(caught.exception.status, status)
        return str(caught.exception)

    def test_relative_absolute_and_home_paths_share_readonly_store(self):
        outside = self.outer / "external.txt"
        outside.write_text("External evidence")
        before = {p: p.read_bytes() for p in (self.source, outside)}
        metas = [self.store.attach_path("notes.md"), self.store.attach_path(str(outside))]
        with mock.patch.dict(os.environ, {"HOME": str(self.outer)}):
            metas.append(self.store.attach_path("~/external.txt"))
        self.assertEqual(set(metas[0]), {"id", "name", "size", "chars", "truncated"})
        self.assertRegex(metas[0]["id"], r"^[A-Za-z0-9_-]{32}$")
        records = self.store.get([item["id"] for item in metas])
        self.assertIn("실제 내용", records[0]["text"])
        self.assertEqual(records[1]["text"], "External evidence")
        self.assertNotEqual(metas[1]["id"], metas[2]["id"])
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_relative_traversal_symlink_and_secret_paths_are_denied(self):
        external = self.outer / "external.txt"
        external.write_text("outside")
        (self.root / "escape.txt").symlink_to(external)
        hidden = self.root / ".hidden"
        hidden.mkdir()
        (hidden / "visible.txt").write_text("private")
        (self.root / "auth.json").write_text("private")
        (self.root / "hidden-link.txt").symlink_to(hidden / "visible.txt")
        for path in ("../external.txt", "escape.txt", ".hidden/visible.txt", "auth.json", "hidden-link.txt", str(hidden / "visible.txt")):
            with self.subTest(path=path):
                self.assert_error(403, self.store.attach_path, path)
        self.assert_error(404, self.store.attach_path, "missing.txt")
        self.assert_error(400, self.store.attach_path, "notes.md\x00")
        self.assert_error(400, self.store.attach_path, "~not-a-real-user/notes.md")
        self.assert_error(403, self.store.upload, "../notes.txt", encoded("no"))
        self.assert_error(403, self.store.upload, "credentials.json", encoded("no"))

    def test_search_prefix_directories_unicode_and_limit(self):
        folder = self.root / unicodedata.normalize("NFD", "논문 자료")
        folder.mkdir()
        name = unicodedata.normalize("NFD", "한글 보고서.md")
        (folder / name).write_text("한글", encoding="utf-8")
        (self.root / ".env").write_text("hidden")
        (self.root / "auth.json").write_text("hidden")
        (self.root / "outside").symlink_to(self.outer)
        found = self.store.search("논문 자료/한글")
        self.assertEqual(found["base"], str(self.root))
        self.assertEqual(len(found["items"]), 1)
        self.assertEqual(found["items"][0]["name"], name)
        self.assertFalse(found["items"][0]["directory"])
        self.assertIn("한글", self.store.get([self.store.attach_path("논문 자료/한글 보고서.md")["id"]])[0]["text"])
        root_items = self.store.search("")["items"]
        self.assertTrue(root_items[0]["directory"])
        self.assertNotIn("auth.json", {item["name"] for item in root_items})
        self.assertNotIn("outside", {item["name"] for item in root_items})
        for index in range(120):
            (self.root / f"file-{index}.txt").touch()
        self.assertEqual(len(self.store.search("file-")["items"]), 100)
        for query in ("../", "/", "~/", ".hidden/"):
            self.assert_error(403, self.store.search, query)

    def test_upload_text_truncation_html_and_encodings(self):
        meta = self.store.upload("notes.md", encoded("a" * (chat_files.MAX_TEXT_CHARS + 1)))
        self.assertTrue(meta["truncated"])
        self.assertEqual(meta["chars"], chat_files.MAX_TEXT_CHARS)
        html = "<h1>Title</h1><script>SECRET JS</script><style>SECRET CSS</style><p>real &amp; visible</p>"
        meta = self.store.upload("article.html", encoded(html))
        text = self.store.get([meta["id"]])[0]["text"]
        self.assertIn("real & visible", text)
        self.assertNotIn("SECRET", text)
        for encoding in ("utf-16", "cp949"):
            meta = self.store.upload("notes.txt", encoded("한글 텍스트".encode(encoding)))
            self.assertEqual(self.store.get([meta["id"]])[0]["text"], "한글 텍스트")

    def test_html_truncation_survives_stripping_leading_whitespace(self):
        html = "<p>    " + "x" * (chat_files.MAX_TEXT_CHARS + 10) + "</p>"
        meta = self.store.upload("AI4S_list.html", encoded(html))
        self.assertTrue(meta["truncated"])
        self.assertTrue(self.store.get([meta["id"]])[0]["truncated"])

    def test_list_outline_keeps_heading_path_and_links(self):
        html = ("<h2>바이오</h2><h3>Knowledge Discovery</h3><h4>실험</h4><a href='/papers/a/'>Paper <b>A</b></a>"
                "<h3>Agent System</h3><a href='/papers/b/'>B</a><h2>화학</h2><a href='/papers/c/'>C</a>")
        meta = self.store.upload("list.html", encoded(html))
        self.assertNotIn("outline", meta)
        outline = self.store.get([meta["id"]])[0]["outline"]
        self.assertEqual([(o["href"], o["text"], o["path"]) for o in outline], [
            ("/papers/a/", "Paper A", ["바이오", "Knowledge Discovery", "실험"]),
            ("/papers/b/", "B", ["바이오", "Agent System"]),
            ("/papers/c/", "C", ["화학"])])
        meta = self.store.upload("list.md", encoded("# Top\n## Knowledge Discovery\n- [Paper](/papers/a/)\n"))
        self.assertEqual(self.store.get([meta["id"]])[0]["outline"],
                         [{"href": "/papers/a/", "text": "Paper", "path": ["Top", "Knowledge Discovery"]}])
        meta = self.store.upload("plain.txt", encoded("[Paper](/papers/a/)"))
        self.assertNotIn("outline", self.store.get([meta["id"]])[0])

    def test_rejects_unsupported_binary_empty_and_oversize(self):
        self.assertIn("이미지", self.assert_error(415, self.store.upload, "image.png", encoded(b"png")))
        self.assert_error(415, self.store.upload, "archive.zip", encoded(b"zip"))
        self.assert_error(415, self.store.upload, "binary.txt", encoded(b"\x00\x01"))
        self.assert_error(422, self.store.upload, "empty.txt", "")
        self.assert_error(400, self.store.upload, "notes.txt", "!!!")
        with mock.patch.object(chat_files, "MAX_FILE_BYTES", 10):
            self.assert_error(413, self.store.upload, "large.txt", encoded("X" * 11))
            self.assert_error(413, self.store.attach_path, "notes.md")
        fifo = self.root / "pipe.txt"
        os.mkfifo(fifo)
        self.assert_error(400, self.store.attach_path, "pipe.txt")

    def test_docx_and_hwpx_extract_only_body(self):
        xml = '<doc xmlns:w="w"><w:p><w:r><w:t>First evidence</w:t></w:r></w:p><w:p><w:r><w:t>Second line</w:t></w:r></w:p></doc>'
        for suffix, entries in (("docx", {"word/document.xml": xml, "word/comments.xml": "must not read"}),
                                ("hwpx", {"Contents/section1.xml": xml, "Contents/section0.xml": xml.replace("First", "Earlier")})):
            with self.subTest(suffix=suffix):
                meta = self.store.upload("paper." + suffix, encoded(office(entries)))
                text = self.store.get([meta["id"]])[0]["text"]
                self.assertIn("First evidence", text)
                self.assertNotIn("must not read", text)
                if suffix == "hwpx":
                    self.assertTrue(text.startswith("Earlier evidence"))

    def test_office_rejects_bomb_entities_traversal_and_malformed(self):
        samples = [b"not a zip", office({"../outside": "bad", "word/document.xml": "<doc/>"}),
                   office({"word/document.xml": '<!DOCTYPE doc [<!ENTITY x "bad">]><doc>&x;</doc>'}),
                   office({"word/document.xml": "<doc>"}), office({"wrong.xml": "<doc/>"}),
                   office({"word/document.xml": '<!DOCTYPE doc [<!ENTITY x "bad">]><doc>&x;</doc>'.encode("utf-16")})]
        for raw in samples:
            self.assert_error(422, self.store.upload, "bad.docx", encoded(raw))
        with mock.patch.object(chat_files, "MAX_ZIP_BYTES", 100):
            self.assert_error(422, self.store.upload, "bomb.docx", encoded(office({"word/document.xml": "a" * 101})))
        with mock.patch.object(chat_files, "MAX_XML_BYTES", 100):
            self.assert_error(422, self.store.upload, "bomb.docx", encoded(office({"word/document.xml": "a" * 101})))

    def test_pdf_text_encryption_scanned_and_invalid(self):
        import fitz
        with fitz.open() as document:
            document.new_page().insert_text((72, 72), "Actual PDF evidence")
            raw = document.tobytes()
            encrypted = document.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
        meta = self.store.upload("paper.pdf", encoded(raw))
        self.assertIn("Actual PDF evidence", self.store.get([meta["id"]])[0]["text"])
        self.assertIn("암호", self.assert_error(422, self.store.upload, "secret.pdf", encoded(encrypted)))
        with fitz.open() as document:
            document.new_page()
            self.assertIn("OCR", self.assert_error(422, self.store.upload, "scan.pdf", encoded(document.tobytes())))
        self.assert_error(422, self.store.upload, "bad.pdf", encoded("not PDF"))
        with mock.patch.object(chat_files.subprocess, "run", side_effect=subprocess.TimeoutExpired("pdf", 20)):
            self.assertIn("20초", self.assert_error(422, self.store.upload, "slow.pdf", encoded(raw)))

    def test_store_ttl_limits_defensive_copies_and_concurrency(self):
        now = [1.0]
        store = FileStore(self.root, ttl=5, clock=lambda: now[0])
        first = store.upload("a.txt", encoded("alpha"))
        record = store.get([first["id"], first["id"]])
        self.assertEqual(len(record), 1)
        record[0]["text"] = "changed"
        self.assertEqual(store.get([first["id"]])[0]["text"], "alpha")
        self.assert_error(400, store.get, [first["id"]] * 9)
        self.assert_error(400, store.get, ["../../notes.md"])
        with mock.patch.object(chat_files, "MAX_RECORDS", 1):
            store.upload("b.txt", encoded("beta"))
            self.assert_error(410, store.get, [first["id"]])
        newest = store.upload("c.txt", encoded("gamma"))
        now[0] = 6
        self.assert_error(410, store.get, [newest["id"]])
        self.store._slots.acquire()
        self.store._slots.acquire()
        try:
            self.assert_error(429, self.store.upload, "a.txt", encoded("text"))
        finally:
            self.store._slots.release()
            self.store._slots.release()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            metas = list(pool.map(lambda index: self.store.upload(f"{index}.txt", encoded(str(index))), range(8)))
        self.assertEqual(len(self.store.get([meta["id"] for meta in metas])), 8)

    def test_clipboard_only_reads_file_urls_on_explicit_call(self):
        completed = subprocess.CompletedProcess([], 0, json.dumps([str(self.source)]), "")
        with mock.patch.object(chat_files.sys, "platform", "darwin"), mock.patch.object(chat_files.subprocess, "run", return_value=completed) as run:
            self.store.search("notes")
            self.store.attach_path("notes.md")
            run.assert_not_called()
            meta = self.store.clipboard()["files"][0]
            self.assertIn("실제 내용", self.store.get([meta["id"]])[0]["text"])
            args = run.call_args.args[0]
            self.assertEqual(args[:4], ["/usr/bin/osascript", "-l", "JavaScript", "-e"])
            self.assertIn("NSPasteboardURLReadingFileURLsOnlyKey", args[4])
            self.assertNotIn("stringForType", args[4])
            self.assertEqual(run.call_args.kwargs["timeout"], 5)
            run.return_value = subprocess.CompletedProcess([], 0, "[]", "")
            self.assert_error(404, self.store.clipboard)
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps([f"/tmp/{index}.txt" for index in range(9)]), "")
            self.assert_error(413, self.store.clipboard)
            run.return_value = subprocess.CompletedProcess([], 1, "private clipboard string", "private error")
            self.assertNotIn("private", self.assert_error(503, self.store.clipboard))
            run.side_effect = subprocess.TimeoutExpired("osascript", 5)
            self.assert_error(503, self.store.clipboard)


class FileAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "kg").mkdir()
        (self.root / "notes.md").write_text("HTTP attached evidence")
        self.store = FileStore(self.root)
        self.server = create_server(0, kg_root=self.root / "kg", papers_root=self.root / "papers",
                                    chat_service=types.SimpleNamespace(files=self.store))
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, path, payload=None, *, method="POST", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            selected = {"Content-Type": "application/json", "Origin": self.origin}
            if headers is not None:
                selected = headers
            connection.request(method, path, body=json.dumps(payload or {}).encode(), headers=selected)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}, dict(response.getheaders())
        finally:
            connection.close()

    def test_file_routes_same_store_and_no_text_exposed_in_metadata(self):
        status, payload, headers = self.request("/api/chat/files/path", {"path": "notes.md"})
        self.assertEqual(status, 200)
        self.assertNotIn("text", payload)
        self.assertEqual(self.store.get([payload["id"]])[0]["text"], "HTTP attached evidence")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.request("/api/chat/files/search", {"query": "notes"})[1]["items"][0]["path"], "notes.md")
        status, payload, _ = self.request("/api/chat/files/upload", {"name": "upload.txt", "data": encoded("Uploaded evidence")})
        self.assertEqual(status, 200)
        self.assertEqual(self.store.get([payload["id"]])[0]["text"], "Uploaded evidence")

    def test_missing_or_untrusted_origin_cannot_read_files_or_clipboard(self):
        for headers in ({"Content-Type": "application/json"},
                        {"Content-Type": "application/json", "Sec-Fetch-Site": "none"},
                        {"Content-Type": "application/json", "Origin": "null"},
                        {"Content-Type": "application/json", "Origin": "http://evil.test"},
                        {"Content-Type": "application/json", "Origin": self.origin, "Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers), mock.patch.object(self.store, "clipboard") as clipboard:
                self.assertEqual(self.request("/api/chat/files/clipboard", headers=headers)[0], 403)
                clipboard.assert_not_called()
        status, _, _ = self.request("/api/chat/files/search", {"query": "notes"}, headers={"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200)

    def test_post_only_exact_routes_and_object_schema(self):
        with mock.patch.object(self.store, "clipboard", return_value={"files": []}) as clipboard:
            self.assertEqual(self.request("/api/chat/files/clipboard", method="GET")[0], 405)
            self.assertEqual(self.request("/api/chat/files/clipboard", method="HEAD")[0], 405)
            clipboard.assert_not_called()
            self.assertEqual(self.request("/api/chat/files/clipboard")[0], 200)
            clipboard.assert_called_once()
        for path in ("/api/chat/files/path?path=notes.md", "/api/chat/files/path/", "/api/chat/files/unknown"):
            self.assertEqual(self.request(path, {"path": "notes.md"})[0], 404)
        for payload in ({}, {"path": "notes.md", "extra": "bad"}, {"path": 1}):
            self.assertEqual(self.request("/api/chat/files/path", payload)[0], 400)
        self.assertEqual(self.request("/api/chat/files/path", {"path": "missing.md"})[0], 404)

    def test_large_json_only_allowed_for_upload(self):
        body = {"name": "large.txt", "data": encoded("a" * 110_000)}
        status, meta, _ = self.request("/api/chat/files/upload", body)
        self.assertEqual(status, 200)
        self.assertTrue(meta["truncated"])
        self.assertEqual(self.request("/api/chat/files/path", {"path": "x" * 110_000})[0], 413)
        headers = {"Content-Type": "application/json", "Origin": self.origin, "Content-Length": str(chat_files.MAX_UPLOAD_BODY + 1)}
        self.assertEqual(self.request("/api/chat/files/upload", headers=headers)[0], 413)


if __name__ == "__main__":
    unittest.main()
