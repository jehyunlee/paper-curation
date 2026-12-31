"""Identify split, double-fill PDF text frames without joining adjacent figures."""
from itertools import pairwise

import fitz


def _frames(drawings, bounds):
    # A filled frame has an outer colour then a lighter inset. Matching
    # vertical coordinates indicate an open edge at a page break.
    for outer, inner in pairwise(drawings):
        if (outer["type"] != "f" or inner["type"] != "f"
                or outer.get("level") != inner.get("level")
                or min(outer.get("fill_opacity", 1), inner.get("fill_opacity", 1)) < .95):
            continue
        a, b = fitz.Rect(outer["rect"]), fitz.Rect(inner["rect"])
        if a.width < .55 * bounds.width or b.height < 20 or not bounds.contains(a):
            continue
        side = b.x0 - a.x0
        if not .2 <= side <= 3 or abs(a.x1 - b.x1 - side) > .08:
            continue
        top, bottom = b.y0 - a.y0, a.y1 - b.y1
        if min(top, bottom) < -.05 or max(top, bottom) > 48:
            continue
        dark, light = outer.get("fill"), inner.get("fill")
        if not dark or not light or sum(light) / len(light) < sum(dark) / len(dark) + .08:
            continue
        style = tuple(round(v, 3) for v in (*dark, *light, side))
        yield a, style, abs(top) < .05, abs(bottom) < .05


def continued_frame(page, drawings) -> tuple[fitz.Rect, tuple[tuple[int, fitz.Rect], ...]] | None:
    """Return (current frame, ordered earlier page/rect pairs) only for a complete chain."""
    if not page.number or page.rotation:
        return None
    bounds = page.rect
    starts = [(box, style) for box, style, top, _ in _frames(drawings, bounds)
              if top and box.y0 <= .16 * bounds.height]
    if len(starts) != 1:
        return None
    current, style = starts[0]
    earlier = []
    # Limit work and reject incomplete chains rather than returning a suffix.
    for index in range(page.number - 1, max(-1, page.number - 6), -1):
        prior = page.parent[index]
        if prior.rotation or prior.rect != bounds:
            return None
        try:
            paths = prior.get_cdrawings(extended=True)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return None
        matches = [(box, top) for box, key, top, bottom in _frames(paths, bounds)
                   if bottom and box.y1 >= .84 * bounds.height and key == style
                   and abs(box.x0 - current.x0) < 1 and abs(box.x1 - current.x1) < 1]
        if len(matches) != 1:
            return None
        box, top = matches[0]
        earlier.append((index, box))
        if not top:
            return current, tuple(reversed(earlier))
        if abs(box.y0 - current.y0) > 2:
            return None
    return None
