"""Allow-listed Cloudflare assets. The source docs directory stays read-only here."""
from __future__ import annotations

from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import shutil

from . import license_util
if __package__ == "pipeline.lib":
    from ..build_rss import render_feed
else:
    from build_rss import render_feed

_STATIC = {
    "index.html", "price.html", "setup-guide.md", "operations.md", "architecture.md",
    "user-guide.md", "user-guide.en.md", "attribution.md", "attribution.en.md",
    "feature-map.html", "feature-map.en.html", "bibliography-schema.html", "bibliography-schema.en.html",
    "_assets/three.min.js", "_assets/d3.v7.min.js", "_assets/OrbitControls.js",
    "img/bibliography_schema.png", "img/workflows/attribution_pipeline.png",
    "manual/images/architecture.png", "manual/images/quickstart.png",
    *(f"manual/{page}{lang}.md" for page in ("beginner", "index", "advanced") for lang in ("", ".en")),
}
_TOPIC_ASSET = re.compile(
    r"index\.html|network\.html|feed\.xml|_paper_connections\.json|"
    r"(?:research_timeline|category_interaction_map|(?:category_timeline|subtheme_map)_[\w.-]+)\.png"
)
_SECTIONS = {"Title", "Essence", "Motivation", "How", "Achievement", "Originality", "Limitation", "Evaluation"}
_SECRETS = re.compile(
    r"sk-(?:ant|proj)-[\w-]{10,}|AIza[\w-]{30,}|"
    r"""_(?:ANTHROPIC|OPENAI|GEMINI|LLM)_KEY\s*=\s*["'][^"']+["']|_LOCAL_EMAILS\s*=\s*\[\s*["']"""
)
_PRIVATE = re.compile(
    r"""["'](?:pdf_path|zotero_item_key|api_key|zotero_key)["']\s*:\s*["'][^"']+|"""
    r"file:///|/(?:Users|home|Volumes)/[^/\s]+/|[A-Z]:\\+Users\\+|zotero://[^\s\"']+/items/[A-Z0-9]{8}", re.I
)


def _check_path(root, rel):
    path = root
    for part in rel.split("/"):
        if not part or part.startswith(".") or "\\" in part or ":" in part:
            raise ValueError(f"Unsafe asset path: {rel}")
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Symlink in public asset path: {rel}")
    return path


def _search(path, slugs, restricted):
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f"Invalid search index: {path.parent.name}")
    options = data.get("source_options")
    if (not isinstance(options, dict) or set(options) != {"include_text", "include_personal_notes"}
            or any(value is not False for value in options.values())):
        raise ValueError(f"Private or unknown search source policy: {path.parent.name}")
    papers = data.get("papers")
    if (not isinstance(papers, dict) or not papers.keys() <= slugs
            or any(not isinstance(p, dict) or not isinstance(p.get("figures", []), list)
                   for p in papers.values())
            or not isinstance(data.get("chunks"), list)
            or any(not isinstance(c, dict) or c.get("slug") not in papers
                   or c.get("section") not in _SECTIONS
                   or (c["slug"] in restricted and c["section"] != "Title")
                   for c in data["chunks"])):
        raise ValueError(f"Out-of-scope papers or chunks: {path.parent.name}")
    if "emb_file" in data and data["emb_file"] != "_search_index_emb.bin":
        raise ValueError(f"Unexpected embedding file: {path.parent.name}")
    return data


def _public_search(path, slugs, restricted, allowed):
    """Only advertise a paper's own approved files. Keep vector offsets intact."""
    data = _search(path, slugs, restricted)
    for slug, paper in data["papers"].items():
        if "figures" in paper:
            prefix = f"../papers/{slug}/figures/"
            paper["figures"] = [
                fig for fig in paper["figures"] if slug not in restricted
                and isinstance(fig, dict) and isinstance(fig.get("url"), str)
                and fig["url"].startswith(prefix) and fig["url"][3:] in allowed
            ]
    return data


