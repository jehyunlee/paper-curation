"""Resolve personal links and public references from local paper records only."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
import sys
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.lib.doi_status import classify_doi
from urllib.parse import unquote, urlsplit


def _json(path):
    try:
        if not path.is_symlink() and path.stat().st_size < 8_000_000:
            value = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return value
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _str(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _norm(value):
    return re.sub(r"[\W_]", "", _str(value).casefold())


def _header(path):
    if path.is_symlink():
        return {}
    try:
        with path.open(encoding="utf-8") as stream:
            raw = stream.read(12000)
        if not raw.startswith("---\n"):
            return {}
        import yaml

        data = yaml.safe_load(raw.split("---\n", 2)[1])
        if isinstance(data, dict):
            return data
    except (ImportError, OSError, UnicodeError, RecursionError, ValueError):
        pass
    except yaml.YAMLError:
        pass
    return {}


def _resolved(db, slugs):
    # A DOI found in PDF text may refer to a dataset or a cited article.
    if not slugs or not db.is_file() or not db.resolve().is_relative_to(db.parent.parent):
        return {}
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as con:
            con.row_factory = sqlite3.Row
            sql = """SELECT p.slug, p.title, p.volume, p.issue, p.pages, p.journal_name,
                            d.doi, d.matched_title FROM papers p
                     LEFT JOIN doi_resolutions d ON d.slug=p.slug AND d.similarity>=0.98
                     WHERE p.slug=?"""
            return {slug: dict(row) for slug in slugs if (row := con.execute(sql, (slug,)).fetchone())}
    except sqlite3.Error:
        return {}


def public_url(raw):
    """Rebuild public identifiers. Never forward arbitrary hosts, credentials or query strings."""
    value = _str(raw)
    doi = re.fullmatch(r"(?i)(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[-a-z0-9._()/+:]+)", value)
    if doi:
        return "https://doi.org/" + doi[1]
    arxiv = re.fullmatch(
        r"(?i)(?:arxiv:\s*|https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/)?((?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?)(?:\.pdf)?",
        value,
    )
    if arxiv:
        return "https://arxiv.org/abs/" + arxiv[1]
    forum = re.fullmatch(r"https?://openreview\.net/(?:forum|pdf)\?id=([\w-]+)", value)
    if forum:
        return "https://openreview.net/forum?id=" + forum[1]
    try:
        u = urlsplit(value)
    except ValueError:
        return ""
    if (
        u.scheme == "https"
        and u.netloc
        in {
            "proceedings.neurips.cc",
            "papers.nips.cc",
            "neurips.cc",
            "proceedings.mlr.press",
            "aclanthology.org",
            "pubmed.ncbi.nlm.nih.gov",
            "pmc.ncbi.nlm.nih.gov",
            "openaccess.thecvf.com",
            "www.nature.com",
            "www.science.org",
            "www.sciencedirect.com",
            "link.springer.com",
            "dl.acm.org",
            "ieeexplore.ieee.org",
        }
        and re.fullmatch(r"/[a-zA-Z0-9._/()\-+:]+", u.path)
        and not u.query
        and not u.fragment
    ):
        return "https://" + u.netloc + u.path
    return ""


def _initials(s):
    return "".join(
        "-".join(piece[0].upper() + "." for piece in word.split("-") if piece)
        for word in re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", s)
    )


# Reviews list authors as written on the page: 'A Kim 외 24명', 'B Lee 등', 'C Park (MILA 등)'.
_OTHERS = re.compile(r"\s*(?:\bet al\b|(?<!\S)(?:외|등)(?!\S)).*$")


def _author(name):
    name = _str(re.sub(r"[()]", " ", re.sub(r"\([^()]*\)", " ", name)))
    others = _OTHERS.search(name)
    if others:
        base = name[: others.start()].strip()
        return _author(base) + ", et al." if base else "et al."
    first, _, last = name.rpartition(" ")
    return (_initials(first) + " " + last).strip()


def _author_list(names):
    """Elsevier lists the authors in order; 'et al.' closes the list once."""
    authors = []
    for author in names:
        if not author:
            continue
        closed = author.endswith("et al.")
        author = author.removesuffix("et al.").rstrip(", ")
        if author:
            authors.append(author)
        if closed:
            authors.append("et al.")
            break
    return authors


def _names(value):
    return [_str(n) for n in value if _str(n)] if isinstance(value, list) else []


NEURIPS = "Advances in Neural Information Processing Systems"
_VENUE_LINE = re.compile(r"(?m)^Venue:[ \t]*(.+)$")
_WORKSHOP_LINE = re.compile(r"(?m)^Workshop:[ \t]*(.+)$")
_SERIES = re.compile(r"\b(NeurIPS|ICML|ICLR|AAAI|IJCAI|CVPR|ICCV|ECCV|ACL|EMNLP|NAACL|KDD|AISTATS|UAI)\b")
_PROCEEDINGS = re.compile(
    r"proceedings|conference|workshop|symposium|competition|\btrack\b|neural information processing systems|"
    r"\b(?:NeurIPS|ICML|ICLR|AAAI|IJCAI|CVPR|ICCV|ECCV|ACL|EMNLP|NAACL|KDD|AISTATS|UAI)\b", re.I)


def _line(pattern, text):
    match = pattern.search(text)
    return _str(match[1]) if match else ""


def _without_year(text):
    return _str(re.sub(r"[\s-]*\b(?:19|20)\d{2}\b", "", text))


def _container(z, review, db, paper):
    """The proceedings, journal or preprint server and its kind, from bibliographic records only.

    The survey track ('본회의', '워크숍') decides first. Otherwise OpenReview's 'Venue:' and
    'Workshop:' lines, then the stored container title, then an arXiv identifier. A
    screening label such as '투고·심사' or '발표 미확인' is never printed as a venue."""
    extra = str(z.get("extra") or "")
    listed = re.sub(r"(?i)\s+(?:poster|oral|spotlight|talk)$", "", _line(_VENUE_LINE, extra))
    named = _str(z.get("publicationTitle") or z.get("proceedingsTitle") or review.get("journal")
                 or db.get("journal_name"))
    conference, _, group = _str(paper.get("publication")).partition(" · ")
    if group == "본회의":
        return (NEURIPS if conference == "NeurIPS" else conference), "conference"
    if group == "워크숍" or re.search(r"(?i)workshop", listed + " " + named):
        series = conference or next((m[1] for text in (listed, named) if (m := _SERIES.search(text))), "")
        found = re.search(r"Workshop on (.+)", named) or re.search(r"Workshop on (.+)", listed)
        name = _line(_WORKSHOP_LINE, extra) or (_str(found[1]) if found else "")
        if name:
            return " ".join(filter(None, (series, "Workshop on " + name))), "conference"
        return _without_year(listed or named) or " ".join(filter(None, (series, "Workshop"))), "conference"
    if listed:
        name = _without_year(re.sub(r"\s*\([^)]*\)", "", listed))
        if name == "NeurIPS":
            return NEURIPS, "conference"
        track = re.fullmatch(r"NeurIPS (.+ Track)", name)
        if track and not track[1].startswith("Education"):
            return f"{NEURIPS} ({track[1]})", "conference"
        return name, "conference"
    item = _str(z.get("itemType"))
    if named and named.casefold() not in {"preprint", "arxiv", "arxiv preprint"}:
        if item == "journalArticle":
            return named, "journal"
        if item == "conferencePaper" or _PROCEEDINGS.search(named):
            return named, "conference"
        return named, "preprint" if item == "preprint" else "journal"
    for value in (z.get("url"), z.get("arxiv"), review.get("arxiv")):
        url = public_url(value)
        if url.startswith("https://arxiv.org/abs/"):
            return "arXiv:" + re.sub(r"v\d+$", "", url.removeprefix("https://arxiv.org/abs/")), "preprint"
    return "", ""


def _imprint(container, kind, volume, year, pages):
    """Elsevier numeric style with titles (the Zotero CSL 'elsevier-with-titles')."""
    if kind == "conference":
        return "in: " + container + (", " + year if year else "") + (": pp. " + pages if pages else "")
    if kind == "journal":
        return " ".join(s for s in (container, volume, f"({year})" if year else "", pages) if s)
    return " ".join(s for s in (container, f"({year})" if year else "") if s)


def bibliography(folder, paper, db, verified):
    data = _json(folder / "bibliography.json")
    z = data.get("zotero") or {}
    if not isinstance(z, dict):
        z = {}
    review = _header(folder / "review.md")
    title = _str(review.get("title")) or _str(z.get("title")) or _str(paper["label"])
    names = _names(review.get("authors"))
    stored = _names(data.get("authors"))
    creators = data.get("creators") or z.get("creators") or []
    if not isinstance(creators, list):
        creators = []
    creators = [c for c in creators if isinstance(c, dict) and c.get("creatorType", "author") == "author"]
    first = _str(creators[0].get("lastName")) if creators else ""
    if not first and stored:
        first = stored[0].split()[-1]
    conflict = (names and first and not _norm(names[0]).endswith(_norm(first))) or (
        z.get("title") and _norm(z["title"]) != _norm(title)
    )
    if conflict:
        z, db, creators, stored = {}, {}, [], []
    if _norm(db.get("title")) != _norm(title):
        db = {}
    if (
        verified
        and _norm(verified["title"]) == _norm(title)
        and names
        and _norm(verified["authors"][0].split()[0]) == _norm(names[0].split()[0])
        and _norm(verified["authors"][0].split()[-1]) == _norm(names[0].split()[-1])
    ):
        z, db, creators, stored = verified, {}, [], verified["authors"]
    authors = [
        (_initials(_str(c.get("firstName"))) + " " + _str(c.get("lastName"))).strip() or _str(c.get("name"))
        for c in creators
    ]
    if not all(authors) or not authors or len(stored) > len(authors):
        authors = [_author(n) for n in stored or names]
    authors = _author_list(authors)
    # Older imports retain only the first five names.
    if len(authors) == 5 and not data.get("creators") and authors[-1] != "et al.":
        authors.append("et al.")
    year = re.search(
        r"(?:19|20)\d{2}",
        " ".join(
            str(v)
            for v in (
                z.get("date") if z is verified else "",
                paper.get("date"),
                z.get("date"),
                review.get("date"),
            )
        ),
    )
    container, kind = _container(z, review, db, paper)
    volume, pages = [_str(z.get(k) or db.get(k)) for k in ("volume", "pages")]
    imprint = _imprint(container, kind, volume, year[0] if year else "",
                       re.sub(r"(?<=\d)\s*-\s*(?=\d)", "–", pages))
    doi = db.get("doi") if _norm(db.get("matched_title")) == _norm(title) else ""
    url = next(
        (
            u
            for v in (doi, z.get("DOI"), z.get("url"), review.get("doi"), review.get("arxiv"))
            if (u := public_url(v))
            and (not u.startswith("https://doi.org/") or z is verified and verified
                 or (paper.get("doi_status") != "conflict" and
                     classify_doi(u, folder) not in {"missing", "conflict"}))
        ),
        "",
    )
    # CSL 'contextual': 'A. Kim et al.' for one name, 'A. Kim, B. Lee, et al.' for more.
    listed = " et al.".join(", ".join(authors).rsplit(", et al.", 1)) if len(authors) == 2 else ", ".join(authors)
    text = ", ".join(s for s in (listed, title, imprint) if s).rstrip(".") + "."
    if url.startswith("https://doi.org/"):
        text += " " + url + "."
    return dict(title=title, text=text, url=url)


def enrich(papers_root, result):
    """Use attachment keys, never the parent Zotero item's key or browser-supplied paths."""
    keys = _json(papers_root.parent / "_zotero_keys.json")
    verified = _json(Path(__file__).with_name("verified_bibliography.json"))
    context = result.get("context", {})
    cited = {}
    for items, main in (
        (result.get("citations", []), True),
        ((result.get("presentation") or {}).get("survey_supplement", []), True),
        (context.get("corpus", []), False),
        (context.get("additional_papers", []), False),
    ):
        for item in items:
            match = re.fullmatch(r"/papers/([^/?#]+)/index\.html", _str(item.get("url")))
            if not match or (main and item.get("kind") != "paper"):
                continue
            slug = unquote(match[1])
            if not slug or slug.startswith((".", "_")) or any(s in slug for s in ("/", "\\", "\0")):
                continue
            folder = papers_root / slug
            if folder.is_symlink() or not folder.is_dir():
                continue
            if re.fullmatch(r"[A-Z0-9]{8}", _str(keys.get(slug))):
                item["pdf_key"] = keys[slug]
            text = folder / "text.md"
            item["has_text"] = not text.is_symlink() and text.is_file()
            if main:
                cited.setdefault(slug, []).append(item)
    rows = _resolved(papers_root.parent.parent / ".cache/bibliography.sqlite3", cited)
    for slug, items in cited.items():
        for item in items:
            item["bibliography"] = bibliography(
                papers_root / slug, item, rows.get(slug, {}), verified.get(slug)
            )
