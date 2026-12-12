"""Narrow loopback bridge to the existing AI4S report service.

The bridge never imports AI4S, copies its data, starts a server, follows a
redirect, or retries a request. In particular a disconnected POST may already
have started a paid job, so its outcome must be checked before another start.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

DEFAULT_UPSTREAM = "http://127.0.0.1:18765"
MAX_REQUEST_BYTES = 100_000
MAX_STATUS_BYTES = 16 * 1024 * 1024
MAX_REPORT_BYTES = 128 * 1024 * 1024
ROUTES = {
    "/api/research": ({"GET", "HEAD", "POST"}, set()),
    "/api/research/job": ({"GET", "HEAD"}, {"id"}),
    "/api/research/approve": ({"POST"}, set()),
    "/api/research/delete": ({"POST"}, set()),
    "/reports": ({"GET", "HEAD"}, {"dir", "kind"}),
}


@dataclass(frozen=True)
class BridgeResponse:
    status: int
    body: bytes
    headers: dict[str, str]


def json_error(status: int, message: str) -> BridgeResponse:
    return BridgeResponse(status, json.dumps({"error": message}, ensure_ascii=False).encode(), {
        "Content-Type": "application/json; charset=utf-8",
    })


def route_error(method: str, target: str) -> BridgeResponse | None:
    """Validate the complete request target before any upstream connection."""
    try:
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc or parsed.fragment or any(ord(c) < 32 for c in target):
            return json_error(400, "지원하지 않는 요청 주소입니다.")
        if parsed.path not in ROUTES:
            return json_error(404, "지원하지 않는 보고서 API입니다.")
        methods, keys = ROUTES[parsed.path]
        if method not in methods:
            return json_error(405, "이 보고서 API에서 지원하지 않는 요청 방식입니다.")
        query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
        names = [key for key, _ in query]
        if len(names) != len(set(names)) or not set(names).issubset(keys):
            return json_error(400, "지원하지 않는 보고서 요청 매개변수입니다.")
    except ValueError:
        return json_error(400, "보고서 요청 주소를 읽을 수 없습니다.")
    return None


def trusted_host(authority: str, port: int) -> bool:
    """Only this listener's literal loopback names can serve an app origin."""
    if any(c.isspace() for c in authority):
        return False
    try:
        parsed = urlsplit("http://" + authority)
        return (parsed.hostname in {"127.0.0.1", "localhost"}
                and parsed.netloc == authority
                and (parsed.port if parsed.port is not None else 80) == port
                and parsed.username is None and parsed.password is None
                and not parsed.path and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


def request_origin_error(headers, port: int) -> BridgeResponse | None:
    hosts = headers.get_all("Host", [])
    if len(hosts) != 1 or not trusted_host(hosts[0], port):
        return json_error(403, "이 컴퓨터의 KG 주소로 접속해 주세요.")
    origins = headers.get_all("Origin", [])
    if len(origins) > 1:
        return json_error(403, "다른 페이지에서 보낸 요청은 허용하지 않습니다.")
    if origins:
        try:
            origin = urlsplit(origins[0])
            if (origin.scheme != "http" or origin.netloc.lower() != hosts[0].lower()
                    or origin.path or origin.query or origin.fragment):
                return json_error(403, "다른 페이지에서 보낸 요청은 허용하지 않습니다.")
        except ValueError:
            return json_error(403, "요청 출처를 확인할 수 없습니다.")
    sites = headers.get_all("Sec-Fetch-Site", [])
    if len(sites) > 1 or (sites and sites[0] not in {"same-origin", "none"}):
        return json_error(403, "다른 페이지에서 보낸 요청은 허용하지 않습니다.")
    return None


class ReportBridge:
    def __init__(self, upstream: str = DEFAULT_UPSTREAM, *, timeout: float = 25):
        try:
            parsed = urlsplit(upstream)
            host = parsed.hostname
            if host == "localhost":
                host = "127.0.0.1"  # No DNS or proxy environment is involved.
            if (parsed.scheme != "http" or not host or not ipaddress.ip_address(host).is_loopback
                    or parsed.username is not None or parsed.password is not None
                    or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
                    or "?" in upstream or "#" in upstream
                    or any(c.isspace() for c in upstream)):
                raise ValueError
            port = parsed.port if parsed.port is not None else 80
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError as exc:
            raise ValueError("AI4S 보고서 주소는 경로 없는 loopback HTTP 주소여야 합니다.") from exc
        if timeout <= 0:
            raise ValueError("보고서 연결 제한 시간은 양수여야 합니다.")
        self.host, self.port, self.timeout = host, port, timeout
        authority = f"[{host}]" if ":" in host else host
        self.origin = f"http://{authority}:{port}"

    def request(self, method: str, target: str, body: bytes | None = None) -> BridgeResponse:
        if error := route_error(method, target):
            return error
        is_api = urlsplit(target).path.startswith("/api/")
        limit = MAX_STATUS_BYTES if is_api else MAX_REPORT_BYTES
        headers = {"Accept": "application/json" if is_api else "*/*", "Connection": "close"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": self.origin})
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            # AI4S implements GET, not HEAD. Reading the safe GET here gives
            # HEAD the same metadata; the outer handler suppresses its body.
            connection.request("GET" if method == "HEAD" else method, target, body=body, headers=headers)
            response = connection.getresponse()
            if 300 <= response.status < 400:
                return json_error(502, "AI4S 보고서 서버가 다른 주소로 연결을 요청했습니다. 서버 주소를 확인해 주세요.")
            content = response.read(limit + 1)
            if len(content) > limit:
                return json_error(502, "AI4S 보고서 응답이 너무 커서 읽을 수 없습니다.")
            content_type = response.getheader("Content-Type", "application/octet-stream")
            if is_api:
                try:
                    decoded = json.loads(content)
                    if not isinstance(decoded, dict):
                        raise ValueError
                except (ValueError, UnicodeError, RecursionError):
                    status = response.status if response.status >= 400 else 502
                    return json_error(status, "AI4S 보고서 응답을 읽지 못했습니다. 작업 상태를 다시 확인해 주세요.")
                content_type = "application/json; charset=utf-8"
            elif response.status >= 400:
                return json_error(response.status, "AI4S에서 보고서 파일을 찾거나 읽지 못했습니다.")
            elif not content:
                return json_error(502, "AI4S 보고서 파일이 비어 있습니다.")
            elif content_type.split(";")[0].strip().lower() not in {
                "application/hwp+zip", "application/octet-stream", "text/plain",
            }:
                return json_error(502, "AI4S 보고서 다운로드 형식이 올바르지 않습니다.")
            forwarded = {"Content-Type": content_type}
            disposition = response.getheader("Content-Disposition")
            if disposition and not any(c in disposition for c in "\r\n"):
                forwarded["Content-Disposition"] = disposition
            if any(c in content_type for c in "\r\n"):
                return json_error(502, "AI4S 보고서 응답 형식이 올바르지 않습니다.")
            return BridgeResponse(response.status, content, forwarded)
        except (OSError, http.client.HTTPException) as exc:
            status = 504 if isinstance(exc, (TimeoutError, socket.timeout)) else 503
            message = "AI4S KG 보고서 서버에 연결하지 못했습니다. AI4S KG 서버가 실행 중인지 확인해 주세요."
            if method == "POST":
                message += " 요청이 이미 접수되었을 수 있으니, 중복 실행 전에 작업 목록을 확인해 주세요."
            return json_error(status, message)
        finally:
            connection.close()
