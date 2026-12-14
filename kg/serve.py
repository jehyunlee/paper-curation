#!/usr/bin/env python3
"""Loopback KG server with local paper assets and the shared AI4S report UI."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import socket
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

try:  # Module tests and the double-click script both use this entrypoint.
    from . import answer_service, chat_files, paper_refs
    from .report_bridge import (
        DEFAULT_UPSTREAM, MAX_REQUEST_BYTES, BridgeResponse, ReportBridge, json_error,
        request_origin_error, route_error, trusted_host,
    )
    from .chat import ChatError, ChatService, route_error as chat_route_error
except ImportError:
    import answer_service
    import chat_files
    import paper_refs
    from report_bridge import (
        DEFAULT_UPSTREAM, MAX_REQUEST_BYTES, BridgeResponse, ReportBridge, json_error,
        request_origin_error, route_error, trusted_host,
    )
    from chat import ChatError, ChatService, route_error as chat_route_error

KG_ROOT = Path(__file__).resolve().parent
PAPERS_ROOT = KG_ROOT.parent / "docs" / "papers"
APP = "paper-curation-kg"


def accepts_gzip(header: str) -> bool:
    """An explicit gzip refusal takes precedence over a wildcard encoding."""
    qualities = {}
    for item in header.split(","):
        encoding, *parameters = item.strip().lower().split(";")
        quality = 1.0
        for parameter in parameters:
            name, separator, value = parameter.strip().partition("=")
            if separator and name == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        qualities[encoding] = quality
    return 0 < qualities.get("gzip", qualities.get("*", 0)) <= 1


class KnowledgeGraphHandler(SimpleHTTPRequestHandler):
    """Expose only KG files and an individual paper's local review directory."""

    def __init__(self, *args, kg_root: Path, papers_root: Path, report_bridge: ReportBridge, chat_service: ChatService, **kwargs):
        self.kg_root = kg_root.resolve()
        self.papers_root = papers_root.resolve()
        self.report_bridge = report_bridge
        self.chat_service = chat_service
        super().__init__(*args, directory=str(self.kg_root), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store" if self.path.startswith(("/api/", "/reports")) else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _bridge_response(self, response):
        from io import BytesIO

        self.send_response(response.status)
        for name, value in response.headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        return BytesIO(response.body)

    def _origin_error(self):
        return request_origin_error(self.headers, self.server.server_address[1])

    def _chat_response(self, method, target, body=None):
        try:
            chat_route_error(method, target)
            if method == "POST" and target == "/api/chat/plan":
                payload = self.chat_service.plan(json.loads(body))
            elif method == "POST":
                request = json.loads(body)
                payload = self.chat_service.answer(request)
                paper_refs.enrich(self.papers_root, payload)
                payload = self.server.outputs.register(request.get("question", ""), payload)
            else:
                payload = self.chat_service.config()
            return BridgeResponse(200, json.dumps(payload, ensure_ascii=False).encode(), {
                "Content-Type": "application/json; charset=utf-8",
            })
        except ChatError as exc:
            return json_error(exc.status, str(exc))
        except Exception:
            return json_error(500, "대화 요청을 처리하지 못했습니다. 그래프와 모델 상태를 확인해 주세요.")

    def _chat_files_response(self, body):
        try:
            payload = self.chat_service.files.request(self.path, json.loads(body))
            return BridgeResponse(200, json.dumps(payload, ensure_ascii=False).encode(), {
                "Content-Type": "application/json; charset=utf-8",
            })
        except chat_files.FileError as exc:
            return json_error(exc.status, str(exc))
        except Exception:
            return json_error(500, "파일을 읽지 못했습니다. 파일 형식과 접근 권한을 확인해 주세요.")

    def do_POST(self):
        is_files = self.path.startswith("/api/chat/files")
        is_chat = self.path.startswith("/api/chat")
        is_output = self.path in answer_service.ROUTES
        limit = answer_service.MAX_EXPORT if self.path == "/api/answers/hwpx" else MAX_REQUEST_BYTES
        if self.path == "/api/chat/files/upload":
            limit = chat_files.MAX_UPLOAD_BODY
        error = self._origin_error()
        if not error and not is_output:
            if is_files:
                if self.path not in chat_files.ROUTES:
                    error = json_error(404, "지원하지 않는 파일 API입니다.")
                elif not self.headers.get("Origin") and self.headers.get("Sec-Fetch-Site") != "same-origin":
                    error = json_error(403, "파일은 KG 대화창에서 직접 첨부해 주세요.")
            elif is_chat:
                try:
                    chat_route_error("POST", self.path)
                except ChatError as exc:
                    error = json_error(exc.status, str(exc))
            else:
                error = route_error("POST", self.path)
        body = None
        if not error:
            content_types = self.headers.get_all("Content-Type", [])
            lengths = self.headers.get_all("Content-Length", [])
            if (len(content_types) != 1 or content_types[0].split(";")[0].strip().lower() != "application/json"):
                error = json_error(403, "요청에는 JSON 형식이 필요합니다.")
            elif self.headers.get_all("Transfer-Encoding"):
                error = json_error(400, "지원하지 않는 요청 인코딩입니다.")
            elif len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                error = json_error(400, "올바른 요청 크기가 필요합니다.")
            elif len(lengths[0]) > len(str(limit)) or int(lengths[0]) > limit:
                error = json_error(413, "요청이 너무 큽니다.")
            else:
                try:
                    self.connection.settimeout(15 if self.path == "/api/chat/files/upload" else 5)
                    body = self.rfile.read(int(lengths[0]))
                    if len(body) != int(lengths[0]) or not isinstance(json.loads(body), dict):
                        raise ValueError
                except (ValueError, UnicodeError, RecursionError, OSError):
                    error = json_error(400, "요청을 읽을 수 없습니다. JSON 객체가 필요합니다.")
        # Never leave a rejected or partially read body on a reusable socket.
        self.close_connection = True
        if error:
            response = error
        elif is_output:
            response = self.server.outputs.request(self.path, json.loads(body))
        elif is_files:
            response = self._chat_files_response(body)
        elif is_chat:
            response = self._chat_response("POST", self.path, body)
        else:
            response = self.report_bridge.request("POST", self.path, body)
        with self._bridge_response(response) as stream:
            self.copyfile(stream, self.wfile)

    def _file_path(self) -> Path:
        raw = unquote(urlsplit(self.path).path, errors="strict")
        if "\x00" in raw or "\\" in raw:
            raise ValueError("invalid path")
        parts = [part for part in raw.split("/") if part]
        if any(part.startswith(".") for part in parts):
            raise ValueError("hidden paths and traversal are not served")
        root = self.kg_root
        if parts and parts[0] == "papers":
            parts = parts[1:]
            if not parts or parts[0].startswith("_"):
                raise ValueError("a paper directory is required")
            root = self.papers_root
        path = root.joinpath(*parts).resolve()
        if not path.is_relative_to(root):
            raise ValueError("path escapes the served directory")
        if path.is_dir():
            path = (path / "index.html").resolve()
            if not path.is_relative_to(root):
                raise ValueError("index escapes the served directory")
        return path

    def send_head(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not trusted_host(hosts[0], self.server.server_address[1]):
            return self._bridge_response(json_error(403, "이 컴퓨터의 KG 주소로 접속해 주세요."))
        try:
            route = urlsplit(self.path).path
        except ValueError:
            return self._bridge_response(json_error(400, "요청 주소를 읽을 수 없습니다."))
        if route.startswith("/api/") or route == "/reports":
            if error := self._origin_error():
                return self._bridge_response(error)
            if route.startswith("/api/chat/files"):
                status = 405 if self.path in chat_files.ROUTES else 404
                return self._bridge_response(json_error(status, "파일 첨부 API는 KG 대화창의 POST 요청만 허용합니다."))
            if route.startswith("/api/chat"):
                return self._bridge_response(self._chat_response(self.command, self.path))
            return self._bridge_response(self.report_bridge.request(self.command, self.path))
        if urlsplit(self.path).path == "/healthz":
            from io import BytesIO

            body = json.dumps({"app": APP, "kg_root": str(self.kg_root)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return BytesIO(body)
        try:
            path = self._file_path()
        except (ValueError, UnicodeError, OSError):
            self.send_error(403, "Path is not available")
            return None
        try:
            stream = path.open("rb")
        except (OSError, ValueError):
            self.send_error(404, "File not found")
            return None
        stat = os.fstat(stream.fileno())
        gzip_encoded = False
        if path.suffix == ".json" and accepts_gzip(self.headers.get("Accept-Encoding", "")):
            root = self.papers_root if path.is_relative_to(self.papers_root) else self.kg_root
            try:
                compressed = path.with_name(path.name + ".gz").resolve()
                if compressed.is_relative_to(root):
                    compressed_stream = compressed.open("rb")
                    compressed_stat = os.fstat(compressed_stream.fileno())
                    if compressed_stat.st_mtime_ns >= stat.st_mtime_ns:
                        stream.close()
                        stream, stat = compressed_stream, compressed_stat
                        gzip_encoded = True
                    else:
                        compressed_stream.close()
            except (OSError, ValueError):
                pass  # A missing, stale, or inaccessible sidecar keeps ordinary JSON available.
        self.send_response(200)
        mime = "text/plain; charset=utf-8" if path.name=="text.md" else mimetypes.guess_type(path)[0]
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(stat.st_size))
        self.send_header("Last-Modified", self.date_time_string(stat.st_mtime))
        if path.suffix == ".json":
            self.send_header("Vary", "Accept-Encoding")
        if gzip_encoded:
            self.send_header("Content-Encoding", "gzip")
        if path.is_relative_to(self.papers_root):
            # Review HTML (including scriptable SVG) is untrusted content.
            # An opaque origin cannot call the paid report API on this host.
            self.send_header("Content-Security-Policy", "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox")
        elif path.suffix.lower() in {".html", ".htm"}:
            self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
        self.end_headers()
        return stream


def create_server(port: int = 8888, *, kg_root=KG_ROOT, papers_root=PAPERS_ROOT,
                  report_upstream=DEFAULT_UPSTREAM, report_timeout=25, chat_service=None):
    from functools import partial

    bridge = ReportBridge(report_upstream, timeout=report_timeout)
    chat_service = chat_service or ChatService(kg_root, papers_root)
    handler = partial(KnowledgeGraphHandler, kg_root=Path(kg_root), papers_root=Path(papers_root),
                      report_bridge=bridge, chat_service=chat_service)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.outputs = answer_service.AnswerService(papers_root=Path(papers_root).resolve())
    return server


def probe_server(port: int, kg_root: Path = KG_ROOT) -> str:
    """Return running, legacy, occupied, or stopped without changing any process."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            pass
    except OSError:
        return "stopped"
    base = f"http://127.0.0.1:{port}"
    try:
        with urlopen(base + "/healthz", timeout=1) as response:
            health = json.loads(response.read(65536))
        if health.get("app") == APP and health.get("kg_root") == str(kg_root.resolve()):
            return "running"
    except (OSError, URLError, ValueError, AttributeError):
        pass
    # Recognize the old static KG server, but never stop it or any unknown server.
    try:
        metadata = json.loads((kg_root / "metadata.json").read_text(encoding="utf-8"))
        if not str(metadata.get("schema_version", "")).startswith("paper-curation-kg-"):
            return "occupied"
        with urlopen(base + "/metadata.json", timeout=1) as response:
            remote = json.loads(response.read(65536))
        if remote == metadata:
            with urlopen(base + "/index.html", timeout=1) as response:
                remote_index = response.read(131072)
            with (kg_root / "index.html").open("rb") as stream:
                if remote_index == stream.read(131072):
                    return "legacy"
    except (OSError, URLError, ValueError, AttributeError):
        pass
    return "occupied"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8888)
    parser.add_argument("--ai4s-url", default=os.environ.get("PAPER_KG_AI4S_URL", DEFAULT_UPSTREAM),
                        help="existing loopback AI4S report server (default: %(default)s)")
    parser.add_argument("--probe", action="store_true", help="check the existing listener without starting a server")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.probe:
        state = probe_server(args.port)
        print(state)
        return {"running": 0, "legacy": 3, "occupied": 4, "stopped": 5}[state]
    try:
        server = create_server(args.port, report_upstream=args.ai4s_url)
    except (OSError, ValueError) as exc:
        print(f"KG 서버를 시작하지 못했습니다: {exc}", file=sys.stderr)
        return 1
    print(f"Paper Curation Knowledge Graph: http://127.0.0.1:{args.port}", flush=True)
    print("종료하려면 Ctrl-C를 누르세요.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nKG 서버를 종료했습니다.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(KG_ROOT.parent / "pipeline"))
    from _env_guard import force_py312

    force_py312()
    raise SystemExit(main())
