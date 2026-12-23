"""Pick only local illustrations referenced in the cited paper's own review."""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import hashlib
import io
from pathlib import Path
import re
import stat
from urllib.parse import quote, unquote


IMAGE = re.compile(r"!\[([^\]\n]{0,350})\]\((?:\./)?figures/([^/\\?#%\n()]{1,160}\.(?:webp|png|jpe?g))\)",re.I)
LIMIT = 20 * 1024 * 1024
MAX_IMAGES = 36


def _terms(text):
    return set(re.findall(r"[a-z0-9]{3,}|[가-힣]{2,}",text.lower())) - {
        "연구","대한","결과","통해","에서","그림","fig","figure","the","and","for","with","that","this"}


def _caption(alt, tail, captions):
    first = tail.lstrip().splitlines()[:1]
    text = first[0].strip() if first else ""
    caption = text.strip("*_ ") if text.startswith(("*","_")) and text.endswith(("*","_")) else ""
    # Some old auto-extracted English captions stop mid-word at a fixed width.
    alt = alt.strip()
    if re.search(r"…|\.{3}",alt):
        alt = ""
    number = re.search(r"(?i)fig(?:ure)?\.?\s*(\d+[a-z]?)",alt or caption)
    if number and (not caption or re.match(r"(?i)fig(?:ure)?\.? ",caption)):
        source = captions.get(number[1].lower(),"")
        if source and (not caption or source[:24].casefold()==caption[:24].casefold()):
            caption = source
    if ("![" in caption or len(caption)>360 or re.search(r"…|\.{3}",caption)
            or caption.endswith(("-",",",":",";")) or
            (len(caption)>=68 and not re.search("[가-힣]",caption) and not caption.endswith((".","!","?")))):
        complete = re.match(r"^(.{12,225}?[.!?])(?:\s|$)",caption)
        caption = complete[1] if complete else ""
    if not caption or caption.lower().startswith(("figure ","fig.","fig ")):
        return caption or alt
    return " · ".join(filter(None,[alt,caption]))


def _paper_captions(path):
    """Recover a complete first sentence when a review kept a clipped English caption."""
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        with path.open(encoding="utf-8",errors="replace") as stream:
            text = stream.read(320000)
    except OSError:
        return {}
    pattern = r"(?im)^(?:[-*] )?((?:Figure|Fig\.)\s*(\d+[a-z]?)[:.]\s+[^\n]{8,220}?[.!?])(?=\s|$)"
    return {m[2].lower():m[1] for m in re.finditer(pattern,text)}


@lru_cache(maxsize=4)
def _canonical_root(root, identity):
    """Resolve shared ancestors only once per unchanged papers directory."""
    return root.resolve() == root


def _direct_review(root, directory, path):
    try:
        current = root.lstat()
        identity = (current.st_dev, current.st_ino, current.st_ctime_ns)
        return (stat.S_ISDIR(current.st_mode) and _canonical_root(root, identity)
                and stat.S_ISDIR(directory.lstat().st_mode) and stat.S_ISREG(path.lstat().st_mode))
    except OSError:
        return False


def review_path(papers_root, slug):
    """Resolve the same canonical review for chat retrieval and document export."""
    if (not isinstance(slug, str) or not slug or slug.startswith((".", "_"))
            or any(char in slug for char in ("/", "\\", "\x00"))):
        return None, None
    directory = papers_root / slug
    path = directory / "review.md"
    if not _direct_review(papers_root, directory, path):
        # Missing paths and symlinks still need full resolution and both
        # containment checks, including a link to another paper's review.
        directory = directory.resolve()
        path = (directory / "review.md").resolve()
        if not directory.is_relative_to(papers_root) or not path.is_relative_to(directory):
            return None, None
    return path, "/papers/" + quote(slug, safe="") + "/index.html"


