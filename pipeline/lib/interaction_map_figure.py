"""Draw an interaction map (categories, or one category's sub-themes) from its
spec (lib/interaction_map.py).

The figure is drawn deterministically with matplotlib so every arrow is
exactly the spec's: right ends, right heads, nothing extra. (An image model
drew extra, missing or reversed arrows in every candidate.)

Coordinates are inches on a 13.3x7.5 canvas (1920x1080 px; text stays legible
at the topic page's ~900 px display width). Cards start at the spec positions
(UMAP centroids), then a box-aware force layout gives linked cards room for an
arrow and its label. Each arrow then picks the curvature and label spot that
keep it clear of other cards, other labels, the legend and its own arrowheads,
and the arrows are re-placed against each other. Layouts with several seed
pulls are tried and the one whose arrows and labels fit best is drawn.
"""

from __future__ import annotations

import math
import textwrap

DPI = 144
W, H = 1920 / DPI, 1080 / DPI
LINK_GAP, MIN_GAP = 1.8, 0.55          # card-edge gaps: linked pairs / any pair
MARGIN, LEGEND_SPACE = 0.25, 0.42
# Pull towards the seed position. render tries each and keeps the layout
# whose arrows and labels fit best (weaker pulls spread dense graphs).
ANCHORS = (0.01, 0.02, 0.04, 0.08)
HEAD_ZONE = 0.38                       # arrow length kept clear at each end
NAME_PT = {"LARGE": 15.5, "MEDIUM": 13.5, "SMALL": 12.5}
LABEL_PT = 10.5
LEGEND_PT, LEGEND_Y = 9.5, 0.18
ARROW_COLOR = "#6b7280"
# matplotlib tab10 with its gray (reads as "Other") replaced by teal.
PALETTE = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40), (148, 103, 189),
           (140, 86, 75), (227, 119, 194), (15, 118, 110), (188, 189, 34), (23, 190, 207)]
RADS = (0.0, 0.15, -0.15, 0.3, -0.3, 0.45, -0.45)


def size_class(papers, total):
    share = papers / (total or 1)
    return "LARGE" if share >= 0.15 else "MEDIUM" if share >= 0.05 else "SMALL"


def strength_widths(edges):
    """Within-map width: a readable baseline plus measured relative affinity."""
    peak = max((e["affinity"] for e in edges), default=0)
    return {i: 1.5 + 3 * (e["affinity"] / peak if peak else 0) for i, e in enumerate(edges)}


def _legend(unit, korean):
    if korean:
        groups = "하위 주제" if unit == "sub-theme" else "범주"
        return (f"{groups} 간 연결   ·   숫자: 논문 간 링크 수   ·   굵기: 주제 크기를 보정한 연결 강도"
                "   ·   ─ 방향 미확정   → 관계 유형이 지지하는 방향")
    groups = "sub-themes" if unit == "sub-theme" else "categories"
    return (f"Links between {groups}   ·   Number: paper links   ·   Width: size-adjusted strength"
            "   ·   — no single direction   → direction supported by typed links")


def arrow_ends(edge):
    """(tail, head, matplotlib arrowstyle) for an edge's direction."""
    if edge["direction"] == "b->a":
        return edge["b"], edge["a"], "-|>"
    return edge["a"], edge["b"], "-" if edge["direction"] == "both" else "-|>"


def _seeds(categories):
    """Spec positions (0-100, y from the top) in inches; unplaced categories go
    on an ellipse around the centre."""
    free = [c["name"] for c in categories if "x" not in c]
    out = {}
    for c in categories:
        if "x" in c:
            out[c["name"]] = (MARGIN + (W - 2 * MARGIN) * c["x"] / 100,
                              H - MARGIN - (H - 2 * MARGIN) * c["y"] / 100)
    for i, name in enumerate(free):
        t = 2 * math.pi * i / len(free)
        out[name] = (W / 2 + 0.38 * W * math.cos(t), H / 2 + 0.36 * H * math.sin(t))
    return out


def _half_extent(w, h, ux, uy):
    """Distance from a w x h box centre to its edge along unit vector (ux, uy)."""
    return min(w / 2 / abs(ux) if abs(ux) > 1e-9 else math.inf,
               h / 2 / abs(uy) if abs(uy) > 1e-9 else math.inf)


