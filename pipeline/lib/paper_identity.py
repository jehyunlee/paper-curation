"""Conservative work grouping. Never modifies papers or exposes private IDs."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re
import unicodedata

from .doi import clean_doi
from .author_identity import fold_author_name


def _title(row):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", row.get("title") or "").casefold())


def _full_hash(folder, slug):
    path = Path(folder) / slug / "text.md"
    if (not slug or Path(slug).name != slug or slug in {".", ".."} or
            path.is_symlink() or path.parent.is_symlink() or not path.is_file()):
        return None
    raw = path.read_bytes()
    return sha256(raw).hexdigest() if raw.strip() else None


def duplicate_findings(rows, papers_dir):
    """Surface *all* collisions. Short hashes can only nominate candidates."""
    groups = defaultdict(list)
    for row in rows:
        for kind, value in (
            ("doi", clean_doi(row.get("doi") or "")),
            ("text", row.get("text_md_sha256")),
            ("zotero", row.get("zotero_item_key")),
        ):
            if value and str(value).strip():
                groups[kind, str(value).strip().casefold()].append(row)
    findings = []
    for (kind, value), group in groups.items():
        if len(group) < 2:
            continue
        slugs = sorted(r["slug"] for r in group)
        titles = {_title(r) for r in group}
        first = {fold_author_name((r.get("authors") or [""])[0]) for r in group}
        dois = {clean_doi(r.get("doi") or "").casefold() for r in group} - {""}
        same = len(titles) == len(first) == 1 and "" not in titles | first and len(dois) <= 1
        if kind == "text":
            hashes = {_full_hash(papers_dir, slug) for slug in slugs}
            same = same and len(hashes) == 1 and all(h and h.startswith(value) for h in hashes)
        elif kind == "doi":
            same = same and all(r.get("doi_status") == "verified" for r in group)
        else:
            same = False
        findings.append({"issue": "duplicate_" + kind, "slug": slugs[0], "slugs": slugs,
                         "decision": "count_once" if same else "review"})
    return findings


def work_ids(rows, papers_dir, findings):
    """Only collapse within a directly supported, consistent group, never via a chain."""
    groups = duplicate_findings(rows, papers_dir)
    findings.extend(groups)
    candidates = defaultdict(set)
    for finding in groups:
        if finding["decision"] == "count_once":
            for slug in finding["slugs"]:
                candidates[slug].add(tuple(finding["slugs"]))
    return {slug: "work:" + group[0] for slug, options in candidates.items()
            for group in options if all(len(candidates[member]) == 1 for member in group)}
