"""Local Zotero discovery for unattended reviews. Never writes to Zotero.

Remember baseline() once before starting a watcher. Reuse that key set plus
finished keys in discover(exclude_keys=...), leaving non-ready items retryable.
Membership, not publication date or PDF filename, determines new arrivals.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing, contextmanager
from itertools import batched
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time

# config_loader uses the same script-style imports as local_review.
_PIPELINE = Path(__file__).resolve().parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))
import config_loader as config
from .citedby.local_library import DEFAULT_DB, extract_arxiv
from .doi import clean_doi


def _stamp(path):
    try:
        s = path.stat()
    except FileNotFoundError:
        return None
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _database(path):
    return Path(path or os.environ.get("ZOTERO_SQLITE") or DEFAULT_DB).expanduser().resolve(strict=True)


@contextmanager
def _snapshot(db):
    # Desktop Zotero can hold an exclusive lock. A main-file-only copy silently
    # loses committed WAL changes. Never use immutable=1 on the live database.
    wal, journal = Path(str(db) + "-wal"), Path(str(db) + "-journal")
    sources = db, wal, journal
    before = tuple(map(_stamp, sources))
    if before[2] and before[2][2]:
        raise OSError("Zotero has a rollback journal; retry later")
    with TemporaryDirectory(prefix="zotero-intake-") as directory:
        main = Path(directory) / "zotero.sqlite"
        shutil.copyfile(db, main)
        if before[1] and before[1][2]:
            shutil.copyfile(wal, Path(directory) / "zotero.sqlite-wal")
        if tuple(map(_stamp, sources)) != before:
            raise OSError("Zotero changed during discovery; retry later")
        with closing(sqlite3.connect(main.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            yield conn


def _collections(conn, topic):
    # get_intake_collection_keys resolves names over the Web API. Resolve the
    # same aliases locally and reject namesakes instead of picking one.
    mapping = config.load_config().get("zotero", {}).get("collections", {})
    collections = {}
    for alias in config.get_intake_members(topic or config.get_intake_topic()):
        name = mapping.get(alias)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing Zotero collection mapping")
        matches = conn.execute("""
            SELECT c.collectionID, c.key FROM collections c JOIN libraries l USING (libraryID)
            LEFT JOIN deletedCollections dc USING (collectionID)
            WHERE l.type='user' AND dc.collectionID IS NULL AND (c.key=? OR c.collectionName=?)
        """, (name, name)).fetchall()
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous local Zotero collection")
        ident, key = matches[0]
        if not key or (key in collections and collections[key][0] != ident):
            raise ValueError("Missing or ambiguous Zotero collection key")
        collections[key] = (ident, alias)
    return collections


def collection_keys(topic=None, *, db_path=None):
    """Pin the actual collections even when configuration names are reused."""
    with _snapshot(_database(db_path)) as conn:
        return sorted(_collections(conn, topic))


def _members(conn, topic, expected_collections):
    collections = _collections(conn, topic)
    if expected_collections is not None and sorted(collections) != sorted(expected_collections):
        raise ValueError("Zotero collection scope changed")
    alias_of = {ident: alias for ident, alias in collections.values()}
    ids = tuple(alias_of)
    marks = ",".join("?" for _ in ids)
    # One row per item; the member collections it sits in become its topics.
    rows, members = [], {}
    for item, key, kind, added, modified, collection in conn.execute(f"""
        SELECT i.itemID, i.key, t.typeName, i.dateAdded, i.dateModified, ci.collectionID
        FROM collectionItems ci JOIN collections c USING (collectionID)
        JOIN items i ON i.itemID=ci.itemID AND i.libraryID=c.libraryID
        JOIN itemTypes t ON t.itemTypeID=i.itemTypeID
        LEFT JOIN deletedItems d ON d.itemID=i.itemID
        WHERE ci.collectionID IN ({marks}) AND d.itemID IS NULL
        AND t.typeName NOT IN ('attachment','note','annotation')
        ORDER BY i.dateAdded, i.key
    """, ids):
        if item not in members:
            members[item] = set()
            rows.append((item, key, kind, added, modified, members[item]))
        members[item].add(alias_of[collection])
    if len({row[1] for row in rows if row[1]}) != len(rows):
        raise ValueError("Missing or ambiguous Zotero item key")
    order = {alias: position for position, alias in enumerate(alias_of.values())}
    return [(item, key, kind, added, modified, sorted(aliases, key=order.get))
            for item, key, kind, added, modified, aliases in rows]


def baseline(topic=None, *, db_path=None, expected_collections=None):
    """Capture only personal-library keys in scope, without opening any PDFs."""
    with _snapshot(_database(db_path)) as conn:
        return {row[1] for row in _members(conn, topic, expected_collections)}


_MULTIPART_DATE = re.compile(r"^\d{4}-\d{2}-\d{2} (?=\S)")


def _details(conn, ids):
    marks = ",".join("?" for _ in ids)
    fields, creators, attachments = defaultdict(dict), defaultdict(list), defaultdict(list)
    for item, name, value in conn.execute(f"""
        SELECT itemID, fieldName, value FROM itemData JOIN fields USING (fieldID)
        JOIN itemDataValues USING (valueID) WHERE itemID IN ({marks})
        AND fieldName IN ('title','DOI','date','abstractNote','url','publicationTitle',
                          'proceedingsTitle','bookTitle','repository','archiveID','extra')
    """, ids):
        value = (value or "").strip()
        if name == "date":
            # Zotero stores dates as "YYYY-MM-DD original"; keep the original like the UI and Web API.
            value = _MULTIPART_DATE.sub("", value, count=1)
        fields[item][name] = value
    for item, first, last, organization in conn.execute(f"""
        SELECT itemID, firstName, lastName, fieldMode FROM itemCreators
        JOIN creators USING (creatorID) JOIN creatorTypes USING (creatorTypeID)
        WHERE itemID IN ({marks}) AND creatorType='author' ORDER BY itemID, orderIndex
    """, ids):
        if first or last:
            creator = {"name": last or first} if organization else {"firstName": first or "", "lastName": last or ""}
            creators[item].append(dict(creator, creatorType="author"))
    for item, key, raw in conn.execute(f"""
        SELECT a.parentItemID, i.key, a.path FROM itemAttachments a JOIN items i USING (itemID)
        JOIN items p ON p.itemID=a.parentItemID AND p.libraryID=i.libraryID
        LEFT JOIN deletedItems d ON d.itemID=i.itemID
        WHERE a.parentItemID IN ({marks}) AND a.contentType='application/pdf'
        AND a.linkMode IN (0,1,2) AND d.itemID IS NULL
    """, ids):
        attachments[item].append((key, raw))
    return fields, creators, attachments


def _pdf(key, raw, base, storage, settle_seconds):
    """Accept only the actual attachment, bounded to configured PDF roots."""
    if not raw:
        return "missing_pdf", ""
    try:
        raw = raw.replace("\\", "/")
        if raw.startswith("storage:") and re.fullmatch(r"[A-Z0-9]+", key):
            folder = storage.resolve() / key
            path = folder / raw.removeprefix("storage:")
        elif base and (raw.startswith("attachments:") or Path(raw).is_absolute()):
            folder = base.resolve()
            path = folder / raw.removeprefix("attachments:")
        else:
            return "unresolved_pdf", ""
        path = path.resolve()
        if path.suffix.lower() != ".pdf" or not path.is_relative_to(folder):
            return "unresolved_pdf", ""
        stamp = _stamp(path)
        if not stamp or not path.is_file():
            return "missing_pdf", ""
        if not stamp[2] or time.time_ns() - stamp[3] < settle_seconds * 1e9:
            return "unstable_pdf", ""
        with path.open("rb") as stream:
            if b"%PDF-" not in stream.read(1024):
                return "invalid_pdf", ""
            stream.seek(max(0, stamp[2] - 4096))
            if b"%%EOF" not in stream.read(4096) or _stamp(path) != stamp:
                return "unstable_pdf", ""
    except (ValueError, RuntimeError, OSError):
        return "unreadable_pdf", ""
    return "ready", str(path)


def discover(topic=None, *, exclude_keys=(), db_path=None, pdf_dir=None,
             storage_dir=None, settle_seconds=30, expected_collections=None):
    """Return scoped records ordered by dateAdded then key. Only review 'ready' rows."""
    if not math.isfinite(settle_seconds) or settle_seconds < 0:
        raise ValueError("Invalid PDF settle time")
    db = _database(db_path)
    if pdf_dir is None:
        pdf_dir = config.get_zotero_dir()
    base = Path(pdf_dir).expanduser() if pdf_dir else None
    if storage_dir is None:
        storage_dir = (config.get_zotero_storage_dir() if os.environ.get("ZOTERO_STORAGE_DIR")
                       or config.load_config().get("zotero", {}).get("storage_dir") else db.parent / "storage")
    storage = Path(storage_dir).expanduser()
    excluded, result = set(exclude_keys), []
    with _snapshot(db) as conn:
        members = (row for row in _members(conn, topic, expected_collections) if row[1] not in excluded)
        for batch in batched(members, 400):
            fields, creators, attachments = _details(conn, tuple(row[0] for row in batch))
            for ident, key, kind, added, modified, member_topics in batch:
                data, people, files = fields[ident], creators[ident], attachments[ident]
                doi = clean_doi(data.get("DOI"))
                publication = next((data[k] for k in ("publicationTitle", "proceedingsTitle", "bookTitle",
                                                       "repository") if data.get(k)), "")
                title, abstract = data.get("title", ""), data.get("abstractNote", "")
                date, url = data.get("date", ""), data.get("url", "")
                item = dict(key=key, title=title, creators=people, date=date, DOI=doi,
                            abstractNote=abstract, url=url, publicationTitle=publication)
                attachment_key = path = ""
                if not title:
                    status = "missing_title"
                elif len(files) != 1:
                    status = "multiple_pdfs" if files else "missing_pdf"
                else:
                    attachment_key, raw = files[0]
                    status, path = _pdf(attachment_key, raw, base, storage, settle_seconds)
                result.append(dict(
                    key=key, title=title, doi=doi, date=date, url=url, item_type=kind,
                    authors=[p.get("name") or f"{p['firstName']} {p['lastName']}".strip() for p in people],
                    arxiv_id=extract_arxiv(url, data.get("DOI"), data.get("archiveID"), data.get("extra")),
                    abstract=abstract, publication=publication, item=item, dateAdded=added, dateModified=modified,
                    collections=member_topics, attachment_key=attachment_key, pdf_path=path, status=status))
    return result
