"""Explicit, read-only file references for KG chat; extracted text stays in memory."""
from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import zipfile
from collections import OrderedDict
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_UPLOAD_BODY = 30 * 1024 * 1024
MAX_TEXT_CHARS = 100_000
MAX_FILES = 8
MAX_RECORDS = 64
MAX_STORE_CHARS = 2_000_000
TTL_SECONDS = 2 * 60 * 60
MAX_SEARCH_ITEMS = 100
MAX_DIRECTORY_ENTRIES = 20_000
MAX_PDF_PAGES = 300
PDF_TIMEOUT_SECONDS = 20
MAX_ZIP_BYTES = 40 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
# A list page names its papers with links under headings. Kept apart from the text limit so a
# long page still defines its whole classification.
MAX_OUTLINE_LINKS = 20_000
ROUTES = {
    "/api/chat/files/search": "query",
    "/api/chat/files/path": "path",
    "/api/chat/files/upload": "upload",
    "/api/chat/files/clipboard": "clipboard",
}
TEXT_SUFFIXES = set(""".txt .md .markdown .csv .tsv .json .jsonl .yaml .yml .toml
    .ini .cfg .log .py .js .mjs .cjs .ts .tsx .jsx .css .html .htm .xml .rst .tex
    .sql .r .sh .zsh .bash .c .h .cc .cpp .hpp .java .go .rs .swift .kt .ipynb
    .bib .srt .vtt .org .adoc .typ .vue .svelte .scss .less .rb .php .jl .m""".split())
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".heic", ".tif", ".tiff", ".bmp"}
SECRET_NAMES = {
    "auth.json", "credentials", "credentials.json", "credential.json", "secrets",
    "secrets.json", "secrets.yaml", "secrets.yml", "token.json", "tokens.json",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "keychains", "keychain",
    "service-account.json", "service_account.json", "application_default_credentials.json",
    "api_keys.json", "apikeys.json", "credentials.yaml", "credentials.yml", "credentials.ini",
    "credentials.toml", "secrets.toml", "token.yaml", "tokens.yaml",
}
SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keychain", ".keychain-db"}

# Only NSURL file objects, never the clipboard's general string representation.
# Apple NSPasteboard.urlReadingFileURLsOnly expects an NSNumber boolean.
CLIPBOARD_SCRIPT = r"""
ObjC.import('AppKit'); ObjC.import('Foundation');
const options = $.NSMutableDictionary.alloc.init;
options.setObjectForKey($.NSNumber.numberWithBool(true), $.NSPasteboardURLReadingFileURLsOnlyKey);
const urls = $.NSPasteboard.generalPasteboard.readObjectsForClassesOptions(
  $.NSArray.arrayWithObject($.NSURL), options);
const paths = [];
if (urls) for (let i = 0; i < Math.min(Number(urls.count), 9); i++) {
  const url = urls.objectAtIndex(i);
  if (url.isFileURL) paths.push(ObjC.unwrap(url.path));
}
JSON.stringify(paths);
"""


class FileError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def _safe_parts(path: Path) -> bool:
    return all(not part.startswith(".") and part.casefold() not in SECRET_NAMES
               and not part.casefold().startswith(("client_secret", "service-account-key", "service_account_key"))
               and Path(part).suffix.casefold() not in SECRET_SUFFIXES
               for part in path.parts if part not in {path.anchor, ""})


def _path_input(value) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > 4096
            or any(ord(char) < 32 for char in value) or "\\" in value):
        raise FileError(400, "올바른 파일 경로를 입력해 주세요.")
    return value.strip()


def _unicode_path(path: Path) -> Path:
    """Use the actual filesystem spelling, including decomposed macOS names."""
    current = Path(path.anchor)
    for part in path.parts[1:]:
        candidate = current / part
        if not candidate.exists():
            try:
                matches = []
                with os.scandir(current) as entries:
                    for count, entry in enumerate(entries):
                        if count >= MAX_DIRECTORY_ENTRIES:
                            break
                        if _nfc(entry.name) == _nfc(part):
                            matches.append(entry.name)
                if len(matches) != 1:
                    raise FileError(404, "파일이나 폴더를 찾을 수 없습니다. 경로를 확인해 주세요.")
                candidate = current / matches[0]
            except OSError as exc:
                raise FileError(404, "파일이나 폴더를 찾을 수 없습니다. 경로를 확인해 주세요.") from exc
        current = candidate
    return current


HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def _outline_item(headings, href, text):
    return {"path": [title for _, title in headings], "href": href, "text": " ".join(text.split())[:500]}


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []
        self.chars = 0
        # Heading path and links of the whole page; a link is data, never followed.
        self.outline = []
        self.headings = []
        self.heading = None
        self.link = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "template"}:
            self.skip += 1
        if not self.skip and tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "section"}:
            self.handle_data("\n")
        if self.skip:
            return
        if tag in HEADINGS:
            self.heading = (HEADINGS[tag], [])
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.link = (href[:2000], []) if href else None

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"} and self.skip:
            self.skip -= 1
        if not self.skip and tag in {"p", "div", "li", "tr", "td", "section"}:
            self.handle_data("\n")
        if tag in HEADINGS and self.heading:
            level, words = self.heading
            title = " ".join("".join(words).split())[:300]
            self.headings = [h for h in self.headings if h[0] < level] + ([(level, title)] if title else [])
            self.heading = None
        elif tag == "a" and self.link:
            href, words = self.link
            if len(self.outline) < MAX_OUTLINE_LINKS:
                self.outline.append(_outline_item(self.headings, href, "".join(words)))
            self.link = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.heading:
            self.heading[1].append(data)
        if self.link:
            self.link[1].append(data)
        if self.chars <= MAX_TEXT_CHARS:
            part = data[:MAX_TEXT_CHARS + 1 - self.chars]
            self.parts.append(part)
            self.chars += len(part)


def _markdown_outline(text: str) -> list[dict]:
    outline, headings = [], []
    for line in text.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            level = len(heading[1])
            headings = [h for h in headings if h[0] < level] + [(level, heading[2][:300])]
            continue
        for label, href in re.findall(r"\[([^\]\n]{1,500})\]\(([^)\s]{1,2000})\)", line):
            if len(outline) < MAX_OUTLINE_LINKS:
                outline.append(_outline_item(headings, href, label))
    return outline


def _decode_text(raw: bytes) -> str:
    encodings = ["utf-16"] if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ["utf-8-sig", "cp949"]
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
            if any(ord(char) < 32 and char not in "\t\n\r\f" for char in text):
                raise FileError(415, "텍스트 파일로 읽을 수 없습니다. UTF-8 텍스트로 저장해 주세요.")
            return text
        except UnicodeError:
            continue
    raise FileError(415, "문자 인코딩을 읽을 수 없습니다. UTF-8 텍스트로 저장해 주세요.")


def _pdf_text(raw: bytes) -> tuple[str, bool]:
    """Keep malformed native-parser inputs from occupying a server thread forever."""
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--extract-pdf"],
                                input=raw, capture_output=True, timeout=PDF_TIMEOUT_SECONDS, check=False)
        if result.returncode or len(result.stdout) > 1_000_000:
            raise ValueError
        payload = json.loads(result.stdout)
        if "error" in payload:
            raise FileError(payload["status"], payload["error"])
        return payload["text"], payload["truncated"]
    except subprocess.TimeoutExpired as exc:
        raise FileError(422, "PDF 읽기 제한 시간(20초)을 초과했습니다. 필요한 페이지만 별도 PDF로 첨부해 주세요.") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FileError(422, "PDF를 읽지 못했습니다. 정상적인 PDF 파일인지 확인해 주세요.") from exc


def _extract_pdf(raw: bytes) -> tuple[str, bool]:
    try:
        import fitz
    except ImportError as exc:
        raise FileError(503, "PDF 읽기 모듈(PyMuPDF)을 사용할 수 없습니다.") from exc
    try:
        with fitz.open(stream=raw, filetype="pdf") as document:
            if document.needs_pass:
                raise FileError(422, "암호가 걸린 PDF는 읽을 수 없습니다. 암호를 해제한 파일을 첨부해 주세요.")
            parts, count, pages = [], 0, min(len(document), MAX_PDF_PAGES)
            truncated = len(document) > pages
            for index in range(pages):
                value = document[index].get_text("text")
                part = value[:MAX_TEXT_CHARS + 1 - count]
                parts.append(part)
                count += len(part)
                if count > MAX_TEXT_CHARS:
                    truncated = True
                    break
            text = "\n".join(parts)
            if not text.strip():
                raise FileError(422, "PDF에서 텍스트를 찾지 못했습니다. 스캔 PDF라면 OCR 처리 후 첨부해 주세요.")
            return text, truncated
    except FileError:
        raise
    except Exception as exc:
        raise FileError(422, "PDF를 읽지 못했습니다. 정상적인 PDF 파일인지 확인해 주세요.") from exc


