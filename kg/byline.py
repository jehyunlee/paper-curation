"""Resolve one byline at a time. A name alone never creates a cross-paper ID."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
import sys
import unicodedata

if not __package__:  # python kg/build_knowledge_graph.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.lib import author_identity as identity
if __package__:
    from . import recover_evidence
else:
    import recover_evidence


def _verified_order(source, slots):
    """Prove the contiguous byline prefix, never rank people by name occurrence."""
    if not source or not isinstance(source["authors"], list):
        return {}
    front = re.split(r"(?i)\b(?:abstract|초록|introduction|references)\b", source["header"], 1)[0]
    # Keep title digits. Remove superscript/affiliation markers only in the byline.
    text = " " + recover_evidence._title(front) + " "
    title = " " + source["title"] + " "
    if text.count(title) != 1:
        return {}
    tail = text.split(title, 1)[1]
    tail = re.sub(r"\d+", " ", unicodedata.normalize("NFKD", tail))
    words = identity.fold_author_name(tail).split()
    authors = source["authors"]
    keys = [identity.name_tokens(n) for n in authors if isinstance(n, str)]
    if len(keys) != len(authors):
        return {}
    confirmed = {}
    for pos, key in enumerate(keys, 1):
        name, db = slots.get(pos, ("", None))
        if (len(key) < 2 or min(len(key[0]), len(key[-1])) < 2 or keys.count(key) != 1
                or identity.name_tokens(name) != key or not db
                or identity.name_tokens(db["display_name"]) != key or db.get("author_order") != pos):
            break
        if pos > 1 and words[:1] == ["and"]:
            words = words[1:]
        if words[:len(key)] != key:
            break
        words = words[len(key):]
        confirmed[db["author_id"]] = pos
    return confirmed if len(confirmed) >= 2 else {}


def header(folder, slug):
    path = Path(folder) / slug / "text.md"
    if Path(slug).name != slug or slug in (".", "..") or path.is_symlink() or path.parent.is_symlink():
        return ""
    try:
        with path.open(encoding="utf-8") as stream:
            return stream.read(2500)
    except (OSError, UnicodeError):
        return ""


def reconcile(folder, slug, names, authors, affiliations, metadata, findings, *, paper=None):
    """Return ordered slots and accepted paper-specific affiliation rows.

    Keep a single slot for each byline position. Publisher affiliations may
    extend a truncated byline, but cannot replace a different author there.
    """
    names = [identity.strip_et_al(n) for n in names if isinstance(n, str)]
    names = [n for n in names if n]
    authors = sorted(authors, key=lambda a: (a["author_order"], a["author_id"]))
    db_names = [a["display_name"] for a in authors]
    decision, reason = identity.choose_byline(names, db_names)
    if decision == "conflict":
        decision, reason = identity.choose_byline(names, db_names, header(folder, slug))
    if metadata.get("byline_source") == "conflict":
        decision, reason = "conflict", metadata.get("byline_reason", "unresolved")
    if reason:
        findings.append({"slug": slug, "issue": "byline", "choice": decision,
                         "reason": reason, "index": names, "db": db_names})
    if decision == "conflict":
        return {i: (name, None) for i, name in enumerate(names, 1)}, []

    slots = {}
    if decision == "db":
        for row in authors:
            pos = row["author_order"]
            if pos in slots:
                findings.append({"slug": slug, "issue": "duplicate_author_position", "position": pos})
                slots[pos] = (names[pos-1], None) if 1 <= pos <= len(names) else ("", None)
            else:
                slots[pos] = (row["display_name"], row)
    else:
        for i, name in enumerate(names, 1):
            matches = [a for a in authors if a["author_order"] == i
                       and identity.names_compatible(a["display_name"], name)]
            slots[i] = (name, matches[0] if len(matches) == 1 else None)

    accepted = []
    by_id = {row["author_id"]: pos for pos, (_, row) in slots.items() if row}
    verified = None
    candidates = defaultdict(list)
    # Publisher deposits and PDF extractions can repeat the same assertion.
    for row in affiliations:
        aid = row["author_id"]
        if aid in by_id:
            if row.get("author_order") not in (None, by_id[aid]):
                if verified is None:
                    source = recover_evidence.local_source(folder, slug, paper)
                    verified = _verified_order(source, slots)
                if (verified.get(aid) == by_id[aid] and len(by_id) == sum(bool(a) for _, a in slots.values())
                        and identity.name_tokens(row.get("display_name")) ==
                        identity.name_tokens(slots[by_id[aid]][0])):
                    row = dict(row, order_evidence=dict(
                        provenance=["text.md", "bibliography.json"], sha256=source["sha256"],
                        source=row["source"], source_position=row["author_order"], byline_position=by_id[aid]))
                else:
                    findings.append({"slug": slug, "issue": "affiliation_order_mismatch",
                                     "position": row.get("author_order"), "byline_position": by_id[aid],
                                     "author_id": aid, "institution_id": row.get("institution_id"),
                                     "source": row["source"]})
            # A source may list only affiliated authors. Keep the same paper's
            # explicit ID attribution, never reassign it to the numerical slot.
            accepted.append(row)
            continue
        pos = row.get("author_order")
        name = row["display_name"]
        exact = [p for p, (s, _) in slots.items()
                 if identity.fold_author_name(s) == identity.fold_author_name(name)]
        if len(exact) == 1:
            pos = exact[0]
        if pos and pos in slots:
            existing, assigned = slots[pos]
            if not assigned and existing and identity.names_compatible(existing, name):
                candidates[pos].append(row)
                continue
        elif pos and pos > 0 and not exact and (not authors or decision == "db"):
            candidates[pos].append(row)
            continue
        findings.append({"slug": slug, "issue": "affiliation_held", "position": pos,
                         "author_id": aid, "institution_id": row.get("institution_id"),
                         "source": row["source"]})
    for pos, rows in sorted(candidates.items()):
        ids = {r["author_id"] for r in rows}
        if len(ids) != 1 or ids.intersection(by_id):
            findings.append({"slug": slug, "issue": "ambiguous_affiliation", "position": pos,
                             "author_ids": sorted(ids)})
            continue
        row = rows[0]
        slots[pos] = (row["display_name"], row)
        by_id[row["author_id"]] = pos
        accepted.extend(rows)
    return {k: v for k, v in sorted(slots.items()) if v[0]}, accepted
