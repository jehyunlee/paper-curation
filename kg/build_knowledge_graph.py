#!/usr/bin/env python3
"""Build independently versioned graph views, with verified internal citations.

Inputs are never modified. Bibliography is opened in SQLite read-only mode.
The browser reads catalog.json and one view, never the archival graph.json.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import byline, affiliations, snapshots, relations, citations, concepts, graph_store, doi_recovery
else:
    import byline, affiliations, snapshots, relations, citations, concepts, graph_store, doi_recovery

from pipeline.lib.paper_identity import work_ids

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs/papers/_papers_index.json"
DB = ROOT / ".cache/bibliography.sqlite3"
SCHEMA = "paper-curation-kg-3"
GUESSED_AFFILIATIONS = affiliations.GUESSED


def text(value) -> str:
    return unicodedata.normalize("NFC", str(value or "")).strip()


def node(nodes, ident, kind, label, **attrs):
    if ident and ident not in nodes:
        nodes[ident] = {"id": ident, "kind": kind, "label": text(label), **attrs}


def edge(edges, src, target, relation, *, provenance="", **attrs):
    """Endpoint fields are reserved; source evidence has its own property."""
    if {"source", "target", "relation"}.intersection(attrs):
        raise ValueError("Edge endpoint fields cannot be supplied as attributes")
    if not src or not target or src == target:
        return
    item = edges.setdefault((src, target, relation),
                            {"source": src, "target": target, "relation": relation})
    if provenance:
        sources = item.setdefault("provenance", [])
        for value in ([provenance] if isinstance(provenance, str) else provenance):
            if value and value not in sources:
                sources.append(value)
    for key, value in attrs.items():
        if value not in (None, "", [], {}):
            item[key] = value


def db_rows(path: Path):
    if not path.is_file():
        return {key: [] for key in ("papers", "authors", "affiliations", "institutions",
                                    "paper_institutions", "related")}
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")
    def optional(table, alias, field, default="NULL"):
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        return f"{alias}.{field}" if field in cols else default
    def extra(table, alias, names):
        return ",".join(f"{optional(table, alias, name)} AS {name}" for name in names.split())
    queries = {
        "papers": f"""SELECT slug,{optional('papers','p','metadata_json')} AS metadata_json,
            {extra("papers", "p", "publication_date document_type arxiv_id doi published_online_date preprint_date title")} FROM papers p""",
        "authors": f"""SELECT p.slug,a.author_id,a.display_name,pa.author_order,
            pa.is_first_author,pa.is_corresponding_author,{optional('paper_authors','pa','source')} AS source
            FROM paper_authors pa
            JOIN papers p ON p.paper_id=pa.paper_id JOIN authors a ON a.author_id=pa.author_id""",
        "affiliations": f"""SELECT p.slug,a.author_id,a.display_name,i.institution_id,pai.source,
            {optional('paper_author_institutions','pai','author_order')} AS author_order
            FROM paper_author_institutions pai JOIN papers p ON p.paper_id=pai.paper_id
            JOIN authors a ON a.author_id=pai.author_id
            JOIN institutions i ON i.institution_id=pai.institution_id""",
        "institutions": """SELECT institution_id,institution_name,country_name_en,
            parent_name,parent_ror_id,ror_id,name_source,source FROM institutions""",
        "paper_institutions": """SELECT p.slug,i.institution_id,pi.country_name,pi.source
            FROM paper_institutions pi JOIN papers p ON p.paper_id=pi.paper_id
            JOIN institutions i ON i.institution_id=pi.institution_id""",
        "related": f"""SELECT p.slug,q.slug related_slug,pc.relation,pc.reason,pc.source,
            {extra("paper_connections", "pc", "model topics generated_at evidence")}
            FROM paper_connections pc JOIN papers p ON p.paper_id=pc.paper_id
            JOIN papers q ON q.paper_id=pc.related_paper_id""",
    }
    try:
        return {key: [dict(row) for row in conn.execute(query)] for key, query in queries.items()}
    finally:
        conn.close()


def _classification_edges(nodes, edges, pid, topic, cls):
    """Use explicit category/subcategory assignments, never name similarity."""
    tid = f"topic:{topic}"
    categories = [text(c) for c in cls.get("all_categories", []) if text(c)]
    primary = text(cls.get("primary_category"))
    if primary and primary not in categories:
        categories.append(primary)
    subcategories = dict(cls.get("sub_categories", {}) or {})
    if primary and cls.get("sub_category") and primary not in subcategories:
        subcategories[primary] = cls["sub_category"]
    for category in subcategories:
        if text(category) and text(category) not in categories:
            categories.append(text(category))
    for category in categories:
        cid = f"category:{topic}:{category}"
        node(nodes, cid, "category", category, topic=topic)
        edge(edges, tid, cid, "has_category", provenance="papers_index.classifications")
        edge(edges, pid, cid, "category", provenance="papers_index.classifications",
             primary=category == primary)
    for category, subcategory in subcategories.items():
        category, subcategory = text(category), text(subcategory)
        if not category or not subcategory:
            continue
        cid = f"category:{topic}:{category}"
        sid = f"subcategory:{topic}:{category}:{subcategory}"
        node(nodes, sid, "subcategory", subcategory, topic=topic, category=category)
        edge(edges, cid, sid, "has_subcategory", provenance="papers_index.classifications")
        edge(edges, pid, sid, "subcategory", provenance="papers_index.classifications")


def annotate(nodes, edges):
    degree = Counter(link[side] for link in edges for side in ("source", "target"))
    members = affiliations.paper_members({n["id"]: n for n in nodes}, edges)
    for item in nodes:
        item["degree"] = degree[item["id"]]
        item["paper_count"] = 1 if item["kind"] == "paper" else len(members[item["id"]])


def build(index_path=INDEX, db_path=DB, *, findings=None):
    findings = [] if findings is None else findings
    rows = json.loads(Path(index_path).read_text(encoding="utf-8"))
    papers = {text(row["slug"]): row for row in rows if isinstance(row, dict) and row.get("slug")}
    data = db_rows(Path(db_path))
    papers, recovered = doi_recovery.project(Path(index_path).parent, papers, data["papers"])
    grouped = work_ids(papers.values(), Path(index_path).parent, findings)
    nodes, edges = {}, {}
    db_authors = defaultdict(list)
    db_affiliations = defaultdict(list)
    db_metadata = {}
    records = dict(papers)
    for row in data["papers"]:
        key = text(row["slug"])
        if key in papers:
            records[key] = {**papers[key], **{k: v for k,v in row.items() if v and k != "metadata_json"}}
        try:
            meta = json.loads(row.pop("metadata_json") or "{}")
        except (ValueError, TypeError):
            meta = {}
        if isinstance(meta, dict) and meta.get("byline_source"):
            db_metadata[text(row["slug"])] = meta
    for row in data["affiliations"]:
        if row["source"] not in GUESSED_AFFILIATIONS:
            db_affiliations[text(row["slug"])].append(row)
    valid_affiliations = []
    for row in data["authors"]:
        if text(row["slug"]) in papers:
            db_authors[text(row["slug"])].append(row)
    for slug, paper in papers.items():
        pid = f"paper:{slug}"
        topics = list(dict.fromkeys(text(t) for t in paper.get("topics", []) or [] if text(t)))
        slots, accepted = byline.reconcile(
            Path(index_path).parent, slug, paper.get("authors") or [], db_authors[slug],
            db_affiliations[slug], db_metadata.get(slug, {}), findings, paper=paper)
        valid_affiliations.extend(accepted)
        node(nodes, pid, "paper", paper.get("title") or slug, slug=slug,
             date=paper.get("date", ""), authors=[name for name, _ in slots.values()],
             work_id=grouped.get(slug, pid),
             **({"doi_evidence": paper["doi_evidence"]} if paper.get("doi_evidence") else {}),
             doi_status=paper.get("doi_status") or ("unverified" if paper.get("doi") else "missing"),
             doi=paper.get("doi", "") if paper.get("doi_status") not in {"missing", "conflict"} else "", essence=paper.get("essence", ""), topics=topics,
             classifications=paper.get("classifications", {}), citation_count=paper.get("citation_count"))
        # Missing names are scoped to this paper. A name in another paper never
        # asserts person identity; shared identities come only from DB author IDs.
        for position, (name, row) in slots.items():
            if row is None:
                aid = f"author:index:{slug}:{position}"
                node(nodes, aid, "author", name, identity_scope="paper", paper_slug=slug)
                edge(edges, pid, aid, "authored", provenance="papers_index.authors", author_order=position)
                continue
            aid = f"author:db:{row['author_id']}"
            node(nodes, aid, "author", row["display_name"], author_id=row["author_id"])
            source = ("bibliography.paper_authors" if "is_first_author" in row
                      else "bibliography.paper_author_institutions")
            edge(edges, pid, aid, "authored", provenance=[source, row.get("source")],
                 author_order=position, first_author=position == 1,
                 corresponding=bool(row.get("is_corresponding_author")))
        for topic in topics:
            tid = f"topic:{topic}"
            node(nodes, tid, "topic", topic, topic=topic)
            edge(edges, pid, tid, "classified_in", provenance="papers_index.topics")
            cls = (paper.get("classifications") or {}).get(topic)
            if isinstance(cls, dict):
                _classification_edges(nodes, edges, pid, topic, cls)

    institution_rows = {row["institution_id"]: row for row in data["institutions"]}
    used_institutions = {row["institution_id"] for row in data["paper_institutions"]
                         if text(row["slug"]) in papers}
    used_institutions.update(row["institution_id"] for row in valid_affiliations)
    ror_ids = {row["ror_id"]: row["institution_id"] for row in data["institutions"]
               if row["ror_id"] and row["institution_id"] in used_institutions}
    qualified = defaultdict(list)
    for ident in used_institutions:
        entry = institution_rows[ident]
        label, country = text(entry["institution_name"]), text(entry["country_name_en"])
        if entry["ror_id"] and country:
            qualified[f"{label} ({country})".casefold()].append(ident)
    for ident in sorted(used_institutions):
        row = institution_rows[ident]
        iid = f"institution:{ident}"
        node(nodes, iid, "institution", row["institution_name"], institution_id=ident, ror_id=row["ror_id"],
             country=text(row["country_name_en"]))
        country = text(row["country_name_en"])
        provenance = row["name_source"] or row["source"] or "bibliography.institutions"
        if country:
            cid = f"country:{country}"
            node(nodes, cid, "country", country)
            edge(edges, iid, cid, "located_in", provenance=provenance)
        parent = text(row["parent_name"])
        if parent and parent.casefold() != text(row["institution_name"]).casefold():
            parent_ident = ror_ids.get(row["parent_ror_id"])
            # A country explicitly present in the parent name is evidence.
            # A child's location alone cannot identify its parent.
            alternatives = qualified[parent.casefold()]
            if not row["parent_ror_id"] and len(alternatives) == 1:
                parent_ident = alternatives[0]
            if parent_ident is not None:
                parent_id = f"institution:{parent_ident}"
            else:
                parent_ror = text(row["parent_ror_id"])
                identity = parent_ror or f"{parent}:{country or iid}"
                parent_id = f"institution-parent:{identity}"
                node(nodes, parent_id, "institution_parent", parent, ror_id=parent_ror,
                     country_hint="" if parent_ror else country)
            edge(edges, iid, parent_id, "part_of", provenance=provenance)
    for row in data["paper_institutions"]:
        if text(row["slug"]) in papers:
            edge(edges, f"paper:{text(row['slug'])}", f"institution:{row['institution_id']}",
                 "affiliated_with", provenance=row["source"], country=row["country_name"])
    for row in valid_affiliations:
        aid = f"author:db:{row['author_id']}"
        iid = f"institution:{row['institution_id']}"
        edge(edges, aid, iid, "author_affiliated_with", provenance=row["source"])
        link = edges[aid, iid, "author_affiliated_with"]
        slug = text(row["slug"])
        support = link.setdefault("papers", {}).setdefault(slug, {
            "date": papers[slug].get("date", ""), "sources": []})
        if row.get("order_evidence"):
            support.setdefault("order_evidence", []).append(row["order_evidence"])
        if row["source"] not in support["sources"]:
            support["sources"].append(row["source"])
        edge(edges, f"paper:{text(row['slug'])}", f"institution:{row['institution_id']}",
             "affiliated_with", provenance=row["source"])
    directional = relations.project(data["related"], papers, records, edges, findings, folder=Path(index_path).parent)
    citation_counts = citations.project(Path(index_path).parent, papers, records, edges, findings, grouped)
    citation_counts["co_cited_pairs"] = len(citations.co_citation(edges))
    citation_counts["coupled_pairs"] = len(citations.bibliographic_coupling(edges))
    concept_counts = concepts.project(Path(index_path).parent, papers, nodes, edges)
    for item in edges.values():
        if item["relation"] == "affiliated_with":
            item["confirmed"] = affiliations.confirmed(item)
        if item["source"] not in nodes or item["target"] not in nodes:
            raise ValueError(f"Unknown graph endpoint: {item['source']} -> {item['target']}")
    node_list, edge_list = list(nodes.values()), list(edges.values())
    annotate(node_list, edge_list)
    db_slugs = {text(row["slug"]) for row in data["papers"]}
    missing = len(papers.keys() - db_slugs)
    stale = len(db_slugs - papers.keys())
    warnings = []
    if missing or stale:
        warnings.append(f"서지 DB와 논문 색인의 범위가 다릅니다: DB 누락 {missing}편, 색인 밖 DB 항목 {stale}편. 전체 논문은 색인 기준으로 보존했습니다.")
    return {"metadata": {
        "schema_version": SCHEMA, "scope": "all_papers", "citation_edges": bool(citation_counts["confirmed"]),
        "citations": citation_counts, "concepts": concept_counts, "doi_recovery": recovered,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inputs": {"papers_index": str(index_path), "bibliography_db": str(db_path), "paper_count": len(papers)},
        "warnings": warnings,
        "counts": {"relation_status": directional, "unconfirmed_affiliations": sum(e.get("confirmed") is False for e in edge_list),
                   "unique_works": len(papers) - len(grouped) + len(set(grouped.values())), "nodes": len(nodes), "edges": len(edges),
                   "nodes_by_kind": dict(Counter(n["kind"] for n in node_list)),
                   "edges_by_relation": dict(Counter(e["relation"] for e in edge_list))}},
        "nodes": node_list, "edges": edge_list}


def safe_topic_filename(topic):
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", topic).strip("-")[:64] or "topic"
    digest = hashlib.sha256(topic.encode()).hexdigest()[:8]
    return f"views/topic-{slug}-{digest}.json"


def browser_views(graph):
    """Short IDs stay identical across views; original slug remains on papers."""
    ids = snapshots.node_ids(graph)
    nodes, edges = graph["nodes"], graph["edges"]
    topic_ids = [node["topic"] for node in nodes if node["kind"] == "topic"]
    overview_kinds = {"paper", "author", "institution", "institution_parent", "topic", *concepts.RELATIONS}
    geography_kinds = {"paper", "institution", "institution_parent", "country"}
    metadata = graph["metadata"]
    catalog = {"schema_version": SCHEMA, "generated_at": metadata["generated_at"],
               "paper_count": metadata["inputs"]["paper_count"], "views": [], "topics": [],
               "warnings": metadata["warnings"], "citation_edges": metadata.get("citation_edges", False)}
    if metadata.get("snapshot_id"):
        catalog["snapshot_id"] = metadata["snapshot_id"]
    payloads = {}

    def make_view(view_id, label, filename, selected, topic=None, allowed_relations=None):
        keep = {node["id"] for node in selected}
        selected_edges = [link for link in edges if link["source"] in keep and link["target"] in keep
                          and (allowed_relations is None or link["relation"] in allowed_relations)
                          and (not topic or not link.get("topics") or topic in link["topics"])]
        degree = Counter(endpoint for link in selected_edges for endpoint in (link["source"], link["target"]))
        slim_nodes = []
        for item in selected:
            result = {key: item[key] for key in ("kind", "label", "slug", "date", "doi", "doi_status", "work_id", "topics", "topic", "category", "paper_count", "identity_scope", "ror_id", "institution_id", "author_id", "country", "country_hint")
                      if item.get(key) not in (None, "", [], {})}
            result["id"] = ids[item["id"]]
            result["degree"] = degree[item["id"]]
            if item["kind"] == "paper":
                result["essence"] = text(item.get("essence"))[:400]
                result["authors"] = item.get("authors", [])
                if topic:
                    cls = item.get("classifications", {}).get(topic, {})
                    result["category"] = cls.get("primary_category", "")
                    result["subcategory"] = cls.get("sub_category", "")
            slim_nodes.append(result)
        slim_edges = []
        for link in selected_edges:
            item = {"source": ids[link["source"]], "target": ids[link["target"]], "relation": link["relation"]}
            if link["relation"] in {"affiliated_with", "author_affiliated_with", "located_in", "part_of", "related_paper", "cites", *concepts.RELATIONS.values()}:
                item["provenance"] = link.get("provenance", [])
            if "confirmed" in link:
                item["confirmed"] = link["confirmed"]
            if link.get("relation_label"):
                item["relation_label"] = relations.for_answer(link)["relation_label"]
            if link.get("direction_status"):
                item["direction_status"] = link["direction_status"]
            slim_edges.append(item)
        paper_count = sum(node["kind"] == "paper" for node in selected)
        record = {"id": view_id, "label": label, "file": filename, "paper_count": paper_count,
                  "node_count": len(slim_nodes), "edge_count": len(slim_edges)}
        payloads[filename] = {"metadata": {
            **record, **({"snapshot_id": metadata["snapshot_id"]} if metadata.get("snapshot_id") else {}), "schema_version": SCHEMA, "generated_at": metadata["generated_at"],
            "scope": "topic" if topic else "all_papers", "topic": topic,
            "citation_edges": metadata.get("citation_edges", False), "classification_source": "papers_index.classifications",
            "authorship_source": "bibliography DB; paper-scoped index names for missing DB authors",
            "warnings": metadata["warnings"]}, "nodes": slim_nodes, "edges": slim_edges}
        return record

    catalog["views"].append(make_view("overview", "전체 관계", "views/overview.json",
                                      [node for node in nodes if node["kind"] in overview_kinds]))
    catalog["views"].append(make_view("geography", "국가·기관", "views/geography.json",
                                      [node for node in nodes if node["kind"] in geography_kinds],
                                      allowed_relations={"affiliated_with", "located_in", "part_of"}))
    for topic in sorted(topic_ids):
        relevant = {n["id"] for n in nodes if n["kind"] == "paper" and topic in n.get("topics", [])}
        terms = {e["target"] for e in edges if e["source"] in relevant and e["relation"] in concepts.RELATIONS.values()}
        selected = [node for node in nodes
                    if node["id"] in terms or (node["kind"] == "paper" and topic in node.get("topics", []))
                    or (node["kind"] in {"topic", "category", "subcategory"} and node.get("topic") == topic)]
        catalog["topics"].append(make_view(topic, topic, safe_topic_filename(topic), selected, topic=topic,
                                          allowed_relations={"classified_in", "category", "subcategory",
                                                     "has_category", "has_subcategory", "related_paper", "cites", *concepts.RELATIONS.values()}))
    return catalog, payloads


def write_json(path, value, *, pretty=False, compressed=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(value, ensure_ascii=False, indent=2 if pretty else None,
                         separators=None if pretty else (",", ":")) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)
    if compressed:
        gz_path = path.with_suffix(path.suffix + ".gz")
        temporary = gz_path.with_suffix(gz_path.suffix + ".tmp")
        temporary.write_bytes(gzip.compress(content.encode("utf-8"), compresslevel=6, mtime=0))
        temporary.replace(gz_path)
    return len(content.encode("utf-8"))


def write_snapshot(output, graph):
    graph_store.build(output, graph)
    catalog, payloads = browser_views(graph)
    write_json(output / "graph.json", graph)
    write_json(output / "metadata.json", graph["metadata"], pretty=True)
    for filename, payload in payloads.items():
        size = write_json(output / filename, payload, compressed=True)
        record = next(entry for entry in catalog["views"] + catalog["topics"] if entry["file"] == filename)
        record["bytes"] = size
        record["gzip_bytes"] = (output / (filename + ".gz")).stat().st_size
    write_json(output / "catalog.json", catalog, pretty=True, compressed=True)
    for record in catalog["views"] + catalog["topics"]:
        path = output / record["file"]
        if path.stat().st_size != record["bytes"] or gzip.decompress(
                path.with_suffix(".json.gz").read_bytes()) != path.read_bytes():
            raise ValueError(f"Incomplete view: {path.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", type=Path, default=INDEX)
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--output", type=Path, default=ROOT / "kg")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Only check active KG freshness")
    modes.add_argument("--refresh", action="store_true", help="Rebuild only if inputs changed")
    args = parser.parse_args()
    if args.check:
        status = snapshots.freshness(args.output.resolve(), args.index, args.db)
        print(json.dumps({"status": status}))
        return int(status != "fresh")
    try:
        previous = snapshots.resolve(args.output.resolve())
    except (ValueError, OSError):
        previous = None
    path = snapshots.publish(args.output, args.index, args.db, build, write_snapshot, force=not args.refresh)
    print((path / "metadata.json").read_text(encoding="utf-8"))
    if path != previous:
        if __package__:
            from . import quality_checks
        else:
            import quality_checks
        quality_checks.report(args.output, args.index.parent)
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "pipeline"))
    from _env_guard import force_py312
    force_py312()
    raise SystemExit(main())