def _office_text(raw: bytes, suffix: str) -> tuple[str, bool]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if (len(members) > 2000 or sum(item.file_size for item in members) > MAX_ZIP_BYTES
                    or any(item.flag_bits & 1 for item in members)):
                raise FileError(422, "암호화되었거나 압축 해제 크기가 너무 큰 문서는 읽을 수 없습니다.")
            if any(PurePosixPath(item.filename).is_absolute() or ".." in PurePosixPath(item.filename).parts
                   or "\\" in item.filename for item in members):
                raise FileError(422, "문서 내부의 파일 경로가 올바르지 않습니다.")
            if suffix == ".docx":
                selected = [item for item in members if item.filename == "word/document.xml"]
            else:
                selected = sorted((item for item in members if re.fullmatch(r"Contents/section\d+\.xml", item.filename)),
                                  key=lambda item: int(re.search(r"\d+", item.filename).group()))
            if not selected or len({item.filename for item in selected}) != len(selected):
                raise FileError(422, "문서 본문을 찾을 수 없습니다. DOCX/HWPX 형식을 확인해 주세요.")
            parts, count = [], 0
            for item in selected:
                if item.file_size > MAX_XML_BYTES:
                    raise FileError(422, "문서 본문이 너무 커서 안전하게 읽을 수 없습니다.")
                with archive.open(item) as stream:
                    xml = stream.read(MAX_XML_BYTES + 1)
                if len(xml) > MAX_XML_BYTES or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", xml.replace(b"\x00", b""), re.I):
                    raise FileError(422, "지원하지 않는 XML 선언이 포함되었거나 문서 본문이 너무 큽니다.")
                tree = ElementTree.fromstring(xml)
                for paragraph in tree.iter():
                    if paragraph.tag.rsplit("}", 1)[-1] != "p":
                        continue
                    value = "".join((element.text or "") for element in paragraph.iter()
                                    if element.tag.rsplit("}", 1)[-1] == "t") + "\n"
                    parts.append(value[:MAX_TEXT_CHARS + 1 - count])
                    count += len(parts[-1])
                    if count > MAX_TEXT_CHARS:
                        return "".join(parts), True
            return "".join(parts), False
    except FileError:
        raise
    except (zipfile.BadZipFile, ElementTree.ParseError, RuntimeError, OSError, ValueError, NotImplementedError) as exc:
        raise FileError(422, "문서를 읽지 못했습니다. 정상적인 DOCX/HWPX 파일인지 확인해 주세요.") from exc


def _extract(name: str, raw: bytes) -> dict:
    if len(raw) > MAX_FILE_BYTES:
        raise FileError(413, "파일 하나는 20 MB 이하여야 합니다.")
    suffix = Path(name).suffix.casefold()
    truncated = False
    outline = []
    if suffix == ".pdf":
        text, truncated = _pdf_text(raw)
    elif suffix in {".docx", ".hwpx"}:
        text, truncated = _office_text(raw, suffix)
    elif suffix in TEXT_SUFFIXES or name.casefold() in {"readme", "license", "makefile", "dockerfile"}:
        text = _decode_text(raw)
        if suffix in {".html", ".htm"}:
            parser = _HTMLText()
            parser.feed(text)
            # Trimming leading layout whitespace below may hide a clipped HTML body.
            truncated = parser.chars > MAX_TEXT_CHARS
            text = "".join(parser.parts)
            outline = parser.outline
        elif suffix in {".md", ".markdown"}:
            outline = _markdown_outline(text)
    elif suffix in IMAGE_SUFFIXES:
        raise FileError(415, "이미지 파일은 아직 첨부 근거로 읽을 수 없습니다. 텍스트나 텍스트가 있는 PDF를 첨부해 주세요.")
    else:
        raise FileError(415, "지원하지 않는 파일 형식입니다. TXT·Markdown·코드·HTML·PDF·DOCX·HWPX를 사용해 주세요.")
    text = text.strip()
    if not text:
        raise FileError(422, "파일에서 읽을 수 있는 텍스트를 찾지 못했습니다.")
    truncated = truncated or len(text) > MAX_TEXT_CHARS
    text = text[:MAX_TEXT_CHARS]
    record = {"name": name, "size": len(raw), "chars": len(text), "truncated": truncated, "text": text}
    if outline:
        record["outline"] = outline
    return record