def layout_nodes(sizes, seeds, links, *, anchor=ANCHORS[-1], iterations=3000):
    """Card centres: {name: (x, y)} for card sizes {name: (w, h)} in inches.

    Springs pull linked cards to LINK_GAP apart (edge to edge), every pair is
    pushed to at least MIN_GAP, unlinked pairs prefer LINK_GAP, and a weak
    ``anchor`` pull keeps each card near its seed. The result is then stretched (never
    shrunk) to fill the canvas.
    """
    keys = sorted(sizes)
    pos = {k: list(seeds[k]) for k in keys}
    pairs = {tuple(sorted(p)) for p in links}
    for it in range(iterations):
        step = 0.32 * (1 - it / iterations) + 0.02
        force = {k: [0.0, 0.0] for k in keys}
        for i, a in enumerate(keys):
            for j, b in enumerate(keys[i + 1:], i + 1):
                dx, dy = pos[b][0] - pos[a][0], pos[b][1] - pos[a][1]
                d = math.hypot(dx, dy)
                if d < 1e-6:  # coincident seeds: separate along a fixed angle
                    t = 2.399963 * (i + j)
                    dx, dy, d = math.cos(t), math.sin(t), 1.0
                ux, uy = dx / d, dy / d
                gap = d - _half_extent(*sizes[a], ux, uy) - _half_extent(*sizes[b], ux, uy)
                linked = (a, b) in pairs
                f = 0.6 * (gap - LINK_GAP) if linked else 0.0
                if gap < MIN_GAP:
                    f -= 3.0 * (MIN_GAP - gap)
                elif not linked and gap < LINK_GAP:
                    f -= 0.4 * (LINK_GAP - gap)
                force[a][0] += f * ux
                force[a][1] += f * uy
                force[b][0] -= f * ux
                force[b][1] -= f * uy
        for k in keys:
            fx = force[k][0] + anchor * (seeds[k][0] - pos[k][0])
            fy = force[k][1] + anchor * (seeds[k][1] - pos[k][1])
            pos[k][0] += max(-0.3, min(0.3, step * fx))
            pos[k][1] += max(-0.3, min(0.3, step * fy))
            w, h = sizes[k]
            pos[k][0] = min(W - MARGIN - w / 2, max(MARGIN + w / 2, pos[k][0]))
            pos[k][1] = min(H - MARGIN - h / 2, max(LEGEND_SPACE + h / 2, pos[k][1]))
    for axis, lo, hi in ((0, MARGIN, W - MARGIN), (1, LEGEND_SPACE, H - MARGIN)):
        _stretch(pos, sizes, axis, lo, hi)
    return {k: tuple(v) for k, v in pos.items()}


def _stretch(pos, sizes, axis, lo, hi):
    """Scale centres about their middle so the cards span [lo, hi] on one axis.
    Only ever enlarges distances, so no overlap is introduced."""
    half = {k: sizes[k][axis] / 2 for k in pos}
    left = min(pos, key=lambda k: pos[k][axis] - half[k])
    right = max(pos, key=lambda k: pos[k][axis] + half[k])
    span = pos[right][axis] - pos[left][axis]
    if span <= 1e-9:
        return
    scale = max(1.0, (hi - lo - half[left] - half[right]) / span)
    base = pos[left][axis]
    for k in pos:
        pos[k][axis] = lo + half[left] + (pos[k][axis] - base) * scale
    shift = min(0.0, hi - max(pos[k][axis] + half[k] for k in pos))
    for k in pos:
        pos[k][axis] += shift


def _bezier(p0, c, p2, t):
    u = 1 - t
    return (u * u * p0[0] + 2 * u * t * c[0] + t * t * p2[0],
            u * u * p0[1] + 2 * u * t * c[1] + t * t * p2[1])


def _inside(q, box, pad=0.0):
    return box[0] - pad <= q[0] <= box[2] + pad and box[1] - pad <= q[1] <= box[3] + pad


def _overlap(b1, b2):
    return (max(0.0, min(b1[2], b2[2]) - max(b1[0], b2[0]))
            * max(0.0, min(b1[3], b2[3]) - max(b1[1], b2[1])))


