"""Offline Deep Research embeddings through the local Ollama runtime.

The published search index is embedded with Google ``gemini-embedding-001``,
which needs the network for every reader query. The offline variant embeds the
same chunks with ``qwen3-embedding`` served by Ollama on loopback, so retrieval
keeps working without internet access.

Qwen3-Embedding is Matryoshka-trained: the leading dimensions carry the most
information. Vectors are truncated to ``LOCAL_EMBED_DIM`` and re-normalised,
which keeps the browser sidecar the same size as the Gemini one (768 int8
bytes per chunk). Documents are embedded as-is; queries carry the retrieval
instruction the model was trained with. Both sides must use this module so
the two halves of the vector space always match.
"""
from __future__ import annotations

import json
import math
import os
from urllib.parse import urlparse
from urllib.request import Request, urlopen

LOCAL_EMBED_MODEL = "qwen3-embedding:4b-q8_0"
LOCAL_EMBED_DIM = 768
QUERY_INSTRUCTION = (
    "Given a research question, retrieve passages from academic paper "
    "reviews that answer it"
)


class LocalEmbedError(RuntimeError):
    """The local embedding runtime is unreachable or returned bad vectors."""


def ollama_url() -> str:
    url = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
    if urlparse(url).hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise LocalEmbedError("Ollama endpoint must be loopback")
    return url.rstrip("/")


def local_model_available(model: str = LOCAL_EMBED_MODEL, *, timeout: float = 3) -> bool:
    """Whether Ollama answers on loopback and has ``model`` pulled."""
    try:
        with urlopen(ollama_url() + "/api/tags", timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, LocalEmbedError):
        return False
    models = payload.get("models") if isinstance(payload, dict) else None
    return any(isinstance(m, dict) and m.get("name") == model for m in models or [])


def unload_for_generation() -> bool:
    """Evict only our resident embedding model after oMLX refuses a load."""
    try:
        url = ollama_url()
        with urlopen(url + "/api/ps", timeout=3) as response:
            models = json.load(response)["models"]
        if not any(m["name"] == LOCAL_EMBED_MODEL for m in models):
            return False
        body = json.dumps({"model": LOCAL_EMBED_MODEL, "keep_alive": 0, "stream": False}).encode()
        request = Request(url + "/api/generate", data=body, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=10) as response:
            return json.load(response)["done_reason"] == "unload"
    except (OSError, ValueError, KeyError, TypeError, LocalEmbedError):
        return False


def query_text(question: str) -> str:
    """Wrap a reader question in the Qwen3-Embedding query instruction."""
    return f"Instruct: {QUERY_INSTRUCTION}\nQuery: {question}"


def truncate_normalize(vec, dim: int = LOCAL_EMBED_DIM) -> list[float]:
    """Keep the leading ``dim`` Matryoshka dimensions and L2-normalise them."""
    if len(vec) < dim:
        raise LocalEmbedError(f"embedding has {len(vec)} dimensions, need {dim}")
    head = [float(v) for v in vec[:dim]]
    if not all(math.isfinite(v) for v in head):
        raise LocalEmbedError("embedding contains non-finite values")
    norm = math.sqrt(sum(v * v for v in head))
    if norm == 0:
        raise LocalEmbedError("embedding is a zero vector")
    return [v / norm for v in head]


def embed_texts(texts: list[str], *, model: str = LOCAL_EMBED_MODEL,
                timeout: float = 600) -> list[list[float]]:
    """Embed ``texts`` in one Ollama request; returns truncated unit vectors."""
    if not texts:
        return []
    body = json.dumps({"model": model, "input": texts, "keep_alive": "30m"}).encode("utf-8")
    request = Request(ollama_url() + "/api/embed", data=body,
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except OSError as exc:
        raise LocalEmbedError(f"Ollama embed request failed: {exc}") from exc
    vectors = payload.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise LocalEmbedError("Ollama returned a mismatched embedding batch")
    return [truncate_normalize(v) for v in vectors]


def embed_query(question: str, *, model: str = LOCAL_EMBED_MODEL) -> list[float]:
    """Embed one reader question with the retrieval instruction."""
    return embed_texts([query_text(question)], model=model, timeout=120)[0]
