"""Per-topic paper embedding model: SPECTER2 (default) or SPECTER3.

Every embedding consumer (topic_modeling, classify_papers,
refresh_paper_connections) asks this module for the model of a topic, so one
topic can move to SPECTER3 while the others keep their SPECTER2 vectors,
bundles and connections. The chosen model's tag is stored in the embedding
cache and the HDBSCAN bundle; a tag mismatch still invalidates them.

config.json::

    "embedding_models": {"scisci": "specter3-base"}

Unlisted topics use SPECTER2. Both models run locally (MPS/CPU); SPECTER3 is
downloaded from Hugging Face once into the shared HF cache.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

_PIPELINE_DIR = Path(__file__).resolve().parent.parent
if str(_PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_DIR))

SPECTER2 = "specter2"
# Ai2 SPECTER3 dense models: one L2-normalised vector per paper, no instruction
# for paper-to-paper similarity. base = Qwen3 0.6B, 1,024 dims, 4,096 tokens.
SPECTER3_MODELS = {
    "specter3-base": {"repo": "allenai/specter3-base", "dim": 1024, "max_seq": 4096},
    "specter3-small": {"repo": "allenai/specter3-small", "dim": 640, "max_seq": 4096},
    "specter3-large": {"repo": "allenai/specter3-large", "dim": 2560, "max_seq": 4096},
}
MODELS = (SPECTER2, *SPECTER3_MODELS)


def model_for_topic(topic: str) -> str:
    from config_loader import load_config
    chosen = (load_config().get("embedding_models") or {}).get(topic, SPECTER2)
    if chosen not in MODELS:
        raise ValueError(f"unknown embedding model for topic {topic!r}: {chosen!r} "
                         f"(expected one of {', '.join(MODELS)})")
    return chosen


def embed_tag(topic: str) -> str:
    """The tag written into caches and bundles built for ``topic``."""
    model = model_for_topic(topic)
    if model == SPECTER2:
        from lib import specter2_embed
        return specter2_embed.EMBED_TAG
    return f"{model}_last_token"


def embed_dim(topic: str) -> int:
    model = model_for_topic(topic)
    return 768 if model == SPECTER2 else SPECTER3_MODELS[model]["dim"]


_SPECTER3_STATE: dict[str, object] = {}


def _load_specter3(model: str):
    if model in _SPECTER3_STATE:
        return _SPECTER3_STATE[model]
    import torch
    from sentence_transformers import SentenceTransformer
    spec = SPECTER3_MODELS[model]
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"[paper_embeddings] loading {spec['repo']} on {device}", flush=True)
    encoder = SentenceTransformer(spec["repo"], device=device)
    encoder.max_seq_length = spec["max_seq"]
    _SPECTER3_STATE[model] = encoder
    return encoder


def embed_texts(topic: str, texts, batch_size: int = 16) -> np.ndarray:
    """Embed paper texts with the topic's model → float32 (N, dim)."""
    texts = list(texts)
    model = model_for_topic(topic)
    if model == SPECTER2:
        from lib import specter2_embed
        return specter2_embed.embed_texts(texts)
    if not texts:
        return np.zeros((0, SPECTER3_MODELS[model]["dim"]), dtype=np.float32)
    encoder = _load_specter3(model)
    batch = [t if (t and t.strip()) else " " for t in texts]
    vectors = encoder.encode(batch, batch_size=batch_size, normalize_embeddings=True,
                             show_progress_bar=False, convert_to_numpy=True)
    return np.asarray(vectors, dtype=np.float32)
