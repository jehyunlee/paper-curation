#!/usr/bin/env python3
"""Build the offline Deep Research index next to a published one.

The published ``docs/<topic>/_search_index.json`` is embedded with Gemini, so
its reader queries need the network. This script re-embeds the *same* chunks
with the local Ollama model (``lib.local_embed``) and writes

  docs/<topic>/_search_index.offline.json
  docs/<topic>/_search_index_offline_emb.bin

The topic page prefers this pair when it is opened from loopback
(``serve_local.py``), and ``serve_local`` embeds the query with the same local
model. Both files are listed in ``docs/.assetsignore`` and never deploy.

The source index may be hybrid or BM25; only its chunks are used. Vectors are
cached per chunk text in ``.cache/offline_embeddings.sqlite`` and shared by all
topics, so embedding ``_cross`` first makes every topic build a cache hit and
a refresh after new reviews only embeds the new chunks. The cache is committed
batch by batch, so an interrupted build resumes where it stopped. An index
already built from the current source is left as is, and a source rewritten
while a build was embedding restarts that build, so an older snapshot never
overwrites a newer index.

Review view refreshes and the curate pipeline run ``--refresh`` right after
rebuilding the published indexes, because loopback pages prefer the offline
index and would otherwise silently miss the new papers (see
``refresh_offline_index``).

Usage:
  python pipeline/build_offline_index.py --topic _cross
  python pipeline/build_offline_index.py --topic ai4s --topic scisci
  python pipeline/build_offline_index.py --all
  python pipeline/build_offline_index.py --refresh --topic scisci --topic _cross
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE_DIR))
from build_search_index import _atomic_write_bytes, _atomic_write_json, quantize_int8_l2  # noqa: E402
from config_loader import DOCS_DIR  # noqa: E402
from lib.local_embed import (LOCAL_EMBED_DIM, LOCAL_EMBED_MODEL, embed_texts,  # noqa: E402
                             local_model_available)

SOURCE_NAME = "_search_index.json"
OFFLINE_NAME = "_search_index.offline.json"
OFFLINE_BIN = "_search_index_offline_emb.bin"
CACHE_PATH = PIPELINE_DIR.parent / ".cache" / "offline_embeddings.sqlite"
BATCH = 32
SOURCE_CHANGE_RETRIES = 3


def _text_sha(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}@{LOCAL_EMBED_DIM}\n{text}".encode("utf-8")).hexdigest()


def _open_cache(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS emb (sha TEXT PRIMARY KEY, vec BLOB NOT NULL)")
    return conn


def _cached(conn: sqlite3.Connection, shas: list[str]) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for i in range(0, len(shas), 900):
        part = shas[i:i + 900]
        rows = conn.execute(
            f"SELECT sha, vec FROM emb WHERE sha IN ({','.join('?' * len(part))})", part)
        found.update(rows)
    return found


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _current_index(topic_dir: Path, source_sha: str, model: str) -> dict | None:
    """The existing offline index when it was built from this exact source."""
    path, blob = topic_dir / OFFLINE_NAME, topic_dir / OFFLINE_BIN
    if not path.is_file() or not blob.is_file():
        return None
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (isinstance(current, dict) and current.get("source_index_sha256") == source_sha
            and current.get("model") == model
            and blob.stat().st_size == LOCAL_EMBED_DIM * current.get("count", -1)):
        return current
    return None


def _embed_source(topic: str, source: dict, *, cache_path: Path, embed, model: str) -> tuple[dict, bytes]:
    chunks = source.get("chunks")
    if not isinstance(chunks, list) or not chunks or not isinstance(source.get("papers"), dict):
        raise SystemExit(f"[offline] {topic}: chunks/papers 가 없는 인덱스입니다")
    texts = [c.get("text") for c in chunks]
    if not all(isinstance(t, str) and t for t in texts):
        raise SystemExit(f"[offline] {topic}: 텍스트가 빈 chunk 가 있습니다")

    shas = [_text_sha(model, t) for t in texts]
    conn = _open_cache(Path(cache_path))
    try:
        vectors = _cached(conn, list(dict.fromkeys(shas)))
        missing = {}
        for sha, text in zip(shas, texts):
            if sha not in vectors:
                missing.setdefault(sha, text)
        print(f"[offline] {topic}: {len(chunks)} chunks, {len(missing)} unique texts to embed "
              f"({model}, {LOCAL_EMBED_DIM}d)")
        pending = list(missing.items())
        started = time.time()
        for i in range(0, len(pending), BATCH):
            batch = pending[i:i + BATCH]
            vecs = embed([text for _, text in batch], model=model)
            rows = []
            for (sha, _), vec in zip(batch, vecs):
                if len(vec) != LOCAL_EMBED_DIM:
                    raise SystemExit(f"[offline] {topic}: 임베딩 차원 {len(vec)} != {LOCAL_EMBED_DIM}")
                blob = quantize_int8_l2(vec)
                vectors[sha] = blob
                rows.append((sha, blob))
            conn.executemany("INSERT OR REPLACE INTO emb (sha, vec) VALUES (?, ?)", rows)
            conn.commit()
            done = i + len(batch)
            rate = done / max(time.time() - started, 1e-9)
            print(f"[offline] {topic}: {done}/{len(pending)} ({rate:.1f}/s, "
                  f"ETA {(len(pending) - done) / rate:.0f}s)", flush=True)
    finally:
        conn.close()

    blob = b"".join(vectors[sha] for sha in shas)
    if len(blob) != LOCAL_EMBED_DIM * len(chunks):
        raise SystemExit(f"[offline] {topic}: 사이드카 크기 불일치")
    out = {k: v for k, v in source.items() if k not in ("chunks", "papers")}
    out.update({
        "retrieval_mode": "hybrid",
        "model": model,
        "dim": LOCAL_EMBED_DIM,
        "quant": "int8-l2norm",
        "count": len(chunks),
        "emb_file": OFFLINE_BIN,
        "built_at": int(time.time()),
        "papers": source["papers"],
        "chunks": [{"slug": c["slug"], "section": c["section"], "text": c["text"], "text_sha": sha}
                   for c, sha in zip(chunks, shas)],
    })
    return out, blob


def build_offline_index(topic: str, *, docs_dir: Path = DOCS_DIR, cache_path: Path = CACHE_PATH,
                        embed=embed_texts, model: str = LOCAL_EMBED_MODEL) -> dict:
    """Write the offline index for one topic and return its metadata."""
    topic_dir = Path(docs_dir) / topic
    source_path = topic_dir / SOURCE_NAME
    for _ in range(SOURCE_CHANGE_RETRIES):
        if not source_path.is_file():
            raise SystemExit(f"[offline] {topic}: {SOURCE_NAME} 없음 — build_search_index 를 먼저 실행하세요")
        source_bytes = source_path.read_bytes()
        source_sha = _sha256(source_bytes)
        current = _current_index(topic_dir, source_sha, model)
        if current is not None:
            print(f"[offline] {topic}: up to date ({current['count']} chunks)")
            return current
        out, blob = _embed_source(topic, json.loads(source_bytes), cache_path=cache_path,
                                  embed=embed, model=model)
        if source_path.is_file() and _sha256(source_path.read_bytes()) == source_sha:
            out["source_index_sha256"] = source_sha
            _atomic_write_bytes(topic_dir / OFFLINE_BIN, blob)
            _atomic_write_json(topic_dir / OFFLINE_NAME, out)
            print(f"[offline] {topic}: wrote {OFFLINE_NAME} + {OFFLINE_BIN} ({len(blob) // 1024:,} KB)")
            return out
        print(f"[offline] {topic}: {SOURCE_NAME} changed during the build; rebuilding from the new one")
    raise SystemExit(f"[offline] {topic}: {SOURCE_NAME} kept changing; retry after the writer finishes")


def refresh_offline_index(topic: str, *, docs_dir: Path = DOCS_DIR, available=None,
                          model: str = LOCAL_EMBED_MODEL, **build) -> str:
    """Bring a topic's offline index in step with its just-rebuilt published index.

    Returns ``"built"`` (written or already current) or ``"skipped"``.

    A machine uses offline mode once ``_cross`` (or this topic) has an offline
    index; only then does a refresh embed, and since ``_cross`` holds every
    chunk, only the new chunks miss the cache. Any other machine is skipped,
    so a review never starts the hours-long first ``_cross`` build. A topic
    with an offline index refreshes or fails: left stale, loopback pages would
    silently miss the new papers. A topic without one falls back to the
    current published index, so an unreachable model only skips it.
    """
    has_index = (Path(docs_dir) / topic / OFFLINE_NAME).exists()
    if not has_index and not (Path(docs_dir) / "_cross" / OFFLINE_NAME).exists():
        print(f"[offline] {topic}: 이 컴퓨터는 오프라인 색인을 쓰지 않아 건너뜀 (처음 만들기: --all)")
        return "skipped"
    if not (available or (lambda: local_model_available(model)))():
        if has_index:
            raise SystemExit(f"[offline] {topic}: 로컬 임베딩 모델 {model} 을 쓸 수 없는데 오프라인 색인이 있습니다 — "
                             "Ollama 를 켜고 다시 실행하세요 (그대로 두면 새 논문이 로컬 검색에서 빠집니다)")
        print(f"[offline] {topic}: 로컬 임베딩 모델 {model} 을 쓸 수 없어 건너뜀 (오프라인 색인 없음)")
        return "skipped"
    build_offline_index(topic, docs_dir=docs_dir, model=model, **build)
    return "built"


def _all_topics(docs_dir: Path) -> list[str]:
    topics = sorted(p.parent.name for p in Path(docs_dir).glob(f"*/{SOURCE_NAME}"))
    # _cross is the union of every topic: embedding it first fills the cache.
    return sorted(topics, key=lambda t: t != "_cross")


def main() -> None:
    parser = argparse.ArgumentParser(description="오프라인(로컬 Ollama 임베딩) Deep Research 인덱스 빌드")
    parser.add_argument("--topic", action="append", default=[], help="토픽 (반복 가능, 예: _cross, ai4s)")
    parser.add_argument("--all", action="store_true", help="docs/ 아래 검색 인덱스가 있는 모든 토픽 (_cross 먼저)")
    parser.add_argument("--refresh", action="store_true",
                        help="검색 인덱스 갱신 직후용: 오프라인 색인을 쓰는 컴퓨터에서만 새 chunk 를 임베딩 "
                             "(refresh_offline_index)")
    args = parser.parse_args()
    topics = _all_topics(DOCS_DIR) if args.all else args.topic
    if not topics:
        parser.error("--topic 또는 --all 이 필요합니다")
    for topic in topics:
        if args.refresh:
            refresh_offline_index(topic)
        else:
            build_offline_index(topic)


if __name__ == "__main__":
    from _env_guard import force_py312
    force_py312()
    main()
