"""Local ratings and offline agreement with previously shown papers.

Run python -m kg.feedback to print counts only. Agreement is not correctness.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import stat
import unicodedata


FAILURES = ("wrong_paper", "wrong_evidence", "incomplete", "slow")
ROUTES = frozenset("""
    whole-kg-keyword-and-neighbours whole-kg-and-files general unknown registry-count
    doi-lookup original-passages paper-recall paper-comparison method-examples
    opportunities year-contrast topic-contrast research-landscape institution-survey
    method year ranking contrast transfer
""".split())
_PRIVATE = re.compile(
    r"(?<![a-z0-9])sk-[\w-]{6,}|AIza[\w-]{8,}|gh[pousr]_\w+|github_pat_|xox[baprs]-|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"-----BEGIN .*PRIVATE KEY|bearer\s+\S|authorization\s*:|(?:api[_ -]?key|password|secret|token|비밀번호)"
    r"""["']?\s*[:=]|[\w.+-]+@[\w.-]+\.\w+|file:|javascript:|/(?:Users|home|Volumes)/|[A-Z]:\\|"""
    r"\.\.[/\\]|<script\b", re.I)
_DEPENDENT = re.compile(
    r"(?:현재|이|선택한)\s*(?:토픽|분야)|\[G\d+\]|(?:위|앞|방금|이전|직전|선택한|첨부한)\s*(?:의\s*)?(?:자료|답변|질문|파일|논문|결과|대화)|"
    r"(?:^|\s)(?:이|그|해당)\s*(?:논문|연구|저자|기관|결과|자료)|(?:위에서|앞서|방금|이어서)|"
    r"\b(?:this paper|that study|previous answer|attached file)\b", re.I)


def _validated(body):
    if (not isinstance(body, dict) or set(body) - {"route", "rating", "question", "targets"}
            or body.get("rating") not in ("helpful", *FAILURES)
            or not isinstance(body.get("route"), str) or body["route"] not in ROUTES
            or ("targets" in body and "question" not in body)):
        raise ValueError("invalid feedback")
    row = dict(rating=body["rating"], route=body["route"])
    if "question" not in body:
        return row
    q = body["question"]
    if (not isinstance(q, str) or not 1 <= len(q) <= 4000 or not q.strip()
            or any(not c.isprintable() and c not in "\n\t\r" for c in q)
            or _PRIVATE.search(unicodedata.normalize("NFKC", q))):
        raise ValueError("invalid question")
    row["question"] = q.strip()
    if "targets" in body:
        targets = body["targets"]
        if not isinstance(targets, list) or len(targets) > 5:
            raise ValueError("invalid targets")
        row["targets"] = []
        for value in targets:
            slug = unicodedata.normalize("NFC", value) if isinstance(value, str) else ""
            if (not re.fullmatch(r"[^\W_][\w-]{0,159}", slug) or _PRIVATE.search(slug)
                    or slug in row["targets"]):
                raise ValueError("invalid target")
            row["targets"].append(slug)
    return row


def _open(root, write=False):
    """Pin every cache directory while opening its child. Never follow a link."""
    if (not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd
            or Path(root).is_symlink()):
        raise OSError("unsafe feedback storage")
    directory = os.O_NOFOLLOW | os.O_DIRECTORY | os.O_RDONLY
    parent = os.open(Path(root).parent, directory)
    try:
        for name in (".cache", "kg-maintenance", "feedback"):
            if write:
                try:
                    os.mkdir(name, mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            child = os.open(name, directory, dir_fd=parent)
            os.close(parent)
            parent = child
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("unsafe feedback directory")
        flags = os.O_APPEND | os.O_WRONLY | os.O_CREAT if write else os.O_RDONLY
        fd = os.open("events.jsonl", flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    finally:
        os.close(parent)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077):
        os.close(fd)
        raise OSError("unsafe feedback log")
    return os.fdopen(fd, "ab" if write else "rb", buffering=0 if write else -1)


def save(kg_root, body):
    row = _validated(body)
    data = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    with _open(kg_root, write=True) as log:
        if log.write(data) != len(data):
            raise OSError("incomplete feedback write")
    return {"saved": True}


def _replay(root, papers_dir, cases, summary, corpus):
    if __package__:
        from . import chat, snapshots
    else:
        import chat, snapshots
    active = snapshots.resolve(root)
    scope = {} if active == root else {"snapshot_id": active.name}
    corpus = corpus or chat.GraphCorpus(root, papers_dir)
    revision = corpus.revision(scope)
    slugs = {k: unicodedata.normalize("NFC", v["slug"]) for k, v in corpus._view(scope)["nodes"].items()
             if v.get("kind") == "paper" and v.get("slug")}
    for question, targets in cases:
        try:
            _, citations, _ = corpus.retrieve(question, [], scope, allow_embeddings=False)
        except chat.ChatError:
            summary["replay_errors"] += 1
            continue
        ranked = dict.fromkeys(slugs[c["node_id"]] for c in citations
                               if c.get("kind") == "paper" and c.get("node_id") in slugs)
        summary["replayed"] += 1
        summary["agreement_at_5"] += bool(targets.intersection(list(ranked)[:5]))
    corpus.check_revision(scope, revision)


def check(kg_root, papers_dir, *, corpus=None):
    """Skip graph loading until a standalone, opted-in helpful case is available."""
    try:
        log = _open(kg_root)
    except FileNotFoundError:
        return {}
    ratings, cases, invalid = Counter(), set(), 0
    with log:
        for line in log:
            try:
                row = _validated(json.loads(line))
            except (ValueError, RecursionError):
                invalid += 1
                continue
            ratings[row["rating"]] += 1
            if (row["rating"] == "helpful" and row.get("targets")
                    and row["route"] not in {"whole-kg-and-files", "unknown"}
                    and not _DEPENDENT.search(row["question"])):
                cases.add((row["question"], frozenset(row["targets"])))
    summary = dict(ratings=dict(ratings), failures={name: ratings[name] for name in FAILURES},
                   replayed=0, agreement_at_5=0, replay_errors=0, invalid_rows=invalid)
    if cases:
        _replay(Path(kg_root).resolve(), papers_dir, cases, summary, corpus)
    return summary


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kg-root", type=Path, default=root / "kg")
    parser.add_argument("--papers-dir", type=Path, default=root / "docs/papers")
    args = parser.parse_args()
    try:
        summary = check(args.kg_root, args.papers_dir)
    except Exception:
        parser.exit(1, "Feedback check unavailable.\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
