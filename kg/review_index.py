"""Publish local KG text for every registered review, independent of API embeddings."""
from pathlib import Path
import hashlib
import json
import os
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def build(root=ROOT):
    sys.path.insert(0, str(root / "pipeline"))
    import build_search_index
    from build_search_index import parse_review, textmd_high_signal_chunks

    papers = root / "docs/papers"
    if Path(build_search_index.PAPERS_DIR).resolve() != papers.resolve():
        raise ValueError("KG review source does not match the active corpus")
    output = root / ".cache/kg-peer/text.json"
    if output.is_symlink():
        raise ValueError("unsafe KG text index")
    output.parent.mkdir(parents=True, exist_ok=True)
    entries = json.loads((papers / "_papers_index.json").read_bytes())
    try:
        previous = json.loads(output.read_bytes()) if output.is_file() else {}
    except ValueError:
        previous = {}
    version = "kg-review-v1"
    records, changed = {}, 0
    for entry in entries:
        s = entry["slug"]
        if not s or s.startswith(".") or Path(s).name != s or (papers / s).is_symlink():
            raise ValueError("invalid review path")
        md = papers / s / "review.md"
        text = md.with_name("text.md")
        if md.is_symlink() or text.is_symlink():
            raise ValueError("unsafe review input")
        if not md.is_file():
            raise ValueError(f"missing review: {s}")
        body = md.read_bytes()
        fingerprint = [version, hashlib.sha256(body).hexdigest(),
                       hashlib.sha256(text.read_bytes()).hexdigest() if text.is_file() else ""]
        last = previous.get(s, {})
        if last.get("fingerprint") == fingerprint and last.get("chunks"):
            records[s] = last
            continue
        data = parse_review(md, s, include_source_text=False, include_personal_notes=False) or {}
        chunks = [[ch["section"], ch["text"]] for ch in data.get("chunks", []) if ch.get("text")]
        if not chunks:
            clean = body.decode("utf-8").strip()
            if not clean:
                raise ValueError(f"empty review: {s}")
            chunks = [["Review", clean[:6000]]]
        if text.is_file():
            chunks.extend([f"Detail ({i})", t] for i, t in enumerate(textmd_high_signal_chunks(s), 1))
        records[s] = {"fingerprint": fingerprint, "chunks": chunks,
                      "meta": {key: data.get(key, "") for key in ("arxiv", "journal", "doi")}}
        changed += 1
    if changed or previous.keys() != records.keys() or not output.exists():
        fd, temp = tempfile.mkstemp(dir=output.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(records, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, output)
        finally:
            Path(temp).unlink(missing_ok=True)
    print(f"kg text: {len(records)} reviews, {changed} refreshed")


if __name__ == "__main__":
    os.environ["SKIP_ZOTERO_KEYS"] = "1"
    build()