def _candidates(papers_root, ref, question, passage):
    match = re.fullmatch(r"/papers/([^/]+)/index\.html",ref.get("url",""))
    if not match:
        return []
    slug = unquote(match[1])
    review, url = review_path(papers_root, slug)
    if not review or url!=ref["url"] or review.name!="review.md":
        return []
    directory = papers_root / slug
    images = directory / "figures"
    if directory.is_symlink() or images.is_symlink() or (directory/"review.md").is_symlink():
        return []
    with review.open(encoding="utf-8") as stream:
        raw = stream.read(160000)
    q, evidence = _terms(question), _terms(passage+" "+ref.get("excerpt",""))
    captions = _paper_captions(directory/"text.md")
    found = {}
    for section in re.split(r"(?m)(?=^## )",raw):
        heading = section.partition("\n")[0].strip("# ").lower()
        if re.match(r"(?:related|references|private|notes|참고|관련 논문|메모)",heading):
            continue
        for image in IMAGE.finditer(section):
            alt, name = image.groups()
            if name.startswith(".") or name!=Path(name).name:
                continue
            path = images / name
            if path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            if not 0 < size <= 4*1024*1024:
                continue
            caption = _caption(alt,section[image.end():image.end()+500],captions)
            words = _terms(caption + " " + heading)
            nearby = _terms(section[max(0,image.start()-260):image.end()+520])
            score = (len(q & words)*8 + len(evidence & words)*3 + len(q & nearby)*3
                     + min(14,len(evidence & nearby)) + int(bool(caption)))
            candidate = (score, path, dict(caption=caption or "논문 그림",size=size,
                                           url=url.removesuffix("index.html")+"figures/"+quote(name)))
            if name not in found or score>found[name][0]:
                found[name] = candidate
    return sorted(found.values(),key=lambda c:-c[0])


def section_figure(papers_root, refs, title, passage, representative, seen):
    """Find one distinct, decodable figure from the chapter's own reviews.

    Re-read the local reviews independently of the HTML gallery's size budget.
    Neither the browser nor the model selects a filesystem path.
    """
    from PIL import Image

    ranked = []
    for ref in refs:
        if ref.get("kind") != "paper" or not ref.get("url"):
            continue
        try:
            candidates = _candidates(papers_root, ref, title, passage)
        except (OSError, ValueError, RuntimeError):
            continue
        for score, path, info in candidates:
            ranked.append((ref["id"] == representative, score, ref["id"], path, info))
    for _, _, key, path, info in sorted(ranked, key=lambda item:item[:2], reverse=True):
        try:
            with path.open("rb") as stream:
                data = stream.read(info["size"]+1)
            if len(data) != info["size"]:
                continue
            digest = hashlib.sha256(data).digest()
            if digest in seen:
                continue
            with Image.open(io.BytesIO(data), formats=["PNG","JPEG","WEBP"]) as pic:
                if pic.width * pic.height > 40_000_000 or getattr(pic,"is_animated",False):
                    continue
                pic.load()
                size = pic.size
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            continue
        seen.add(digest)
        return key, info["caption"], data, path.suffix.lower(), size
    return None


def enrich(corpus, question, answer, citations):
    """Reserve coverage across papers before adding more illustrations per paper."""
    passages = defaultdict(list)
    for paragraph in answer.split("\n\n"):
        for sid in re.findall(r"\[(G\d+)\]",paragraph):
            passages[sid].append(paragraph)
    ranked = []
    for ref in citations:
        if ref["kind"]!="paper" or not ref.get("url"):
            continue
        try:
            picks = _candidates(corpus.papers_root,ref,question," ".join(passages[ref["id"]]))
        except (OSError,ValueError):
            continue
        for rank, (score,path,info) in enumerate(picks[:4]):
            ranked.append((rank,-score,path,ref,info))
    size, seen = 0, set()
    for _,_,path,ref,info in sorted(ranked,key=lambda row:row[:2]):
        if len(seen)>=MAX_IMAGES:
            break
        if size + info["size"]>LIMIT:
            continue
        try:
            with path.open("rb") as stream:
                digest = hashlib.sha256(stream.read(info["size"])).digest()
        except OSError:
            continue
        if digest in seen:
            continue
        seen.add(digest)
        size += info["size"]
        ref.setdefault("figures",[]).append(info)
