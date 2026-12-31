"""Retire generated review ratings in this checkout. Defaults to read-only.

Run with --apply after checking the dry-run counts. Do not republish or embed.
Old files go under .cache/ with their original relative paths and timestamps.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

from lib import corpus_store
from lib.retire_evaluation_index import migrate_search, snapshot_search
from lib.retire_evaluation_topics import migrate_topics
from lib.review_sections import without_evaluation

ROOT = Path(__file__).resolve().parents[1]
_SECTION = re.compile(r'<div class="section-box"><h2>Evaluation</h2>')
_DIV = re.compile(r"</?div\b[^>]*>")
_BADGE_CSS = re.compile(r"^\.eval-badges? \{[^{}\r\n]*\}[ \t]*\r?\n?", re.M)
_AUDIO = re.compile(r"^window\._AUDIO\s*=\s*", re.M)


def clean_page(page: str) -> str:
    """Keep local links, connection panels, scripts and figure data as generated."""
    def section_end(start):
        depth = 1
        for tag in _DIV.finditer(page, start):
            depth += -1 if tag[0].startswith("</") else 1
            if depth == 0:
                return tag.end()
        raise ValueError("Unclosed Evaluation section in generated HTML")

    for match in reversed(list(_SECTION.finditer(page))):
        end = section_end(match.end())
        section = page[match.end():end]
        if ('class="eval-badges"' in section or
                all(marker in section for marker in ("Novelty", "Technical Soundness", "Overall", "총평"))):
            page = page[:match.start()] + page[end:].removeprefix("\r").removeprefix("\n")
    page = _BADGE_CSS.sub("", page)
    page = page.replace("이 페이지의 요약&middot;평가&middot;해설은", "이 페이지의 요약&middot;해설은")
    # Only touch the review string. In particular, never round-trip user
    # settings, inline credentials or connection data through a new template.
    if audio := _AUDIO.search(page):
        decoder = json.JSONDecoder()
        data, end = decoder.raw_decode(page, audio.end())
        if isinstance(data, dict) and isinstance(old := data.get("review"), str):
            new = without_evaluation(old)
            if new != old:
                field = re.search(r'"review"\s*:\s*"', page[audio.end():end])
                if not field:
                    raise ValueError("Unknown audio payload format")
                start = audio.end() + field.end() - 1
                value, finish = decoder.raw_decode(page, start)
                if value != old:
                    raise ValueError("Ambiguous audio review field")
                encoded = json.dumps(new, ensure_ascii=False).replace("</", r"<\/")
                page = page[:start] + encoded + page[finish:]
    return page


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class _Changes:
    """Immediate atomic changes under a corpus lock, with a private rollback copy."""

    def __init__(self, root, apply):
        self.root = root
        self.apply = apply
        self.backup = None
        self.started = time.time_ns()
        self.done = {}
        self.size = 0

    def replace(self, path, data):
        rel = path.relative_to(self.root)
        if rel in self.done:
            raise ValueError(f"Duplicate output: {rel}")
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f"Unexpected path: {rel}")
        st = path.stat()
        if st.st_mtime_ns > self.started:
            raise RuntimeError(f"Concurrent edit: {rel}")
        self.size += st.st_size
        digest = hashlib.sha256(data).hexdigest()
        if self.apply:
            if self.backup is None:
                cache = self.root / ".cache"
                if cache.is_symlink():
                    raise ValueError("Refusing linked cache")
                cache.mkdir(mode=0o700, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                self.backup = Path(tempfile.mkdtemp(prefix=f"retire-evaluation-{stamp}-", dir=cache))
            old = self.backup / rel
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, old)
            # Staging stays outside the served tree on the same filesystem.
            pending = self.backup / "pending"
            pending.write_bytes(data)
            pending.chmod(stat.S_IMODE(st.st_mode))
            current = path.stat(follow_symlinks=False)
            if (st.st_ino, st.st_mtime_ns, st.st_size) != (
                    current.st_ino, current.st_mtime_ns, current.st_size):
                raise RuntimeError(f"Concurrent edit: {rel}")
            os.replace(pending, path)
        self.done[rel] = digest

    def finish(self):
        if self.backup:
            for rel, digest in self.done.items():
                if _digest(self.root / rel) != digest:
                    raise RuntimeError(f"Failed verification: {rel}")
            manifest = {str(p): d for p, d in self.done.items()}
            (self.backup / "installed-sha256.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def rollback(self):
        if not self.backup:
            return
        conflicts = []
        for rel, digest in reversed(self.done.items()):
            path = self.root / rel
            try:
                if path.resolve(strict=True) != path or _digest(path) != digest:
                    conflicts.append(rel)
                    continue
                pending = self.backup / "restore"
                shutil.copy2(self.backup / rel, pending)
                os.replace(pending, path)
            except OSError:
                conflicts.append(rel)
        if conflicts:
            raise RuntimeError(f"Rollback conflicts: {conflicts!r}. Backups: {self.backup}")


def _reviews(papers, replace):
    stats = dict(reviews=0, sections=0, markdown=0, html=0)
    for folder in sorted(papers.iterdir()):
        if folder.name.startswith(".") or not folder.is_dir():
            continue
        md, page = folder / "review.md", folder / "index.html"
        if folder.is_symlink() or md.is_symlink() or page.is_symlink():
            raise ValueError(f"Refusing linked paper: {folder.name}")
        if not md.is_file():
            continue
        stats["reviews"] += 1
        old = md.read_bytes().decode()
        updated = without_evaluation(old)
        if updated != old:
            stats["sections"] += old.count("## Evaluation") - updated.count("## Evaluation")
            replace(md, updated.encode())
            stats["markdown"] += 1
        if page.is_file():
            raw = page.read_bytes().decode()
            updated = clean_page(raw)
            if raw != updated:
                replace(page, updated.encode())
                stats["html"] += 1
    return stats


def migrate(root=ROOT, *, apply=False):
    root = Path(root).resolve(strict=True)
    docs = root / "docs"
    papers = docs / "papers"
    if papers.resolve(strict=True) != papers or not papers.is_dir():
        raise ValueError("Expected a local docs/papers directory")
    with ExitStack() as locks:
        if apply:
            for lock in (corpus_store.operation_lock_path(papers), corpus_store.index_lock_path(papers)):
                if lock.is_symlink():
                    raise ValueError("Refusing linked corpus lock")
            locks.enter_context(corpus_store.corpus_operation_lock(papers, exclusive=True))
            locks.enter_context(corpus_store.corpus_index_lock(papers))
        changes = _Changes(root, apply)
        before = snapshot_search(docs)
        try:
            reviews = _reviews(papers, changes.replace)
            topics = migrate_topics(docs, changes.replace)
            search = migrate_search(docs, changes.replace, before=before, dry_run=not apply)
            changes.finish()
        except BaseException:
            changes.rollback()
            raise
        return {"mode": "apply" if apply else "preview", "papers": reviews, "topics": topics,
                "search": search, "changed": len(changes.done), "original_bytes": changes.size,
                "backup": str(changes.backup) if changes.backup else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Back up and update this local corpus")
    args = parser.parse_args()
    try:
        print(json.dumps(migrate(apply=args.apply), ensure_ascii=False, indent=2))
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(f"Migration failed: {exc}")
