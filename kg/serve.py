#!/usr/bin/env python3
"""Loopback KG server with local paper assets and the shared AI4S report UI."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import socket
import sys
import uuid
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import urlopen

try:  # Module tests and the double-click script both use this entrypoint.
    from . import answer_service, chat_files, paper_refs, snapshots, feedback, peer_bridge, refresh, chat_export
    from .report_bridge import (
        DEFAULT_UPSTREAM, MAX_REQUEST_BYTES, BridgeResponse, ReportBridge, json_error,
        request_origin_error, route_error, trusted_host,
    )
    from .chat import ChatError, ChatService, route_error as chat_route_error
    from . import graph_store
except ImportError:
    import answer_service
    import feedback
    import chat_files
    import paper_refs
    import peer_bridge
    import refresh
    import chat_export
    import snapshots
    from report_bridge import (
        DEFAULT_UPSTREAM, MAX_REQUEST_BYTES, BridgeResponse, ReportBridge, json_error,
        request_origin_error, route_error, trusted_host,
    )
    from chat import ChatError, ChatService, route_error as chat_route_error
    import graph_store

KG_ROOT = Path(__file__).resolve().parent
PAPERS_ROOT = KG_ROOT.parent / "docs" / "papers"
APP = "paper-curation-kg"
GRAPH_ASSETS = {"catalog.json", "metadata.json", "graph.json"}
CHAT_STREAM = "application/x-ndjson"


def _chat_failure(error, phase):
    """Keep only the innermost KG code location. Never format the exception or its traceback."""
    run_id = uuid.uuid4().hex
    try:
        if __package__:
            from . import chat_models
        else:
            import chat_models
        event = {"time": datetime.now(timezone.utc).isoformat(), "run_id": run_id, "phase": phase,
                 "category": chat_models._safe_exception_class(error) or "unexpected"}
        trace = error.__traceback__
        while trace is not None:
            path = Path(trace.tb_frame.f_code.co_filename)
            if (path.parent == KG_ROOT and trace.tb_frame.f_globals.get("__file__") == str(path)
                    and re.fullmatch(r"(?!test_)[a-z_][a-z0-9_]*\.py", path.name)):
                event["location"] = f"{path.name}:{trace.tb_lineno}"
            trace = trace.tb_next
        log = chat_models.GENERATION_ERROR_LOG.with_name("kg-chat-errors.jsonl")
        saved = chat_models._append_restricted_jsonl(log, event)
    except Exception:
        saved = False
    reference = "오류 기록" if saved else "요청 참조"
    return f"대화 요청을 처리하는 중 내부 오류가 발생했습니다. {reference} {run_id}."


def _chat_sections(answer):
    """Only preview complete, cited paragraphs accepted by ChatService.answer."""
    if answer.get("status") != "completed":
        return
    labels = {item["id"]: item["label"] for item in answer["citations"]
              if item.get("label") and item.get("excerpt")}
    sections = []
    for paragraph in answer["answer"].split("\n\n"):
        ids = dict.fromkeys(re.findall(r"\[(G\d+)\]", paragraph))
        if ids and ids.keys() <= labels.keys() and re.search(r"\[G\d+\]\s*$", paragraph):
            sections.append(dict(text=paragraph, citations=[dict(id=s, label=labels[s]) for s in ids]))
    if not sections:
        return
    # Keep the complete answer in its authored order for citations and exports.
    headline = next((s for s in sections if re.match(
        r"^\*\*(?:결론|핵심 답변?|핵심 요약|종합 판단|흐름 간 접점)\*\*", s["text"])), None)
    if not headline:
        headline = next((s for s in sections if not s["text"].startswith(("**분석 범위**", "**검색 범위**"))),
                        sections[0])
    yield "conclusion", headline
    for part in sections:
        if part is not headline:
            yield "section", part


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

    def _chat_response(self, method, target, body=None, *, inline_graph=False):
        try:
            chat_route_error(method, target)
            if target == "/api/chat/feedback":
                try:
                    payload = feedback.save(self.kg_root, json.loads(body))
                except ValueError:
                    return json_error(400, "평가 형식이나 저장할 질문을 확인해 주세요.")
                except OSError:
                    return json_error(503, "로컬 평가 기록을 저장할 수 없습니다.")
            elif method == "POST" and target == "/api/chat/plan":
                request = json.loads(body)
                if inline_graph:
                    payload = self.chat_service.plan(request, inline_graph=True)
                    if payload.get("provider") == "kg" and payload.get("status") == "completed":
                        paper_refs.enrich(self.papers_root, payload)
                        payload = self.server.outputs.register(request.get("question", ""), payload)
                else:
                    payload = self.chat_service.plan(request)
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
        except Exception as exc:
            if target not in {"/api/chat", "/api/chat/plan"}:
                return json_error(500, "대화 요청을 처리하지 못했습니다.")
            return json_error(500, _chat_failure(exc, "plan" if target == "/api/chat/plan" else "answer"))

    def _stream_answer(self, request, *, planning=False):
        """Send preliminary review matches during planning and verified claims during answering."""
        started = False
        scope = request.get("scope") or {}
        revision = None
        corpus = self.chat_service.corpus

        def emit(event, **data):
            nonlocal started
            if event != "error":
                corpus.check_revision(scope, revision)
            if scope.get("snapshot_id"):
                data["snapshot_id"] = scope["snapshot_id"]
            line = json.dumps(dict(type=event, **data), ensure_ascii=False, allow_nan=False) + "\n"
            if not started:
                self.send_response(200)
                self.send_header("Content-Type", CHAT_STREAM + "; charset=utf-8")
                self.send_header("Connection", "close")
                self.end_headers()
                started = True
            self.wfile.write(line.encode("utf-8"))
            self.wfile.flush()

        def evidence(citations):
            # This hook runs after scope and plan validation, before the answer model.
            # Do not forward raw sources, attached documents, prompts or credentials.
            papers = [item for item in citations if item.get("kind") == "paper"]
            labels = [{"id": p["id"], "label": p["label"][:300]} for p in papers if p.get("label")][:5]
            emit("evidence", paper_count=len(papers), first=labels[0] if labels else None, papers=labels)

        def candidates(citations):
            # Only public review excerpts selected by GraphCorpus, never
            # prompt text, attached files, source JSON or model output.
            papers = []
            for item in citations:
                if item.get("kind") != "paper" or not item.get("label"):
                    continue
                paper = {"label": item["label"][:300]}
                text = item.get("excerpt")
                if text:
                    paper["excerpt"] = text if len(text) <= 320 else text[:319] + "…"
                if re.fullmatch(r"/papers/[^/?#]+/index\.html", item.get("url") or ""):
                    paper["url"] = item["url"]
                papers.append(paper)
                if len(papers) == 3:
                    break
            if papers:
                emit("candidates", papers=papers)

        try:
            if not isinstance(scope, dict):
                raise ChatError(400, "그래프 범위를 확인해 주세요.")
            revision = corpus.revision(scope)
            if planning:
                result = self.chat_service.plan(request, on_candidates=candidates,
                    inline_graph=self.headers.get("Prefer") == "return=representation")
                if result.get("provider") == "kg" and result.get("status") == "completed":
                    paper_refs.enrich(self.papers_root, result)
                    result = self.server.outputs.register(request.get("question", ""), result)
                emit("complete", result=result)
                return
            answer = self.chat_service.answer(request, on_evidence=evidence)
            for event, fields in _chat_sections(answer):
                emit(event, **fields)
            paper_refs.enrich(self.papers_root, answer)
            corpus.check_revision(scope, revision, inputs=True)
            result = self.server.outputs.register(request.get("question", ""), answer)
            emit("complete", result=result)
            return
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            return  # Never retry a provider call after a disconnect.
        except ChatError as exc:
            status, message = exc.status, str(exc)
        except Exception as exc:
            status, message = 500, _chat_failure(exc, "plan" if planning else "answer")
        try:
            if started:
                emit("error", status=status, error=message)
            else:
                with self._bridge_response(json_error(status, message)) as stream:
                    self.copyfile(stream, self.wfile)
        except (ConnectionError, socket.timeout):
            return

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
        is_peer = self.path == peer_bridge.ROUTE
        is_refresh = self.path == refresh.ROUTE
        is_export = self.path in chat_export.ROUTES
        is_files = self.path.startswith("/api/chat/files")
        is_chat = self.path.startswith("/api/chat")
        is_output = self.path in answer_service.ROUTES
        limit = answer_service.MAX_EXPORT if self.path == "/api/answers/hwpx" else MAX_REQUEST_BYTES
        if self.path == "/api/chat/files/upload":
            limit = chat_files.MAX_UPLOAD_BODY
        if is_export:
            limit = chat_export.REQUEST_LIMITS[self.path]
        error = self._origin_error()
        if self.path == "/api/chat/feedback":
            limit = min(limit, 32768)
            if not self.headers.get("Origin") and self.headers.get("Sec-Fetch-Site") != "same-origin":
                error = json_error(403, "KG 대화창에서만 평가할 수 있습니다.")
        if not error and not is_output:
            if is_export:
                if not self.headers.get("Origin"):
                    error = json_error(403, "KG 대화창에서 직접 내보내기를 실행해 주세요.")
            elif is_refresh:
                limit = 64
                if not self.headers.get("Origin"):
                    error = json_error(403, "이 컴퓨터의 KG 화면에서 그래프를 갱신해 주세요.")
            elif is_peer:
                limit = 64
                if not self.headers.get("Origin"):
                    error = json_error(403, "이 컴퓨터의 KG 화면에서 동기화를 시작해 주세요.")
            elif is_files:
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
        elif is_export:
            response = self.server.chat_exports.request(self.path, json.loads(body))
        elif is_refresh:
            if json.loads(body):
                response = json_error(400, "그래프 갱신 요청에는 별도 설정을 보낼 수 없습니다.")
            else:
                status, payload = self.server.refresh.request()
                response = BridgeResponse(status, json.dumps(payload, ensure_ascii=False).encode(),
                                          {"Content-Type": "application/json; charset=utf-8"})
        elif is_peer:
            response = (json_error(400, "동기화 요청에는 별도 설정을 보낼 수 없습니다.") if json.loads(body)
                        else self._peer_response(start=True))
        elif is_output:
            response = self.server.outputs.request(self.path, json.loads(body))
        elif is_files:
            response = self._chat_files_response(body)
        elif (self.path in {"/api/chat", "/api/chat/plan"}
              and self.headers.get("Accept", "").strip().lower() == CHAT_STREAM
              and isinstance(self.chat_service, ChatService)):
            return self._stream_answer(json.loads(body), planning=self.path == "/api/chat/plan")
        elif is_chat:
            response = self._chat_response("POST", self.path, body,
                                           inline_graph=self.headers.get("Prefer") == "return=representation")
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
        first = parts[0].casefold() if parts else ""
        if parts and parts[0] == "papers":
            parts = parts[1:]
            if not parts or parts[0].startswith("_"):
                raise ValueError("a paper directory is required")
            root = self.papers_root
        elif first in {"snapshots", "current.json"}:
            raise ValueError("only the active graph is served")
        elif first == "views" or first.removesuffix(".gz") in GRAPH_ASSETS:
            root = snapshots.resolve(root)
        path = root.joinpath(*parts).resolve()
        if not path.is_relative_to(root):
            raise ValueError("path escapes the served directory")
        if path.is_dir():
            path = (path / "index.html").resolve()
            if not path.is_relative_to(root):
                raise ValueError("index escapes the served directory")
        return path

    @staticmethod
    def _kg_json(payload):
        return BridgeResponse(200, json.dumps(payload, ensure_ascii=False).encode(),
                              {"Content-Type": "application/json; charset=utf-8"})

    def _peer_response(self, *, start=False):
        status, payload = self.server.peer.request(start=start)
        return BridgeResponse(status, json.dumps(payload, ensure_ascii=False).encode(),
                              {"Content-Type": "application/json; charset=utf-8"})

    def _edge_response(self):
        try:
            args = parse_qs(urlsplit(self.path).query, strict_parsing=True,
                            keep_blank_values=True, max_num_fields=3)
            if set(args) != {"snapshot_id", "source", "target"} or not all(v[0] for v in args.values()):
                raise ValueError("Invalid arguments")
            result = graph_store.evidence(self.kg_root, args["snapshot_id"][0],
                                          args["source"][0], args["target"][0])
            return self._kg_json(result)
        except LookupError:
            return json_error(409, "그래프 버전이 변경됐습니다. 새로고침 후 다시 선택해 주세요.")
        except ValueError:
            return json_error(400, "그래프 버전과 두 노드의 ID를 확인해 주세요.")
        except (OSError, graph_store.sqlite3.Error):
            return json_error(503, "연결 근거를 불러올 수 없습니다.")

    def _snapshot_response(self):
        try:
            folder = snapshots.resolve(self.kg_root)
            status = snapshots.freshness(self.kg_root, self.papers_root / "_papers_index.json",
                                         self.papers_root.parent.parent / ".cache/bibliography.sqlite3")
            if folder != snapshots.resolve(self.kg_root):
                status = "stale"
            version = folder.name if folder != self.kg_root else None
        except (OSError, ValueError):
            status, version = "unavailable", None
        return self._kg_json({"status": status, "snapshot_id": version})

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
            if route in chat_export.ROUTES:
                return self._bridge_response(json_error(405, "대화 내보내기는 KG 대화창의 POST 요청만 허용합니다."))
            if self.path == peer_bridge.ROUTE:
                return self._bridge_response(self._peer_response())
            if route == "/api/kg/edges":
                return self._bridge_response(self._edge_response())
            if route.startswith("/api/kg/"):
                return self._bridge_response(json_error(404, "알 수 없는 그래프 요청입니다."))
            if route.startswith("/api/chat/files"):
                status = 405 if self.path in chat_files.ROUTES else 404
                return self._bridge_response(json_error(status, "파일 첨부 API는 KG 대화창의 POST 요청만 허용합니다."))
            if route.startswith("/api/chat"):
                return self._bridge_response(self._chat_response(self.command, self.path))
            return self._bridge_response(self.report_bridge.request(self.command, self.path))
        if route == "/snapshot-status.json":
            return self._bridge_response(self._snapshot_response())
        if route == "/healthz":
            from io import BytesIO

            body = json.dumps({"app": APP, "kg_root": str(self.kg_root), "snapshot_routing": True, "answer_stream": True}).encode()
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
            try:
                compressed = path.with_name(path.name + ".gz").resolve()
                if compressed == path.with_name(path.name + ".gz"):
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


class KnowledgeGraphServer(ThreadingHTTPServer):
    # Chromium can open more than the Python 3.12 default of five connections
    # at once on a reload. Keep the graph and chat scripts in the same queue.
    request_queue_size = 64


def create_server(port: int = 8888, *, kg_root=KG_ROOT, papers_root=PAPERS_ROOT,
                  report_upstream=DEFAULT_UPSTREAM, report_timeout=25, chat_service=None):
    from functools import partial

    bridge = ReportBridge(report_upstream, timeout=report_timeout)
    chat_service = chat_service or ChatService(kg_root, papers_root)
    handler = partial(KnowledgeGraphHandler, kg_root=Path(kg_root), papers_root=Path(papers_root),
                      report_bridge=bridge, chat_service=chat_service)
    server = KnowledgeGraphServer(("127.0.0.1", port), handler)
    server.peer = peer_bridge.PeerBridge()
    server.refresh = refresh.RefreshService(kg_root, papers_root)
    server.chat_exports = chat_export.ChatExportService(papers_root)
    server.chat_service = chat_service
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
            if not health.get("answer_stream") or (not health.get("snapshot_routing") and (kg_root / "current.json").exists()):
                return "legacy"
            return "running"
    except (OSError, URLError, ValueError, AttributeError):
        pass
    # Recognize the old static KG server, but never stop it or any unknown server.
    try:
        metadata = json.loads((snapshots.resolve(kg_root) / "metadata.json").read_text(encoding="utf-8"))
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
    from threading import Thread

    def warm_search():
        try:
            server.chat_service.corpus.prepare_search()
        except (OSError, ValueError, ChatError):
            print("검색 색인을 미리 읽지 못해 첫 질문에서 다시 확인합니다.", file=sys.stderr)

    Thread(target=warm_search, name="kg-search", daemon=True).start()
    # Resume only an explicitly enabled intake.
    if (KG_ROOT.parent / ".cache/auto-review/state.json").is_file():
        import subprocess
        try:
            subprocess.Popen([sys.executable, "-B", str(KG_ROOT.parent / "scripts/auto_review_service.py"), "ensure"])
        except OSError:
            print("자동 리뷰 감시를 시작하지 못했습니다.", file=sys.stderr)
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
    sys.path.insert(0, str(KG_ROOT.parent))
    sys.path.insert(0, str(KG_ROOT.parent / "pipeline"))
    from _env_guard import force_py312

    force_py312()
    raise SystemExit(main())
