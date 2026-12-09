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
batch by batch, so an interrupted build resumes where it stopped.

Usage:
  python pipeline/build_offline_index.py --topic _cross
  python pipeline/build_offline_index.py --topic ai4s --topic scisci
  python pipeline/build_offline_index.py --all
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
from lib.local_embed import LOCAL_EMBED_DIM, LOCAL_EMBED_MODEL, embed_texts  # noqa: E402

SOURCE_NAME = "_search_index.json"
OFFLINE_NAME = "_search_index.offline.json"
OFFLINE_BIN = "_search_index_offline_emb.bin"
CACHE_PATH = PIPELINE_DIR.parent / ".cache" / "offline_embeddings.sqlite"
BATCH = 32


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


def build_offline_index(topic: str, *, docs_dir: Path = DOCS_DIR, cache_path: Path = CACHE_PATH,
                        embed=embed_texts, model: str = LOCAL_EMBED_MODEL) -> dict:
    """Write the offline index for one topic and return its metadata."""
    topic_dir = Path(docs_dir) / topic
    source_path = topic_dir / SOURCE_NAME
    if not source_path.is_file():
        raise SystemExit(f"[offline] {topic}: {SOURCE_NAME} 없음 — build_search_index 를 먼저 실행하세요")
    source_bytes = source_path.read_bytes()
    source = json.loads(source_bytes)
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
        "source_index_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "built_at": int(time.time()),
        "papers": source["papers"],
        "chunks": [{"slug": c["slug"], "section": c["section"], "text": c["text"], "text_sha": sha}
                   for c, sha in zip(chunks, shas)],
    })
    _atomic_write_bytes(topic_dir / OFFLINE_BIN, blob)
    _atomic_write_json(topic_dir / OFFLINE_NAME, out)
    print(f"[offline] {topic}: wrote {OFFLINE_NAME} + {OFFLINE_BIN} ({len(blob) // 1024:,} KB)")
    return out


def _all_topics(docs_dir: Path) -> list[str]:
    topics = sorted(p.parent.name for p in Path(docs_dir).glob(f"*/{SOURCE_NAME}"))
    # _cross is the union of every topic: embedding it first fills the cache.
    return sorted(topics, key=lambda t: t != "_cross")


def main() -> None:
    parser = argparse.ArgumentParser(description="오프라인(로컬 Ollama 임베딩) Deep Research 인덱스 빌드")
    parser.add_argument("--topic", action="append", default=[], help="토픽 (반복 가능, 예: _cross, ai4s)")
    parser.add_argument("--all", action="store_true", help="docs/ 아래 검색 인덱스가 있는 모든 토픽 (_cross 먼저)")
    args = parser.parse_args()
    topics = _all_topics(DOCS_DIR) if args.all else args.topic
    if not topics:
        parser.error("--topic 또는 --all 이 필요합니다")
    for topic in topics:
        build_offline_index(topic)


if __name__ == "__main__":
    from _env_guard import force_py312
    force_py312()
    main()