def _plan(docs, topics):
    if docs.is_symlink() or not topics:
        raise ValueError("A real docs directory and explicit public topics are required")
    policy = docs / ".assetsignore"
    if policy.is_symlink() or not policy.is_file():
        raise ValueError("Missing or unsafe docs/.assetsignore")
    rules = [line.strip().lstrip("/") for line in policy.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]

    def excluded(rel):
        return any(fnmatchcase(rel, rule + "*" if rule.endswith("/") else rule)
                   or ("/" not in rule and any(fnmatchcase(part, rule) for part in rel.split("/")))
                   for rule in rules)

    members = {topic: set() for topic in topics}
    for topic in topics:
        if (not re.fullmatch(r"[\w+-]+", topic) or topic.startswith("_")
                or topic in {"papers", "notes", "manual", "public", "img"}
                or excluded(f"{topic}/index.html")
                or not _check_path(docs, f"{topic}/index.html").is_file()):
            raise ValueError(f"Invalid or excluded topic: {topic}")
    files = set()

    def add(rel, *, required=False):
        path = _check_path(docs, rel)
        if path.is_file() and not excluded(rel):
            files.add(rel)
        elif required:
            raise ValueError(f"Missing or excluded required asset: {rel}")

    for rel in _STATIC:
        add(rel)
    public = _check_path(docs, "public")
    for page in public.glob("*.pdf"):
        if not page.name.startswith("."):
            add(f"public/{page.name}")

    index = _check_path(docs, "papers/_papers_index.json")
    if not index.is_file():
        raise ValueError("Missing canonical papers index")
    strict = os.getenv("PC_FIGURE_POLICY") == "strict"
    licenses = {}
    restricted = set()
    rows = json.loads(index.read_bytes())
    if not isinstance(rows, list):
        raise ValueError("Invalid canonical papers index")
    for row_number, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("Invalid paper record")
        assigned = row.get("topics", [])
        if not isinstance(assigned, list):
            raise ValueError("Invalid paper topics")
        # Cards and networks also include primary-only matches. Reject a stale
        # public primary before skipping otherwise private records.
        primary = row.get("primary_topic")
        if isinstance(primary, str) and primary in members and primary not in assigned:
            raise ValueError(f"Public primary_topic {primary!r} missing from topics "
                             f"at papers/_papers_index.json[{row_number}]")
        shared = members.keys() & set(assigned)
        if not shared:
            continue
        slug = row.get("slug")
        if not isinstance(slug, str) or "/" in slug:
            raise ValueError("Invalid public paper slug")
        if slug in licenses:
            raise ValueError(f"Duplicate public paper slug: {slug}")
        licenses[slug] = license_util.normalize(row.get("license"))
        if license_util.is_nd(licenses[slug]) and os.getenv("PC_ND_POLICY") != "show":
            restricted.add(slug)
        for topic in shared:
            members[topic].add(slug)
        add(f"papers/{slug}/index.html", required=True)
        if license_util.figure_public_ok(licenses[slug], strict=strict):
            figures = _check_path(docs, f"papers/{slug}/figures")
            for path in figures.glob("fig*"):
                if re.fullmatch(r"fig\d+\.(?:png|webp|jpg|jpeg)", path.name):
                    add(f"papers/{slug}/figures/{path.name}")

    for topic, slugs in members.items():
        if not slugs:
            raise ValueError(f"No indexed papers for public topic: {topic}")
        for path in (docs / topic).iterdir():
            if _TOPIC_ASSET.fullmatch(path.name):
                add(f"{topic}/{path.name}")
        search = _check_path(docs, f"{topic}/_search_index.json")
        if search.is_file() and not excluded(f"{topic}/_search_index.json"):
            if "emb_file" in _search(search, slugs, restricted):
                add(f"{topic}/_search_index_emb.bin", required=True)
            add(f"{topic}/_search_index.json", required=True)
    convertible = {rel for rel in files if rel.startswith("papers/") and rel.endswith(".png")
                   and not excluded(rel[:-4] + ".webp")}
    return sorted(files), members, licenses, restricted, convertible


