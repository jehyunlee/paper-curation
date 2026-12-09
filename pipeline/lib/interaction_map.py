"""Category interaction map: the main figure for single-venue topics.

A conference snapshot has no time axis, so instead of a research timeline the
topic's categories are laid out in space (the UMAP centroid of each category's
papers) and joined by arrows for the strongest cross-category links in the
topic's paper-connection graph.

This module is deterministic: it picks the categories, positions and arrows
from data. generate_timelines asks the LLM only for each arrow's direction and
wording (grounded in sampled linked paper pairs) and draws the resulting spec
with lib/interaction_map_figure.py. The topic page lists the same arrows with
their link counts under the image.

Each category's figure is the same kind of map one level down: the category's
sub-themes (the papers' sub_category) joined by their strongest links
(``SUBTHEME_SPEC_FILE`` holds one spec per category, ``subtheme_image`` names
the image).

A topic uses the maps once ``SPEC_FILE`` exists in its directory; delete it
(and ``IMAGE_FILE``) to return the topic to timelines.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
from collections import Counter, defaultdict

from lib.categories import category_slug

SPEC_FILE = "_category_interactions.json"
IMAGE_FILE = "category_interaction_map.png"
# {category: spec, or None when its sub-themes have no links to draw}
SUBTHEME_SPEC_FILE = "_subtheme_interactions.json"
MAX_SUBTHEMES = 10
SPEC_VERSION = 2  # One-way labels require unopposed typed evidence.

# Direction of flow a typed relation states between linked papers:
# +1 source -> target, -1 target -> source (lib/relation_explanations.py:
# foundation = target is the source's basis; extension/application = target
# builds on / applies the source). alternative and counterpoint state none.
_FLOW = {"extension": 1, "application": 1, "foundation": -1}
DIRECTIONS = ("a->b", "b->a", "both")


def uses_map(topic_dir):
    return os.path.exists(os.path.join(topic_dir, SPEC_FILE))


def subtheme_image(category):
    return f"subtheme_map_{category_slug(category)}.png"


def load_subtheme_specs(topic_dir):
    path = os.path.join(topic_dir, SUBTHEME_SPEC_FILE)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_interaction_data(papers, connections, umap_coords, titles, *,
                           group="primary_category", max_nodes=None,
                           max_edges=12, samples=6):
    """Nodes, positions and selected cross-node edges.

    papers: [{"slug", group}]: a topic's papers grouped by primary_category, or
    one category's papers grouped by sub_category. Only the ``max_nodes``
    largest groups are kept (links to the rest are ignored).
    connections: the topic's _paper_connections.json (source -> [edge]).
    umap_coords: slug -> {"x", "y", ...}; nodes without coordinates get
    no position. Every node keeps its strongest partner, then the rest of
    the edges are filled by affinity (links / sqrt(size_a * size_b), so large
    nodes do not take every arrow) up to ``max_edges``.
    """
    cat = {p["slug"]: p[group] for p in papers
           if p.get(group) and p[group] != "Other"}
    sizes = Counter(cat.values())
    if max_nodes and len(sizes) > max_nodes:
        keep = set(sorted(sizes, key=lambda c: (-sizes[c], c))[:max_nodes])
        cat = {s: c for s, c in cat.items() if c in keep}
        sizes = Counter(cat.values())
    links, flows, pairs = Counter(), Counter(), defaultdict(list)
    for src, edges in connections.items():
        a = cat.get(src)
        if not a:
            continue
        for e in edges:
            tgt = e.get("slug")
            b = cat.get(tgt)
            if not b or b == a:
                continue
            key = tuple(sorted((a, b)))
            links[key] += 1
            step = _FLOW.get(e.get("relation"))
            if step:
                flows[(a, b) if step > 0 else (b, a)] += 1
            pairs[key].append((src, tgt, e))

    affinity = {k: n / math.sqrt(sizes[k[0]] * sizes[k[1]]) for k, n in links.items()}
    positions = _positions(cat, umap_coords)
    edges = []
    for a, b in _select_edges(sizes, affinity, max_edges):
        edges.append({
            "a": a, "b": b, "links": links[(a, b)],
            "affinity": round(affinity[(a, b)], 3),
            "flow_ab": flows[(a, b)], "flow_ba": flows[(b, a)],
            "evidence": _evidence(pairs[(a, b)], cat, titles, samples),
        })
    categories = [{"name": c, "papers": sizes[c], **positions.get(c, {})}
                  for c in sorted(sizes, key=lambda c: (-sizes[c], c))]
    # The labels depend on categories and edges, not on the layout: a layout
    # change alone must not pay for new labels.
    label_inputs = {"version": SPEC_VERSION,
                    "categories": [[c["name"], c["papers"]] for c in categories],
                    "edges": edges}
    return {"categories": categories, "edges": edges,
            "input_hash": hashlib.sha256(json.dumps(
                label_inputs, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()}


def _select_edges(sizes, affinity, max_edges):
    ranked = sorted(affinity, key=lambda k: (-affinity[k], k))
    chosen = []
    for c in sorted(sizes, key=lambda c: (-sizes[c], c)):
        best = next((k for k in ranked if c in k), None)
        if best and best not in chosen:
            chosen.append(best)
    for k in ranked:
        if len(chosen) >= max_edges:
            break
        if k not in chosen:
            chosen.append(k)
    return sorted(chosen, key=lambda k: (-affinity[k], k))


def _positions(cat, umap_coords):
    """Category centroids scaled to 10-90 (x from the left, y from the top).
    They seed the figure layout, which also separates coinciding centroids."""
    pts = defaultdict(list)
    for slug, c in cat.items():
        xy = umap_coords.get(slug)
        if xy and "x" in xy and "y" in xy:
            pts[c].append((xy["x"], xy["y"]))
    cen = {c: (sum(x for x, _ in v) / len(v), sum(y for _, y in v) / len(v))
           for c, v in pts.items()}
    if not cen:
        return {}
    xs = [x for x, _ in cen.values()]
    ys = [y for _, y in cen.values()]

    def scale(v, lo, hi):
        return 50 if hi == lo else round(10 + 80 * (v - lo) / (hi - lo))

    return {c: {"x": scale(x, min(xs), max(xs)),
                "y": scale(max(ys) - (y - min(ys)), min(ys), max(ys))}
            for c, (x, y) in cen.items()}


def with_layout(spec, data):
    """The saved spec with the current positions (labels unchanged)."""
    pos = {c["name"]: {k: c[k] for k in ("x", "y") if k in c} for c in data["categories"]}
    cats = []
    for c in spec["categories"]:
        base = {k: v for k, v in c.items() if k not in ("x", "y")}
        cats.append(base | pos.get(c["name"], {}))
    return spec | {"categories": cats}


def _evidence(pairs, cat, titles, samples):
    """Directed relations first, then the most similar pairs; one per paper pair."""
    def order(item):
        src, tgt, e = item
        cosine = (e.get("evidence") or {}).get("cosine") or 0
        return (e.get("relation") not in _FLOW, -cosine, src, tgt)

    seen, out = set(), []
    for src, tgt, e in sorted(pairs, key=order):
        key = frozenset((src, tgt))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "source": titles.get(src, src), "source_category": cat[src],
            "target": titles.get(tgt, tgt), "target_category": cat[tgt],
            "relation": e.get("relation", ""),
            "reason": (e.get("reason") or "")[:300],
        })
        if len(out) >= samples:
            break
    return out


def label_prompt(data, context, topic, *, parent=None):
    """Prompt asking for each arrow's direction and wording, and node taglines.

    context: node name -> short notes (a category's main sub-themes, or a
    sub-theme's focus and sample papers). ``parent`` makes it a sub-theme map
    of that category."""
    unit, units = ("sub-theme", "sub-themes") if parent else ("category", "categories")
    if parent:
        lines = [
            f'You are mapping how the sub-themes of the research category "{parent}" at '
            f'one conference ("{topic}") interact. This is a single-venue snapshot: there '
            "is no time axis.",
            "",
            "Sub-themes (paper count; focus and sample papers):",
        ]
    else:
        lines = [
            f'You are mapping how the research categories of one conference ("{topic}") '
            "interact. This is a single-venue snapshot: there is no time axis.",
            "",
            "Categories (paper count; main sub-themes):",
        ]
    for c in data["categories"]:
        subs = "; ".join(context.get(c["name"], [])[:4])
        lines.append(f"- {c['name']} ({c['papers']} papers){': ' + subs if subs else ''}")
    lines += [
        "",
        f"Selected {unit} pairs. `links` counts paper-to-paper links between the two "
        f"{units} in the connection graph. `directed` counts links whose recorded "
        "relation states a direction (one paper is the foundation of, is extended by, or "
        "is applied in the other); X->Y counts flows from X to Y. Evidence lists sample "
        "linked paper pairs with the recorded reason (Korean).",
    ]
    for i, e in enumerate(data["edges"], 1):
        lines.append("")
        lines.append(f"[pair {i}] A = {e['a']} | B = {e['b']} | links {e['links']} | "
                     f"directed A->B {e['flow_ab']}, B->A {e['flow_ba']}")
        for ev in e["evidence"]:
            lines.append(f"  - \"{ev['source']}\" ({ev['source_category']}) -> "
                         f"\"{ev['target']}\" ({ev['target_category']}) "
                         f"[{ev['relation']}]: {ev['reason']}")
    lines += [
        "",
        f"For each selected pair of {units}, identify the concrete shared research question, "
        "method, dataset or evaluation task in the evidence. The map is selective.",
        '- direction: use "both" for association, not a claim of mutual influence. '
        'Only use "a->b" when A->B is positive, B->A is zero AND the sample supports it; '
        'use "b->a" only in the converse case.',
        "- label: English, 2-6 words, naming the concrete research topic (e.g. "
        '"KV-cache compression", "reward models", "attack benchmarks"). Never vague words '
        'such as "synergy", "connection" or "interaction".',
        "- description_ko: one Korean sentence (at most 80 characters) stating the "
        "shared research focus. Even typed links are recorded paper relationships, not "
        "proof of causation, adoption, historical lineage or field-wide influence.",
        f"Give each shown {unit} a tagline: English, 3-6 words, saying what it studies.",
        "",
        "Return only JSON:",
        f'{{"categories": {{"<{unit} name>": "<tagline>", ...}},',
        ' "edges": [{"pair": 1, "direction": "a->b", "label": "...", "description_ko": "..."}, ...]}',
    ]
    return "\n".join(lines)


def subtheme_context(papers, summary_subthemes, connections, titles):
    """Label-prompt notes per sub-theme: its summary (references stripped) and
    the titles of its two most-linked papers."""
    degree = Counter()
    for src, edges in connections.items():
        for e in edges:
            degree[src] += 1
            degree[e.get("slug")] += 1
    members = defaultdict(list)
    for p in papers:
        if p.get("sub_category"):
            members[p["sub_category"]].append(p["slug"])
    out = {}
    for name, slugs in members.items():
        notes = []
        desc = re.sub(r"\s*\[\d+\]", "", summary_subthemes.get(name, "")).strip()
        if desc:
            notes.append(desc[:260])
        top = sorted(slugs, key=lambda s: (-degree[s], s))[:2]
        notes += [f'e.g. "{titles[s]}"' for s in top if titles.get(s)]
        out[name] = notes
    return out


def parse_labels(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the interaction-label response")
    return json.loads(text[start:end + 1])


def apply_labels(data, labels):
    """Merge the LLM's wording into the data. Anything that does not cover exactly
    the selected categories and edges is rejected rather than drawn."""
    taglines = labels.get("categories") or {}
    missing = [c["name"] for c in data["categories"]
               if not str(taglines.get(c["name"], "")).strip()]
    if missing:
        raise ValueError(f"interaction labels lack taglines for: {', '.join(missing)}")
    by_pair = {item.get("pair"): item for item in labels.get("edges") or []
               if isinstance(item, dict)}
    edges = []
    for i, e in enumerate(data["edges"], 1):
        item = by_pair.get(i) or {}
        direction = (str(item.get("direction", "")).replace("→", "->")
                     .replace(" ", "").lower())
        label = str(item.get("label", "")).strip()
        desc = str(item.get("description_ko", "")).strip()
        if direction not in DIRECTIONS or not label or not desc:
            raise ValueError(f"interaction label for pair {i} ({e['a']} / {e['b']}) is "
                             f"incomplete: {item!r}")
        if not supported_direction(e, direction):
            direction = "both"
            desc = f"연결된 논문 쌍에서 다루는 공통 주제: {label}."
        edges.append({k: e[k] for k in ("a", "b", "links", "affinity", "flow_ab", "flow_ba")}
                     | {"direction": direction, "label": label, "description_ko": desc})
    return {
        "version": SPEC_VERSION,
        "input_hash": data["input_hash"],
        "categories": [c | {"tagline": str(taglines[c["name"]]).strip()}
                       for c in data["categories"]],
        "edges": edges,
    }


def supported_direction(edge, direction):
    ab, ba = edge.get("flow_ab", 0), edge.get("flow_ba", 0)
    return (direction == "both"
            or (direction == "a->b" and ab > 0 and ba == 0)
            or (direction == "b->a" and ba > 0 and ab == 0))


def current_spec(spec):
    return spec.get("version") == SPEC_VERSION and all(
        supported_direction(e, e.get("direction")) for e in spec["edges"])


def _ends(edge):
    direction = edge["direction"]
    if not supported_direction(edge, direction) or direction == "both":
        return edge["a"], "<->", edge["b"]
    if direction == "b->a":
        return edge["b"], "->", edge["a"]
    return edge["a"], "->", edge["b"]


def interaction_list_html(spec):
    """Korean list of the map's arrows for the topic page."""
    items = []
    for e in spec["edges"]:
        frm, arrow, to = _ends(e)
        glyph = "&mdash;" if arrow == "<->" else "&rarr;"
        items.append(
            f'<li><span class="ix-pair">{html.escape(frm)} {glyph} {html.escape(to)}</span>'
            f' <span class="ix-label">{html.escape(e["label"])}</span>'
            f'<span class="ix-desc">{html.escape(e["description_ko"])}</span>'
            f'<span class="ix-links">연결 {e["links"]:,}건</span></li>')
    return '<ol class="interaction-list">' + "".join(items) + "</ol>"
