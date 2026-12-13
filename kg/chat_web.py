"""Opt-in, per-question Exa retrieval. No local graph text or history is sent to search."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _results(query, key):
    body = {"query":query, "type":"auto", "numResults":6,
            "contents":{"highlights":{"maxCharacters":800}, "text":{"maxCharacters":1200}}}
    request = Request("https://api.exa.ai/search", data=json.dumps(body).encode(),
                      headers={"Content-Type":"application/json", "x-api-key":key})
    with build_opener(_NoRedirect()).open(request,timeout=10) as response:
        data = response.read(512001)
    if len(data)>512000:
        raise ValueError("oversize")
    return json.loads(data)["results"]


def _clean(value):
    return " ".join(value.split()) if isinstance(value,str) else ""


def search(question):
    result = {"status":"unavailable","items":[],"retrieved":datetime.now(timezone.utc).date().isoformat()}
    key = os.getenv("EXA_API_KEY")
    if not key:
        return dict(result, message="Exa 검색 키가 설정되지 않아 웹 검색을 생략했습니다.")
    try:
        rows = _results(question, key)
        if not isinstance(rows,list):
            raise ValueError
        seen = set()
        for row in rows:
            if not isinstance(row,dict):
                continue
            link, title = _clean(row.get("url")), _clean(row.get("title"))
            try:
                url = urlsplit(link)
                if (url.scheme not in {"https","http"} or not url.hostname or url.username or
                        len(link)>2048 or "\\" in link or " " in link or not title):
                    continue
            except ValueError:
                continue
            tag = url._replace(fragment="").geturl().rstrip("/")
            highlights = row.get("highlights")
            text = _clean(" ".join(_clean(v) for v in highlights)) if isinstance(highlights,list) else ""
            text = text or _clean(row.get("text"))
            if tag in seen or not text:
                continue
            seen.add(tag)
            date = _clean(row.get("publishedDate"))[:10]
            result["items"].append(dict(id=f"W{len(seen)}", label=title[:360], url=link,
                                        date=date if re.fullmatch(r"\d{4}-\d{2}-\d{2}",date) else "",
                                        excerpt=text[:1200]))
            if len(seen)==5:
                break
    except Exception:
        # Neither remote errors nor credentials belong in chat or logs.
        return dict(result, items=[], message="웹 검색에 연결하지 못했습니다. KG 검색 결과만 표시합니다.")
    if not seen:
        return dict(result, status="empty", message="활용할 수 있는 웹 검색 결과가 없습니다.")
    return dict(result,status="ok",message="웹 검색 결과입니다. 소장 논문 집계에서 제외했습니다.")


def task(question, items):
    return dict(question=question,sources=[dict(id=i["id"],title=i["label"],text=i["excerpt"]) for i in items])


def attach(web, claims):
    """Only attach Korean notes backed by a literal quotation from the matching search result."""
    items = {item["id"]:item for item in web["items"]}
    for claim in claims if isinstance(claims,list) else []:
        if not isinstance(claim,dict):
            continue
        sid, text, quote = (claim.get(k) for k in ("source_id","text","quote"))
        if not all(isinstance(v,str) and v.strip() for v in (sid,text,quote)):
            continue
        if (sid in items and quote in items[sid]["excerpt"] and len(quote.strip())>=6
                and len(text)<1100 and re.search("[가-힣]",text) and "summary" not in items[sid]
                and not re.search(r"\[[GW]\d+\]|https?://|…|\.{3}",text)):
            items[sid].update(summary=text.strip(),quote=quote)
    if not any("summary" in item for item in items.values()):
        web["message"]="인용을 대조할 수 있는 요약이 없어 웹 검색 원문 발췌를 표시합니다."