def plan_assets(docs: Path, topics: list[str]) -> list[str]:
    """Return relative paths without modifying the private working tree."""
    return _plan(Path(docs), topics)[0]


def stage_assets(docs: Path, destination: Path, topics: list[str], *,
                 render=None, connection_view=None, prepare_figures=None) -> list[str]:
    """Build and verify an isolated public tree. Discard staging on any exception."""
    docs, destination = Path(docs), Path(destination)
    if (destination.is_symlink() or destination.resolve().is_relative_to(docs.resolve())
            or destination.exists() and any(destination.iterdir())):
        raise ValueError("Use a separate empty staging directory")
    plan = _plan(docs, topics)
    files, members, licenses, restricted, convertible = plan
    allowed = set(files)
    feed_rows = None
    for rel in files:
        src = _check_path(docs, rel)
        dst = destination / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if render and src.name == "index.html" and rel != "index.html":
            # These local pages may contain private data. Generate fresh copies.
            continue
        if src.name == "feed.xml":
            # Cached feeds and classification assignments can predate removals.
            # Select members and suppress ND summaries before sorting and capping.
            if feed_rows is None:
                index = _check_path(docs, "papers/_papers_index.json")
                feed_rows = json.loads(index.read_bytes())
            topic = src.parent.name
            rows = [dict(row, essence="") if row["slug"] in restricted else row
                    for row in feed_rows if row.get("slug") in members[topic]
                    and topic in row.get("topics", [])]
            xml, _ = render_feed(topic, rows)
            dst.write_text(xml, encoding="utf-8")
        elif src.name == "_search_index.json":
            data = _public_search(src, members[src.parent.name], restricted, allowed)
            dst.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        elif src.name == "_paper_connections.json":
            # Neighbours can belong to other, local-only topics.
            topic_members = members[src.parent.name]
            links = json.loads(src.read_bytes())
            public = {slug: [edge for edge in edges if edge["slug"] in topic_members]
                      for slug, edges in links.items() if slug in topic_members}
            if connection_view:
                public = connection_view(public)
            for edges in public.values():
                for edge in edges:
                    if (edge.keys() - {"slug", "relation", "basis", "evidence"}
                            or (edge.get("evidence") or {}).keys() - {"cosine"}):
                        raise ValueError(f"Unredacted paper connections: {rel}")
            dst.write_text(json.dumps(public, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        else:
            shutil.copyfile(src, dst)
    if render:
        render(destination, members, licenses)
    if prepare_figures and convertible:
        prepare_figures([str(_check_path(destination, rel)) for rel in sorted(convertible)])
        for rel in convertible:
            if not (destination / rel).exists():
                allowed.remove(rel)
                allowed.add(rel[:-4] + ".webp")
    staged = set()
    for dst in destination.rglob("*"):
        rel = dst.relative_to(destination).as_posix()
        if dst.is_symlink():
            raise ValueError(f"Symlink in staged tree: {rel}")
        if not dst.is_dir():
            staged.add(rel)
    if staged != allowed:
        raise ValueError("Staged assets differ from the public plan")
    for rel in staged:
        dst = destination / rel
        if dst.suffix in {".html", ".json", ".xml", ".js", ".md"}:
            text = dst.read_text(encoding="utf-8")
            # Static manuals contain example request fields and file URLs.
            if _SECRETS.search(text) or (dst.suffix != ".md" and _PRIVATE.search(text)):
                raise ValueError(f"Sensitive content in public asset: {rel}")
    if render and plan != _plan(docs, topics):
        raise ValueError("Public scope or licenses changed while staging")
    return sorted(staged)