def _off_canvas(q):
    return not (0.05 <= q[0] <= W - 0.05 and 0.05 <= q[1] <= H - 0.05)


def place_edges(boxes, edges, label_sizes, reserved=(), passes=2):
    """Curvature and label centre for each edge, in spec order.

    boxes: {name: (x0, y0, x1, y1)}; label_sizes: [(w, h)] per edge;
    reserved: boxes (the legend) that arrows and labels keep out of.
    Strongest edges are placed first and get the cleanest routes; then each
    edge is re-placed ``passes`` times against all the others, so an early
    edge can make way for a later label.
    """
    order = sorted(range(len(edges)), key=lambda i: -edges[i]["affinity"])
    centre = {k: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for k, b in boxes.items()}
    placed = {}
    for i in order * (1 + passes):
        placed.pop(i, None)
        labels = [v["box"] for v in placed.values()]
        drawn = [q for v in placed.values() for q in v["points"]]
        placed[i] = _best_route(boxes, centre, edges[i], label_sizes[i], labels, drawn,
                                reserved)
    return [{k: placed[i][k] for k in ("rad", "label_at", "anchor", "box", "cost")}
            for i in range(len(edges))]


def _best_route(boxes, centre, edge, label_size, labels, drawn, reserved):
    """The cheapest curvature and label spot for one edge, given the labels
    and arrow points already placed."""
    tail, head, _ = arrow_ends(edge)
    p0, p2 = centre[tail], centre[head]
    dx, dy = p2[0] - p0[0], p2[1] - p0[1]
    lw, lh = label_size
    best = None
    for rad in RADS:
        c = (p0[0] + dx / 2 + rad * dy, p0[1] + dy / 2 - rad * dx)
        vis = [q for q in (_bezier(p0, c, p2, s / 120) for s in range(121))
               if not _inside(q, boxes[tail]) and not _inside(q, boxes[head])]
        if len(vis) < 4:
            continue
        seg = [math.dist(vis[s], vis[s + 1]) for s in range(len(vis) - 1)]
        length, run, heads = sum(seg), 0.0, []
        for q, s in zip(vis, seg + [0.0]):
            if run < HEAD_ZONE or length - run < HEAD_ZONE:
                heads.append(q)
            run += s
        route = abs(rad) * 1.5
        route += sum(10 for q in vis[::3] for k, b in boxes.items()
                     if k not in (tail, head) and _inside(q, b, 0.12))
        route += sum(10 for q in vis[::3]
                     if _off_canvas(q) or any(_inside(q, b, 0.05) for b in reserved))
        route += sum(0.6 for q in vis[::3] for p in drawn if math.dist(q, p) < 0.12)
        route += sum(4 for q in vis[::3] for b in labels if _inside(q, b, 0.05))
        for frac in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8):
            k = int(frac * (len(vis) - 1))
            q = vis[k]
            a_, b_ = vis[max(k - 2, 0)], vis[min(k + 2, len(vis) - 1)]
            tn = math.dist(a_, b_) or 1.0
            nx, ny = -(b_[1] - a_[1]) / tn, (b_[0] - a_[0]) / tn
            for side, extra in ((0, 0.0), (1, 0.0), (-1, 0.0), (1, 0.3), (-1, 0.3),
                                (1, 0.6), (-1, 0.6)):
                # Beside the arrow: slide out along the local normal just
                # until the label clears its own arrow, so it hugs it
                # (or a little further, to dodge a neighbour).
                off = 0.0
                while side and off < 1.5:
                    off += 0.04
                    lx, ly = q[0] + side * nx * off, q[1] + side * ny * off
                    if not any(abs(v[0] - lx) <= lw / 2 + 0.04 and abs(v[1] - ly) <= lh / 2 + 0.04
                               for v in vis):
                        break
                off += extra
                lx, ly = q[0] + side * nx * off, q[1] + side * ny * off
                box = (lx - lw / 2, ly - lh / 2, lx + lw / 2, ly + lh / 2)
                cost = route + abs(frac - 0.5) * 2 + 2 * abs(side) + 3 * off + 3 * extra
                # Any touch costs a fixed amount, so near-misses are avoided
                # too; hiding a card's or another label's text costs most.
                for other in (*boxes.values(), *reserved):
                    area = _overlap(box, other)
                    if area:
                        cost += 60 + 100 * area
                for other in labels:
                    area = _overlap(box, other)
                    if area:
                        cost += 40 + 80 * area
                cost += 20 * sum(1 for h in heads if _inside(h, box))
                if length - sum(s for q2, s in zip(vis, seg) if _inside(q2, box)) < 0.9:
                    cost += 12
                # A label on another arrow reads as that arrow's label.
                cost += sum(3 for p in drawn if _inside(p, box, 0.12))
                if box[0] < 0.05 or box[2] > W - 0.05 or box[1] < 0.05 or box[3] > H - 0.05:
                    cost += 200  # a clipped label is unreadable
                if best is None or cost < best[0]:
                    best = (cost, rad, (lx, ly), box, vis, q)
    if best is None:  # cards touch: draw straight, label at the midpoint
        mid = ((p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2)
        best = (0.0, 0.0, mid, (mid[0] - lw / 2, mid[1] - lh / 2,
                                mid[0] + lw / 2, mid[1] + lh / 2), [], mid)
    cost, rad, at, box, vis, anchor = best
    return {"rad": rad, "label_at": at, "anchor": anchor, "box": box, "points": vis[::2],
            "cost": cost}


def leader(route, gap=0.15):
    """(arrow point, nearest label-box point) when a label sits more than
    ``gap`` from its arrow, so a thin line can tie it back; else None."""
    (ax_, ay), (x0, y0, x1, y1) = route["anchor"], route["box"]
    near = (min(max(ax_, x0), x1), min(max(ay, y0), y1))
    return (route["anchor"], near) if math.dist(route["anchor"], near) > gap else None


def arrange(sizes, seeds, edges, label_sizes, reserved=()):
    """Card boxes and edge routes: of the layouts for each pull in ANCHORS,
    the one whose arrows and labels cost least (first wins ties)."""
    links = [(e["a"], e["b"]) for e in edges]
    best = None
    for anchor in ANCHORS:
        pos = layout_nodes(sizes, seeds, links, anchor=anchor)
        boxes = {k: (x - sizes[k][0] / 2, y - sizes[k][1] / 2,
                     x + sizes[k][0] / 2, y + sizes[k][1] / 2) for k, (x, y) in pos.items()}
        routes = place_edges(boxes, edges, label_sizes, reserved)
        cost = sum(r["cost"] for r in routes)
        if best is None or cost < best[0]:
            best = (cost, pos, boxes, routes)
    return best[1:]


def _hex(rgb, factor=1.0):
    return "#" + "".join(f"{int(v * factor):02x}" for v in rgb)


def _tint(rgb, t):
    return "#" + "".join(f"{int(v + (255 - v) * t):02x}" for v in rgb)


def render(spec, out_path):
    """Draw the spec to ``out_path`` (PNG, 1920x1080). Returns the drawn arrows
    as [(tail, head, arrowstyle)] in spec order."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    available = {f.name for f in font_manager.fontManager.ttflist}
    family = next(n for n in ("Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans")
                  if n in available)
    korean = next((n for n in ("Apple SD Gothic Neo", "Noto Sans CJK KR", "Noto Sans KR",
                               "Malgun Gothic", "NanumGothic", "Nanum Gothic") if n in available), None)
    cats, edges = spec["categories"], spec["edges"]
    total = sum(c["papers"] for c in cats)
    color = {name: PALETTE[i % len(PALETTE)]
             for i, name in enumerate(sorted(c["name"] for c in cats))}

    families = [family, "DejaVu Sans"] + ([korean] if korean else [])
    with plt.rc_context({"font.family": families}):
        fig = plt.figure(figsize=(W, H), dpi=DPI)
        try:
            ax = fig.add_axes((0, 0, 1, 1))
            ax.set_xlim(0, W)
            ax.set_ylim(0, H)
            ax.axis("off")
            renderer = fig.canvas.get_renderer()
            to_data = ax.transData.inverted()

            def measure(text, **kw):
                t = ax.text(0, 0, text, **kw)
                bb = t.get_window_extent(renderer=renderer)
                t.remove()
                (x0, y0), (x1, y1) = to_data.transform([(bb.x0, bb.y0), (bb.x1, bb.y1)])
                return x1 - x0, y1 - y0

            cards, sizes = {}, {}
            for c in cats:
                cls = size_class(c["papers"], total)
                name = "\n".join(textwrap.wrap(c["name"], 20 if cls == "LARGE" else 18))
                tag = "\n".join(textwrap.wrap(c.get("tagline", ""), 26))
                nw, nh = measure(name, fontsize=NAME_PT[cls], weight="bold", linespacing=1.1)
                tag_pt = max(10, NAME_PT[cls] - 4)
                tw, th = measure(tag, fontsize=tag_pt, linespacing=1.15) if tag else (0, 0)
                cards[c["name"]] = (name, tag, cls, nh, tag_pt)
                sizes[c["name"]] = (max(nw, tw) + 0.44, nh + th + 0.12 + 0.36)
            legend = _legend(spec.get("unit"), korean)
            gw, gh = measure(legend, fontsize=LEGEND_PT)
            legend_box = (W - MARGIN - gw - 0.1, LEGEND_Y - 0.08, W - MARGIN + 0.05,
                          LEGEND_Y + gh + 0.08)
            texts = ["\n".join(textwrap.wrap(e["label"], 22)) + f"  · {e['links']:,}" for e in edges]
            label_sizes = [(w + 0.2, h + 0.14) for w, h in
                           (measure(t, fontsize=LABEL_PT, linespacing=1.1) for t in texts)]
            pos, boxes, routes = arrange(sizes, _seeds(cats), edges, label_sizes, (legend_box,))

            patches = {}
            for k, (name, tag, cls, nh, tag_pt) in cards.items():
                rgb = color[k]
                x0, y0, x1, y1 = boxes[k]
                patches[k] = FancyBboxPatch((x0, y0), x1 - x0, y1 - y0,
                                            boxstyle="round,pad=0,rounding_size=0.16",
                                            facecolor=_tint(rgb, 0.86), edgecolor=_hex(rgb),
                                            linewidth=2.2, zorder=3)
                ax.add_patch(patches[k])
                top = y1 - 0.18
                ax.text((x0 + x1) / 2, top, name, fontsize=NAME_PT[cls], weight="bold",
                        ha="center", va="top", color=_hex(rgb, 0.55), linespacing=1.1, zorder=4)
                if tag:
                    ax.text((x0 + x1) / 2, top - nh - 0.12, tag, fontsize=tag_pt,
                            ha="center", va="top", color="#4b5563", linespacing=1.15, zorder=4)

            widths = strength_widths(edges)
            drawn = []
            for i, (e, route) in enumerate(zip(edges, routes)):
                tail, head, style = arrow_ends(e)
                lw = widths[i]
                ax.add_patch(FancyArrowPatch(
                    pos[tail], pos[head], connectionstyle=f"arc3,rad={route['rad']}",
                    arrowstyle=(style if style == "-" else
                                f"{style},head_length={0.55 + 0.06 * lw},head_width={0.32 + 0.04 * lw}"),
                    mutation_scale=14, linewidth=lw, color=ARROW_COLOR, alpha=0.9, zorder=2,
                    patchA=patches[tail], patchB=patches[head], shrinkA=4, shrinkB=4))
                tie = leader(route)
                if tie:  # a label pushed away from its arrow keeps a thin tie to it
                    ax.plot(*zip(*tie), color=ARROW_COLOR, linewidth=1.1, linestyle=(0, (2, 2)),
                            zorder=4)
                ax.text(*route["label_at"], texts[i], fontsize=LABEL_PT, ha="center", va="center",
                        color="#1f2937", linespacing=1.1, zorder=5,
                        bbox=dict(boxstyle="round,pad=0.25,rounding_size=0.2", facecolor="white",
                                  edgecolor="#e5e7eb", linewidth=0.8, alpha=0.95))
                drawn.append((tail, head, style))
            ax.text(W - MARGIN, LEGEND_Y, legend,
                    fontsize=LEGEND_PT, color=ARROW_COLOR, ha="right", va="bottom")
            fig.savefig(out_path, dpi=DPI, facecolor="white", metadata={"Software": None})
        finally:
            plt.close(fig)
    return drawn