class FileStore:
    def __init__(self, root: Path, *, ttl: float = TTL_SECONDS, clock=time.monotonic):
        self.root = Path(root).resolve()
        self.ttl, self.clock = ttl, clock
        self._lock = threading.RLock()
        self._slots = threading.BoundedSemaphore(2)
        self._records = OrderedDict()

    @contextmanager
    def _work(self):
        if not self._slots.acquire(blocking=False):
            raise FileError(429, "다른 파일을 읽는 중입니다. 잠시 후 다시 첨부해 주세요.")
        try:
            yield
        finally:
            self._slots.release()

    def _resolve(self, value, *, relative_only=False) -> Path:
        value = _path_input(value)
        if value.startswith("~") and not value.startswith("~/"):
            raise FileError(400, "홈 폴더 경로는 ~/로 시작해야 합니다.")
        explicit = value.startswith(("/", "~/"))
        if relative_only and (explicit or value.startswith("~")):
            raise FileError(400, "자동완성에는 paper-curation 안의 상대경로를 사용해 주세요.")
        path = Path(value).expanduser()
        if not _safe_parts(path):
            raise FileError(403, "숨김 파일, 상위 경로, 인증정보 파일은 첨부할 수 없습니다.")
        path = path if path.is_absolute() else self.root / path
        try:
            path = _unicode_path(path).resolve(strict=True)
        except (OSError, ValueError, RuntimeError) as exc:
            raise FileError(404, "파일이나 폴더를 찾을 수 없습니다. 경로를 확인해 주세요.") from exc
        if (not explicit and not path.is_relative_to(self.root)) or not _safe_parts(path):
            raise FileError(403, "상대경로는 paper-curation 내부여야 하며 숨김·인증정보 경로는 사용할 수 없습니다.")
        return path

    def search(self, query) -> dict:
        if not isinstance(query, str) or len(query) > 4096 or any(ord(char) < 32 for char in query):
            raise FileError(400, "올바른 상대경로를 입력해 주세요.")
        if query.startswith(("/", "~")) or "\\" in query or not _safe_parts(Path(query)):
            raise FileError(403, "paper-curation 내부의 일반 파일과 폴더만 검색할 수 있습니다.")
        parent, _, prefix = query.rpartition("/")
        directory = self._resolve(parent, relative_only=True) if parent else self.root
        if not directory.is_dir():
            raise FileError(400, "검색할 폴더가 아닙니다.")
        items = []
        try:
            with os.scandir(directory) as entries:
                for count, entry in enumerate(entries):
                    if count >= MAX_DIRECTORY_ENTRIES:
                        break
                    if not _nfc(entry.name).casefold().startswith(_nfc(prefix).casefold()):
                        continue
                    candidate = Path(entry.path)
                    if not _safe_parts(candidate):
                        continue
                    try:
                        resolved = candidate.resolve(strict=True)
                        if not resolved.is_relative_to(self.root) or not _safe_parts(resolved):
                            continue
                        is_directory = resolved.is_dir()
                        if not is_directory and not resolved.is_file():
                            continue
                    except (OSError, RuntimeError):
                        continue
                    items.append({"name": entry.name, "path": candidate.relative_to(self.root).as_posix(), "directory": is_directory})
            items.sort(key=lambda item: (not item["directory"], _nfc(item["name"]).casefold()))
            return {"base": str(self.root), "items": items[:MAX_SEARCH_ITEMS]}
        except OSError as exc:
            raise FileError(403, "이 폴더를 읽을 권한이 없습니다.") from exc

    def _load_path(self, value) -> dict:
        path = self._resolve(value)
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise FileError(400, "일반 파일만 첨부할 수 있습니다. 폴더는 선택할 수 없습니다.")
                if info.st_size > MAX_FILE_BYTES:
                    raise FileError(413, "파일 하나는 20 MB 이하여야 합니다.")
                raw = stream.read(MAX_FILE_BYTES + 1)
        except FileError:
            raise
        except OSError as exc:
            raise FileError(403, "파일을 읽을 수 없습니다. 파일 접근 권한을 확인해 주세요.") from exc
        return _extract(path.name, raw)

    def _expire(self):
        now = self.clock()
        for key, (expires, _) in list(self._records.items()):
            if expires <= now:
                del self._records[key]

    def _store(self, records: list[dict]) -> list[dict]:
        with self._lock:
            self._expire()
            total = sum(record["chars"] for _, record in self._records.values())
            incoming = sum(record["chars"] for record in records)
            while self._records and (len(self._records) + len(records) > MAX_RECORDS or total + incoming > MAX_STORE_CHARS):
                _, (_, evicted) = self._records.popitem(last=False)
                total -= evicted["chars"]
            result = []
            for record in records:
                record = {"id": secrets.token_urlsafe(24), **record}
                self._records[record["id"]] = (self.clock() + self.ttl, record)
                result.append({key: value for key, value in record.items() if key not in {"text", "outline"}})
            return result

    def attach_path(self, path) -> dict:
        with self._work():
            return self._store([self._load_path(path)])[0]

    def upload(self, name, base64_data) -> dict:
        with self._work():
            name = _path_input(name)
            if Path(name).name != name or not _safe_parts(Path(name)):
                raise FileError(403, "파일 이름에는 경로나 숨김·인증정보 이름을 사용할 수 없습니다.")
            if not isinstance(base64_data, str):
                raise FileError(400, "파일 데이터는 Base64 문자열이어야 합니다.")
            if len(base64_data) > 4 * ((MAX_FILE_BYTES + 2) // 3):
                raise FileError(413, "파일 하나는 20 MB 이하여야 합니다.")
            try:
                raw = base64.b64decode(base64_data, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise FileError(400, "파일 데이터를 읽을 수 없습니다. 파일을 다시 선택해 주세요.") from exc
            return self._store([_extract(name, raw)])[0]

    def clipboard(self) -> dict:
        with self._work():
            if sys.platform != "darwin":
                raise FileError(503, "복사한 파일 붙여넣기는 macOS에서만 사용할 수 있습니다. 파일 선택을 이용해 주세요.")
            try:
                result = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", CLIPBOARD_SCRIPT],
                                        capture_output=True, text=True, timeout=5, check=False)
                if result.returncode or len(result.stdout) > 40_000:
                    raise ValueError
                paths = json.loads(result.stdout)
                if not isinstance(paths, list) or any(not isinstance(path, str) or not path.startswith("/") for path in paths):
                    raise ValueError
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                raise FileError(503, "복사한 파일을 읽지 못했습니다. 파일 선택이나 절대경로 입력을 이용해 주세요.") from exc
            paths = list(dict.fromkeys(paths))
            if not paths:
                raise FileError(404, "복사된 파일이 없습니다. Finder에서 파일을 복사한 후 다시 붙여넣어 주세요.")
            if len(paths) > MAX_FILES:
                raise FileError(413, "한 번에 파일을 8개까지 첨부할 수 있습니다.")
            return {"files": self._store([self._load_path(path) for path in paths])}

    def get(self, ids) -> list[dict]:
        if (not isinstance(ids, list) or len(ids) > MAX_FILES
                or any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,80}", key) for key in ids)):
            raise FileError(400, "올바른 파일 참조를 8개 이하로 보내 주세요.")
        with self._lock:
            self._expire()
            records = []
            for key in dict.fromkeys(ids):
                if key not in self._records:
                    raise FileError(410, "파일 참조가 만료되었거나 서버가 다시 시작되었습니다. 파일을 다시 첨부해 주세요.")
                records.append(dict(self._records[key][1]))
            return records

    def request(self, target: str, payload: dict) -> dict:
        if target not in ROUTES:
            raise FileError(404, "지원하지 않는 파일 API입니다.")
        expected = {"query"} if target.endswith("/search") else {"path"} if target.endswith("/path") else {"name", "data"} if target.endswith("/upload") else set()
        if not isinstance(payload, dict) or set(payload) != expected:
            raise FileError(400, "파일 요청의 필수 항목이나 형식이 올바르지 않습니다.")
        if target.endswith("/search"):
            return self.search(payload["query"])
        if target.endswith("/path"):
            return self.attach_path(payload["path"])
        if target.endswith("/upload"):
            return self.upload(payload["name"], payload["data"])
        return self.clipboard()


if __name__ == "__main__" and sys.argv[1:] == ["--extract-pdf"]:
    try:
        content = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            raise FileError(413, "파일 하나는 20 MB 이하여야 합니다.")
        text, truncated = _extract_pdf(content)
        result = {"text": text[:MAX_TEXT_CHARS + 1], "truncated": truncated or len(text) > MAX_TEXT_CHARS}
    except FileError as error:
        result = {"status": error.status, "error": str(error)}
    print(json.dumps(result, ensure_ascii=False))
