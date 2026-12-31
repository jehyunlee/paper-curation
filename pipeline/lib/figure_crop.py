"""Caption-guided figure crops in unrotated PDF points. No model or network."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import math
import re

import fitz
from PIL import Image, ImageChops, ImageOps
from .figure_continuation import continued_frame


_LABEL = re.compile(r"^(Figure|Fig\.?|그림|Table|표)\s*(\d{1,3})(?!\w)", re.I)
_FIGURE_WORD = re.compile(r"(?:Figure|Fig\.?|그림)", re.I)
_PANEL = re.compile(r"^Panel\s+(?:\([a-z0-9]{1,2}\)|[a-z0-9]{1,2})\s*[:.—–]", re.I)
_SUBPANEL = re.compile(r"^\([a-z]\)(?:\s|$)", re.I)
_SECTION = re.compile(r"^(?:[A-Z](?:\.\d+)*|\d+(?:\.\d+)*)\.?$")
_AUTHOR = re.compile(r"\b[A-Z][\w'’-]+(?:\s+[A-Z]\.)?\s+[A-Z][\w'’-]*[0-9¹²³⁴⁵⁶*†‡∗]")
_EMAIL = re.compile(r"\S+@[\w.-]+\.[a-z]{2,}", re.I)
_BOX = re.compile(r"^Box\s+(?:[A-Z]?\d+|[IVX]+)[.:]\s+\S", re.I)
_REFERENCE = re.compile(
    r"^(?:shows?|depicts?|illustrates?|reports?|compares?|presents?|summari[sz]es?|"
    r"displays?|provides?|describes?|demonstrates?|and|in|is|was|has|gives?|plots?)\b", re.I)
_MAX_PIXELS = 16_000_000


@dataclass
class _Line:
    box: fitz.Rect
    text: str
    vertical: bool
    prose: bool
    panel: bool = False
    bold: bool = False


@dataclass
class _Caption:
    number: int
    title: str
    box: fitz.Rect
    strong: bool
    line_height: float


@dataclass
class Crop:
    number: int
    page: int
    caption: str
    box: fitz.Rect
    rank: tuple
    fallback: bool
    prior: tuple[tuple[int, fitz.Rect], ...] = ()


def _x_overlap(a, b):
    return min(a.x1, b.x1) - max(a.x0, b.x0)


def _split_captions(lines):
    """Recover labels split even before their number, sometimes one block per word."""
    for label in lines:
        if label.vertical or not _FIGURE_WORD.fullmatch(label.text):
            continue
        left = label.box
        height = left.height
        # Use the printed row, not PDF object order. A word immediately to
        # the left usually means an inline reference such as "see Figure 2".
        row = sorted((part for part in lines if not part.vertical
                      and abs(part.box.y1 - left.y1) <= .22 * height
                      and part.box.x1 >= left.x0 - height), key=lambda part: part.box.x0)
        if not row or row[0] is not label or len(row) < 2:
            continue
        box = fitz.Rect(left)
        words = [label.text]
        for part in row[1:]:
            if (not -1 <= part.box.x0 - box.x1 <= height
                    or _FIGURE_WORD.fullmatch(part.text) or _LABEL.match(part.text)):
                break
            box |= part.box
            words.append(part.text)
        title = " ".join(words)
        match = _LABEL.match(title)
        if not match or not int(match[2]):
            continue
        rest = title[match.end():].strip()
        # Require a clear separator or a bold label AND number. Bare
        # cross-references are frequent on pages drawn word by word.
        if not rest or not (rest[0] in ".:|—–：-"
                            or (label.bold and row[1].bold and rest[0].isalpha() and not rest[0].islower())):
            continue
        detail = rest.lstrip(".:|—–：- ")
        # A PDF may split 1.2 into "1", ".", "2", or 1A into "1", "A".
        # Check the verb after a detached panel letter without discarding
        # captions that start with an article ("A comparison") or "3D".
        reference = re.sub(r"^[A-Za-z]\s+", "", detail)
        if (not any(c.isalpha() for c in detail) or _REFERENCE.match(reference)
                or re.match(r"\.(?:\d|\s+\d+\b)", rest)):
            continue
        # In narrow columns the last word may be hyphenated. Complete it
        # only from the same left margin on the immediately following row.
        if re.search(r"[a-z]-$", title):
            for part in lines:
                if (not part.vertical and abs(part.box.x0 - left.x0) <= 1
                        and .8 * height <= part.box.y1 - left.y1 <= 1.5 * height
                        and abs(part.box.height - height) < .15 * height
                        and part.text[0].islower()):
                    title = title[:-1] + part.text.split()[0]
                    break
        yield _Caption(int(match[2]), title[:120], box, True, height)


def _lines(page):
    # Do not decode the PDF's embedded images to obtain text positions.
    blocks = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]
    lines, captions = [], []
    bylines = []
    for block in blocks:
        rows = []
        for line in block.get("lines", ()):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if not text:
                continue
            box = fitz.Rect(line["bbox"])
            vertical = abs(line["dir"][1]) > .25
            prose = not vertical and (len(text) >= 46 or len(text.split()) >= 8) and not _PANEL.match(text)
            rows.append(_Line(box, text, vertical, prose, bold=bool(line["spans"][0]["flags"] & 16)))
        if not rows:
            continue
        # Separate panel descriptions can span several lines before the
        # main caption. Treat the entire block as one label.
        if (_SUBPANEL.match(rows[0].text)
                or (rows[0].bold and re.match(r"^[A-H]\.(?:\s|$)", rows[0].text)
                    and rows[0].box.height < 11 and len(rows) >= 3)):
            for row in rows:
                if _LABEL.match(row.text):
                    break
                row.panel, row.prose = True, False
        # A section number and the heading are often separate PDF runs.
        # A lone panel letter inside a chart is not a section.
        if (len(rows) >= 2 and rows[0].bold and rows[1].bold and _SECTION.fullmatch(rows[0].text)
                and abs(rows[0].box.y0 - rows[1].box.y0) < 2 and len(rows[1].text) >= 4
                and rows[0].box.x0 < .26 * page.rect.width):
            rows[0].prose = rows[1].prose = True
        # The last short line in a paragraph is not a standalone chart label.
        for prev, row in zip(rows, rows[1:]):
            if (prev.prose and not row.vertical and not row.panel and _x_overlap(prev.box, row.box) > 0
                    and 0 < row.box.y0 - prev.box.y0 < 1.5 * prev.box.height):
                row.prose = True
        # In first-page floats short author, institution and address lines
        # often sit closer to the figure than its own legend.
        if (page.number == 0 and (any(_EMAIL.search(row.text) for row in rows)
                or rows[0].box.y0 < .48 * page.rect.height and any(_AUTHOR.search(row.text) for row in rows))):
            bylines.append(fitz.Rect(block["bbox"]))
            for row in rows:
                row.prose = True
        lines.extend(rows)
        # Side-by-side captions can be two lines of ONE PyMuPDF block.
        for i, row in enumerate(rows):
            m = _LABEL.match(row.text)
            if not m or row.vertical:
                continue
            rest = row.text[m.end():].lstrip()
            strong = not rest or rest[0] in ".:|)]—–-："
            if not strong and _REFERENCE.match(rest):
                continue
            number = 0 if m[1].lower() in {"table", "표"} else int(m[2])
            box = fitz.Rect(row.box)
            for next_line in rows[i+1:]:
                r = next_line.box
                if (_LABEL.match(next_line.text) or next_line.vertical or _x_overlap(box, r) < 0
                        or r.y0 < box.y1 - .55 * row.box.height or r.y0 > box.y1 + .8 * row.box.height):
                    break
                box |= r
            captions.append(_Caption(number, row.text[:120], box, strong, row.box.height))
    if bylines:
        for line in lines:
            if (re.match(r"^(?:[0-9¹²³⁴⁵⁶†‡∗]\s*){1,3}[A-Z]", line.text)
                    and any(-2 <= line.box.y0 - b.y1 <= 26 for b in bylines)):
                line.prose = True
    # Bold figure labels can form their own block, with the actual caption
    # starting just to the right. Use the full width to find a centred plot.
    for cap in captions:
        if not re.fullmatch(r"(?:Figure|Fig\.?|그림)\s*\d+\s*[.:|：]?", cap.title, re.I):
            continue
        for row in lines:
            if (not row.vertical and not _LABEL.match(row.text)
                    and abs(row.box.y0 - cap.box.y0) < .45 * cap.line_height
                    and -1 <= row.box.x0 - cap.box.x1 <= 2 * cap.line_height):
                cap.box |= row.box
    captions.extend(_split_captions(lines))
    return lines, captions


def _image_boxes(page):
    """Use the visible part of each placement, even inside a clipped Form."""
    try:
        flags = fitz.TEXTFLAGS_BLOCKS | fitz.TEXT_PRESERVE_IMAGES
        blocks = page.get_text("blocks", flags=flags)
        return [fitz.Rect(b[:4]) for b in blocks if b[6] == 1 and b[2] > b[0] and b[3] > b[1]]
    except (ValueError, RuntimeError, AttributeError, TypeError):
        # Older bindings may lack image blocks. Avoid decoding raw PDF images.
        return [fitz.Rect(im["bbox"]) for im in page.get_image_info()]


def _graphics(page, caps):
    """Collect real image placements, Form clipping frames and visible vector paths.

    A vector chart often has no large drawing at all, only narrow axes and bars.
    Its enclosing PDF clip includes the legend, ticks and labels. Conversely, a
    white backing path can be much larger than the clip that actually paints it.
    """
    bounds = page.rect
    objects, strokes = {}, {}
    scan = False

    def add(rect, *, image=False):
        nonlocal scan
        r = fitz.Rect(rect) & bounds
        if r.is_empty or not all(math.isfinite(v) for v in r):
            return
        if r.get_area() > bounds.get_area() * .90:
            scan |= image
            return
        if r.width < 20 or r.height < 14:
            if max(r.width, r.height) >= 12:
                strokes[tuple(round(v, 1) for v in r)] = r
            return
        if any(r.y0 < c.box.y0 + 1 and r.y1 > c.box.y0 + 3
               and _x_overlap(r, c.box) > .25 * min(c.box.width, r.width) for c in caps):
            return
        objects[tuple(round(v, 1) for v in r)] = r

    for box in _image_boxes(page):
        add(box, image=True)
    try:
        drawings = page.get_cdrawings(extended=True)
    except (AttributeError, TypeError):
        drawings = page.get_drawings()
    except (ValueError, RuntimeError):
        drawings = ()
    stack = []
    for path in drawings:
        depth = path.get("level", 0)
        while stack and depth <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1] if stack else bounds
        if path["type"] in {"clip", "group"}:
            box = fitz.Rect(path.get("scissor") or path["rect"]) & parent
            stack.append((depth, box))
            add(box)
        elif path.get("rect") and len(strokes) + len(objects) < 8000:
            # A horizontal rule has a zero-height PDF rectangle until stroked.
            box = fitz.Rect(path["rect"]) + (-.25, -.25, .25, .25)
            add(box & parent)
    return list(objects.values()), list(strokes.values()), scan, continued_frame(page, drawings)


def _direction(c, r):
    if r.y1 <= c.box.y0 + 3:
        return True, c.box.y0 - r.y1
    if r.y0 >= c.box.y1 - 3:
        return False, r.y0 - c.box.y1
    return None, math.inf


def _assign(caps, objects, bounds):
    owned = {id(c): {True: [], False: []} for c in caps}
    # In some journals captions consistently precede their plots. Detect
    # that convention at the top of a stack, before assigning its inner panels.
    first = min(caps, key=lambda c: c.box.y0)
    below = (first.strong and not any(_direction(first, r)[0] is True for r in objects)
             and any(_x_overlap(first.box, r) > 0 and _direction(first, r)[0] is False
                     and r.y0 - first.box.y1 < 65 for r in objects))
    for r in objects:
        best, distance = None, math.inf
        for c in caps:
            above, gap = _direction(c, r)
            if gap > bounds.height * (.78 if above or below else .14):
                continue
            dx = max(0, -_x_overlap(c.box, r))
            # A nearby caption in the same column takes precedence. If only a
            # single caption spans a set of panels it can own the far ones too.
            # In a two-column layout the caption beneath a short left-hand
            # figure can be closer to the right plot's top half than its own
            # caption. Prefer the same column across one extra row of panels.
            column_cost = max(100, bounds.height / 3) + dx if dx else 0
            cost = gap + (65 if above == below else 0) + (0 if c.strong else 25) + column_cost
            if cost < distance:
                best, distance = (c, above), cost
        if best:
            c, above = best
            owned[id(c)][above].append(r)
    return owned


def _union(rects):
    result = fitz.Rect(rects[0])
    for r in rects[1:]:
        result |= r
    return result


def _is_body(line, frame, cap):
    """A centred x-axis title can be longer than a normal body line."""
    if not line.prose:
        return False
    r = line.box
    return not (
        frame.y1 - 1 <= r.y0 <= frame.y1 + 4 * cap.line_height
        and r.y1 < cap.box.y0 and r.width < .90 * frame.width
        and abs(r.x0 + r.x1 - frame.x0 - frame.x1) < .32 * frame.width
        and not re.search(r"[.!?。]$|^(?:Notes?|Source)\s*:", line.text, re.I)
        and not _LABEL.match(line.text))


def _adjoin_panels(near, others, lines, caps):
    """Join consecutive rows/columns of one figure, never across a caption."""
    if not near or not others:
        return near
    seed = _union(near)
    # Grow in bounded rounds for grids. Only consider aligned, neighbouring
    # graphics, not an arbitrary object on the far side of a short caption.
    for _ in range(6):
        remaining = []
        for r in others:
            dx, dy = -_x_overlap(r, seed), max(r.y0 - seed.y1, seed.y0 - r.y1)
            # A second row can be separated by several lines of labels or
            # a legend. Bridge this only for substantial aligned panels.
            aligned = (r.height >= 45 and r.width >= .22 * seed.width
                       and -dx >= .75 * min(seed.width, r.width)
                       and dy <= min(115, r.height, seed.height))
            if not (aligned or (dx <= 48 and -dy >= .4 * min(seed.height, r.height))
                    or (dy <= 48 and -dx >= .4 * min(seed.width, r.width))):
                remaining.append(r)
                continue
            enlarged = seed | r
            if any(enlarged.intersects(c.box) and not seed.intersects(c.box) for c in caps):
                continue
            if any(l.prose and enlarged.intersects(l.box) and not seed.intersects(l.box)
                   and not r.intersects(l.box)
                   and not (aligned and l.box.height < 7 and l.box.width <= .8 * enlarged.width)
                   for l in lines):
                continue
            seed = enlarged
            near.append(r)
        if len(remaining) == len(others):
            break
        others = remaining
    return near


def _bounds(page, cap, above, lines, caps, seed, strokes, neighbours):
    """The caption, preceding prose and neighbouring columns bound label growth."""
    area = fitz.Rect(page.rect)
    if above:
        area.y1 = cap.box.y0 - .5
    else:
        area.y0 = cap.box.y1 + .5
    # Side-by-side figures need not be the same height. Keep labels from
    # crossing the next plot's frame even if its caption is much farther down.
    for r in neighbours:
        if min(seed.y1, r.y1) <= max(seed.y0, r.y0):
            continue
        if r.x0 > seed.x1:
            area.x1 = min(area.x1, r.x0 - .5)
        if r.x1 < seed.x0:
            area.x0 = max(area.x0, r.x1 + .5)
    # Page headers and the last row of a table can look exactly like a legend.
    # A separating rule spanning the plot is a stronger boundary than proximity.
    for r in strokes:
        if r.height > 3.5 or _x_overlap(seed, r) < .22 * seed.width:
            continue
        # Narrow neighbouring tables each have their own bottom border.
        table_border = any(not other.number and other.box.y1 < r.y0 < seed.y0
                           and _x_overlap(other.box, r) >= .65 * other.box.width
                           for other in caps)
        if _x_overlap(seed, r) < .72 * seed.width and not table_border:
            continue
        if above and r.y1 + 2 < seed.y0:
            area.y0 = max(area.y0, r.y1 + .75)
        elif not above and r.y0 - 2 > seed.y1:
            area.y1 = min(area.y1, r.y0 - .75)
    for other in caps:
        if other is cap:
            continue
        r = other.box
        if _x_overlap(seed, r) > 0:
            if above and r.y1 <= seed.y0 + 3:
                area.y0 = max(area.y0, min(seed.y0, r.y1 + .5))
            elif not above and r.y0 >= seed.y1 - 3:
                area.y1 = min(area.y1, max(seed.y1, r.y0 - .5))
        if abs(r.y0 - cap.box.y0) < 32:
            if r.x0 >= seed.x1:
                area.x1 = min(area.x1, (seed.x1 + r.x0) / 2)
            if r.x1 <= seed.x0:
                area.x0 = max(area.x0, (seed.x0 + r.x1) / 2)
    for line in lines:
        r = line.box
        if line.vertical:
            continue
        if r.y1 > seed.y0 and r.y0 < seed.y1 and (line.prose or len(line.text) > 24):
            # Images embedded in a clipped Form can extend under the adjacent
            # column in get_image_info(), even when that part is not painted.
            if r.x1 <= seed.x0 + .08 * seed.width and r.x0 < seed.x0:
                area.x0 = max(area.x0, r.x1 + .5)
            elif r.x0 >= seed.x1 - .08 * seed.width and r.x1 > seed.x1:
                area.x1 = min(area.x1, r.x0 - .5)
        if _x_overlap(seed, r) < .15 * min(seed.width, r.width):
            continue
        if _is_body(line, seed, cap) or _LABEL.match(line.text):
            if r.y1 <= seed.y0 + 1:
                area.y0 = max(area.y0, r.y1 + .5)
            elif r.y0 >= seed.y1 - 1:
                area.y1 = min(area.y1, r.y0 - .5)
    return area


def _expanded(seed, area, cap, lines, strokes, above):
    """Include text objects outside the chart frame, in particular rotated labels."""
    out = fitz.Rect(seed)
    size = min(16, max(7, cap.line_height))
    # Font bounding boxes include leading and descenders beyond the painted
    # ticks. Permit a small overlap in the test, never in the actual crop.
    text_area = area + (-1, -2, 1, 2)
    for line in lines:
        r = line.box
        if _is_body(line, seed, cap) or _LABEL.match(line.text):
            continue
        if not area.contains(r) and not (
                len(line.text) < 18 and r.height <= size * 1.1 and text_area.contains(r)):
            continue
        dx = max(0, -_x_overlap(seed, r))
        dy = max(0, seed.y0 - r.y1, r.y0 - seed.y1)
        if line.vertical:
            near = dx <= 6 * size and dy <= size
        else:
            # Tick labels and legends commonly extend beyond one side of a plot.
            between = r.y0 >= seed.y1 if above else r.y1 <= seed.y0
            inline = seed.x0 - size <= (r.x0 + r.x1)/2 <= seed.x1 + size
            near = ((not dy and dx <= size and (r.width <= seed.width * .33
                     or _x_overlap(seed, r) >= .70 * r.width))
                    or (inline and (between or dy <= 4 * size)))
            if dy and not between and (r.height > size*1.3 or re.match(
                    r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z]|[A-Z]\.(?:\d+\.?)*\s+[A-Z]|https?://|Preprint\b)", line.text)):
                near = False
        if near or (line.panel and _x_overlap(seed, r) > 0 and dy < 10 * size):
            out |= r
    # Compact forest plots and ablations may have multiple text-only
    # columns between a row name and its bar. Follow aligned small labels
    # outwards while respecting the boundary with the article's other column.
    if seed.width < .85 * cap.box.width:
        for _ in range(3):
            initial = out.width
            for line in lines:
                r = line.box
                if (line.prose or line.vertical or r.height >= size or not area.contains(r)
                        or r.y1 < seed.y0 - 1 or r.y0 > seed.y1 + 1
                        or r.x1 < cap.box.x0 - size or r.x0 > cap.box.x1 + size
                        or -_x_overlap(out, r) > 1.6 * size or _LABEL.match(line.text)):
                    continue
                out |= r
            if initial == out.width:
                break
    fringe = out + (-3, -3, 3, 3)
    for r in strokes:
        if area.contains(r) and fringe.intersects(r) and r.width <= seed.width + 5:
            out |= r
    return (out + (-1.5, -1.5, 1.5, 1.5)) & area


def _ruled_text(cap, strokes, lines):
    """Text-only examples can be typeset between two matching rules."""
    rules = sorted((r for r in strokes if r.height <= 3.5 and r.y1 < cap.box.y0
                    and _x_overlap(r, cap.box) >= .8 * cap.box.width), key=lambda r: -r.y1)
    if len(rules) < 2 or cap.box.y0 - rules[0].y1 > 2 * cap.line_height:
        return None
    bottom, top = rules[:2]
    if (bottom.y0 - top.y1 < 24 or abs(bottom.x0 - top.x0) > 2 or abs(bottom.x1 - top.x1) > 2):
        return None
    frame = bottom | top
    contents = [line for line in lines if frame.contains(line.box)]
    if len(contents) >= 2 and not any(_LABEL.match(line.text) for line in contents):
        return frame
    return None


def _same_numbered_margin(number, band, other, offset, strip, match):
    """Only the glyphs of a correctly advancing folio may differ."""
    numbers = [l for l in _lines(other)[0] if l.box.intersects(band) and l.text.isdecimal()]
    if (len(numbers) != 1 or numbers[0].vertical or numbers[0].panel
            or numbers[0].text != str(int(number.text) + offset)):
        return False
    a, b = number.box, numbers[0].box
    # Allow a right- or centre-aligned number to gain a digit, but never
    # allow the text to move to a different row or switch sides.
    if (not band.contains(b) or abs(a.y0 - b.y0) > .5 or abs(a.y1 - b.y1) > .5
            or min(abs(a.x0 - b.x0), abs(a.x1 - b.x1),
                   abs(a.x0 + a.x1 - b.x0 - b.x1) / 2) > .5):
        return False
    other_strip = Image.frombytes("RGB", (match.width, match.height), match.samples)
    change = ImageChops.difference(strip, other_strip).getbbox()
    if not change:
        return False
    changed = fitz.Rect(change) + (match.x, match.y, match.x, match.y)
    return ((a | b) + (-1, -1, 1, 1)).contains(changed)


def _without_running_margin(page, box, lines, top):
    """Only trim an isolated marginal strip repeated above/below ordinary prose."""
    bounds = page.rect
    distance = box.y0 if top else bounds.height - box.y1
    if (not page.number or page.rotation or bounds.width > 1500
            or distance >= min(50, .06 * bounds.height)):
        return box
    # Use the full page width, so an axis or legend beside another panel
    # cannot be mistaken for whitespace. Match artwork as well as text.
    limit = min(74, .085 * bounds.height)
    band = fitz.Rect(bounds)
    if top:
        band.y1 = limit + 10
    else:
        band.y0 = bounds.height - limit - 10
    try:
        pix = page.get_pixmap(clip=band, colorspace=fitz.csRGB, annots=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        rows = bytes(image.convert("L").point([255] * 249 + [0] * 7).getprojection()[1])
        if not top:
            rows = rows[::-1]
        start = rows.find(b"\x01")
        gap = rows.find(b"\x00" * 10, start)
        if start < 0 or gap - start < 5 or gap > limit:
            return box
        cut = pix.y + gap + 5 if top else pix.y + pix.height - gap - 5
        trimmed = fitz.Rect(box)
        if top:
            band.y1 = trimmed.y0 = cut
        else:
            band.y0 = trimmed.y1 = cut
        margin = [l for l in lines if l.box.intersects(band)]
        if (trimmed.height < 55 or trimmed.height >= box.height
                or any(l.vertical or l.panel or _LABEL.match(l.text) for l in margin)):
            return box
        numbers = [l for l in margin if l.text.isdecimal()]
        if numbers:
            number = numbers[0]
            r = number.box
            x = (r.x0 + r.x1) / (2 * bounds.width)
            # A bare integer must also agree with the physical PDF page.
            # Printed numbering may differ beside a repeated journal title.
            if (len(numbers) != 1 or not re.fullmatch(r"[1-9][0-9]{0,3}", number.text)
                    or not band.contains(r) or r.height > 18 or r.width > 38
                    or (.16 < x < .84 and abs(x - .5) > .02)
                    or (int(number.text) != page.number + 1
                        and not any(sum(c.isalpha() for c in l.text) >= 6 for l in margin))):
                return box
        # A repeated chart layout can also have the same detached legend.
        # Require a paragraph where this page has the plot on at least one
        # neighbour. Check the same side of a facing-page spread as well.
        inner = fitz.Rect(box.x0, cut if top else cut - 85, box.x1, cut + 85 if top else cut)
        strip = image.crop((0, int(band.y0 - pix.y), pix.width, math.ceil(band.y1 - pix.y)))
        for offset in (-1, 1, -2, 2):
            index = page.number + offset
            if not 0 <= index < len(page.parent):
                continue
            other = page.parent[index]
            if other.rotation or other.rect != bounds:
                continue
            match = other.get_pixmap(clip=band, colorspace=fitz.csRGB, annots=False)
            if numbers:
                if not _same_numbered_margin(number, band, other, offset, strip, match):
                    continue
            elif match.samples != strip.tobytes():
                continue
            if any(len(b[4].strip()) >= 90 and "\n" in b[4].strip() and not _LABEL.match(b[4].strip())
                   for b in other.get_text("blocks", clip=inner)):
                return trimmed
    except (AttributeError, RuntimeError, ValueError):
        pass
    return box


def _candidate(page, cap, above, rects, strokes, lines, caps, scan, neighbours):
    # Stop at the first intervening paragraph instead of spanning an unrelated
    # figure or a whole column when the only evidence is a caption.
    def adjacent(r):
        top, bottom = (r.y1, cap.box.y0) if above else (cap.box.y1, r.y0)
        if (bottom - top > max(80, page.rect.height * .28)
                or -_x_overlap(r, cap.box) > max(48, page.rect.width * .22)):
            return False
        return not any(l.prose and top <= l.box.y0 and l.box.y1 <= bottom
                       and _x_overlap(l.box, r) > .4 * min(l.box.width, r.width)
                       and _is_body(l, r, cap) for l in lines)

    near, far = [], []
    for r in rects:
        (near if adjacent(r) else far).append(r)
    _adjoin_panels(near, far, lines, caps)
    fallback = not near
    ruled = None
    if not near and cap.strong:
        # Pure line plots / scanned pages with a text layer may have no large
        # rectangles. Bound the fallback by nearby captions and body paragraphs.
        near = [r for r in strokes if _direction(cap, r)[0] is above
                and _x_overlap(r, cap.box) > 0 and adjacent(r)]
        if above and (not near or _union(near).height < 14):
            ruled = _ruled_text(cap, strokes, lines)
            if ruled is not None:
                near = [ruled]
        if not near and scan:
            box = fitz.Rect(page.rect)
            if above:
                box.y0, box.y1 = max(0, cap.box.y0 - page.rect.height * .55), cap.box.y0
            else:
                box.y0, box.y1 = cap.box.y1, min(page.rect.height, cap.box.y1 + page.rect.height * .40)
            if box.height >= 60:
                near = [box]
    if not near:
        return None
    seed = _union(near)
    if seed.width < 28 or seed.height < 18 or _x_overlap(seed, cap.box) <= 0:
        return None
    gap = _direction(cap, seed)[1]
    if gap > 100 and not (gap <= 160 and above and any(
            line.panel and seed.y1 - 3 <= line.box.y0 <= cap.box.y0
            and _x_overlap(line.box, seed) > 0 for line in lines)):
        return None
    area = _bounds(page, cap, above, lines, caps, seed, strokes, neighbours)
    if ruled is not None:
        # The upper rule bounds a typeset example. A preceding short
        # heading is not a legend even if it fits within the usual margin.
        area.y0 = max(area.y0, ruled.y0 - 1.5)
    box = _expanded(seed, area, cap, lines, strokes, above)
    if box.width < 24 or box.height < 15:
        return None
    if not scan and not fallback:
        box = _without_running_margin(page, box, lines, above)
    rank = (not fallback, cap.strong, above, gap < 50, seed.get_area())
    return Crop(cap.number, page.number, cap.title, box, rank, fallback)


def _numbered_boxes(lines, objects):
    """Numbered sidebars are independent of figures underneath them."""
    for line in lines:
        if not _BOX.match(line.text):
            continue
        frames = [r for r in objects if r.contains(line.box) and line.box.y0 - r.y0 < line.box.height
                  and r.height > 3 * line.box.height]
        if frames:
            yield min(frames, key=lambda r: r.get_area())


def _table_rows(caps, objects, strokes):
    """Exclude shaded table rows before assigning chart panels to captions."""
    for cap in caps:
        if cap.number or not cap.strong:
            continue
        # A table title, a group of close horizontal rules, then a separate
        # plot. Never split the interior of the plot at a grid line.
        plots = [r for r in objects if r.y0 > cap.box.y1 + 20 and r.height >= 48
                 and _x_overlap(r, cap.box) >= .45 * min(r.width, cap.box.width)]
        if not plots:
            continue
        start = min(r.y0 for r in plots)
        rules = [r for r in strokes if r.height <= 3.5 and r.width >= 35
                 and cap.box.y1 - 1 <= r.y0 and r.y1 <= start - 2
                 and _x_overlap(r, cap.box) > 0]
        levels = sorted({round(r.y1) for r in rules})
        if len(levels) < 3 or levels[0] - cap.box.y1 > 42:
            continue
        bottom = levels[0]
        for level in levels[1:]:
            if level - bottom > 42:
                break
            bottom = level
        if bottom - levels[0] >= 16:
            box = _union([r for r in rules if r.y1 < bottom + 1]) | cap.box
            box.y1 = min(start - 1, bottom + 1)
            yield box


def _beside(page, cap, objects, caps):
    """A tall caption may occupy a narrow column next to a large image."""
    if not cap.strong or cap.box.height < 2.5 * cap.line_height:
        return None
    possible = []
    for r in objects:
        gap = -_x_overlap(r, cap.box)
        if (not 0 <= gap <= 24 or r.width < .22 * page.rect.width
                or r.height < 45 or min(r.y1, cap.box.y1) - max(r.y0, cap.box.y0)
                < .75 * min(r.height, cap.box.height)):
            continue
        if any(c is not cap and (_x_overlap(c.box, r) > .5 * min(c.box.width, r.width)
               and -2 <= c.box.y0 - r.y1 <= 25) for c in caps):
            continue
        possible.append(r)
    if possible:
        box = max(possible, key=lambda r: r.get_area())
        return Crop(cap.number, page.number, cap.title, box,
                    (False, True, True, True, box.get_area()), True)
    return None


def candidates(page):
    lines, caps = _lines(page)
    figures = [c for c in caps if c.number]
    if not figures:
        return
    objects, strokes, scan, continued = _graphics(page, caps)
    separate = list(_numbered_boxes(lines, objects))
    separate.extend(_table_rows(caps, objects, strokes))
    # Some journals place a page number on a small filled rectangle.
    for line in lines:
        if line.box.y0 > .88 * page.rect.height and line.text == str(page.number + 1):
            separate.extend(r | line.box for r in objects if r.width < 48 and r.height < 32
                            and (r + (-5, -5, 5, 5)).contains(line.box))
    if continued:
        frame, prior = continued
        # A split box belongs only to a caption immediately following its
        # closing edge. Otherwise it is unrelated material above a new figure.
        separate.append(frame)
        owner = next((c for c in figures if c.strong and 0 <= c.box.y0 - frame.y1 <= 3 * c.line_height
                      and _x_overlap(c.box, frame) >= .5 * c.box.width
                      and not any(frame.y1 < l.box.y0 < c.box.y0 - 1 and l.prose
                                  and _x_overlap(l.box, frame) > 0 for l in lines)), None)
        if owner:
            rank = (True, True, True, True, frame.get_area())
            yield Crop(owner.number, page.number, owner.title, frame, rank, False, prior)
            figures.remove(owner)
        if not figures:
            return
    for frame in separate:
        region = frame + (-1, -1, 1, 1)
        objects = [r for r in objects if not region.contains(r)]
        strokes = [r for r in strokes if not region.contains(r)]
        lines = [l for l in lines if not region.contains(l.box)]
        caps.append(_Caption(0, "", frame, True, 0))
    assigned = _assign(figures, objects, page.rect)
    groups = [(owner, _union(rects)) for owner, sides in assigned.items()
              for rects in sides.values() if rects] if len(figures) > 1 else []
    for cap in figures:
        neighbours = [frame for owner, frame in groups if owner != id(cap)]
        found = False
        for above, owned in assigned[id(cap)].items():
            crop = _candidate(page, cap, above, owned, strokes, lines, caps, scan, neighbours)
            if crop:
                found = True
                yield crop
        if not found:
            side = _beside(page, cap, objects, caps)
            if side:
                yield side


def _visible_ink(mask, page, pix, scale):
    """Ignore only tiny text remnants cut off at the very top of a raster."""
    ink = mask.getbbox()
    if not ink or ink[1] > 3 * scale:
        return ink
    rows = mask.getprojection()[1]
    top = ink[1]
    gap = next((i for i in range(top, min(top + 2 * scale + 1, ink[3])) if not rows[i]), None)
    if gap is None:
        return ink
    start = next((i for i in range(gap, ink[3]) if rows[i]), ink[3])
    if start - gap < 14 * scale or ink[3] - start < 60 * scale:
        return ink
    strip = mask.crop((0, top, mask.width, gap))
    columns = strip.getprojection()[0]
    starts = [i for i, b in enumerate(columns) if b and (not i or not columns[i - 1])]
    if len(starts) < 16:
        return ink
    # Dashes on a raster axis can be as thin and detached as clipped text.
    # Allow for rounding when a regularly spaced pattern is resampled.
    steps = [b - a for a, b in zip(starts, starts[1:])]
    if max(steps) - min(steps) <= 2 or len(set(steps)) < 4:
        return ink
    # Vector axes, dashed rules and normal legends are never eligible. The
    # fragment must be cut by the source image itself, not by our crop box.
    left, _, right, _ = strip.getbbox()
    if any(abs(r.y0 * scale - pix.y - top) <= 1.5
           and r.x0 * scale <= pix.x + left + 1 and r.x1 * scale >= pix.x + right - 1
           for r in _image_boxes(page)):
        mask.paste(0, (0, 0, mask.width, gap))
        return mask.getbbox()
    return ink


def render(page, box, output: Path, *, zoom=3, prior=()):
    """Trim exterior white space only. Preserve isolated ticks and internal gaps."""
    parts = [(page.parent[i], r) for i, r in prior] + [(page, box)]
    width = max(r.width for _, r in parts)
    height = sum(r.height for _, r in parts)
    for scale in range(zoom, 0, -1):
        if width * height * scale * scale > _MAX_PIXELS:
            continue
        try:
            pieces = []
            for source, region in parts:
                pix = source.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=region,
                                        colorspace=fitz.csRGB, alpha=False, annots=False)
                pieces.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            image = pieces[0]
            if prior:
                image = Image.new("RGB", (max(p.width for p in pieces), sum(p.height for p in pieces)), "white")
                offset = 0
                for piece in pieces:
                    image.paste(piece, (0, offset))
                    offset += piece.height
            del pieces
            mask = image.convert("L").point([255] * 249 + [0] * 7)
            ink = mask.getbbox() if prior else _visible_ink(mask, page, pix, scale)
            if not ink:
                return False
            image = ImageOps.expand(image.crop(ink), border=3 * scale, fill="white")
            image.save(output, format="PNG", compress_level=4)
            return True
        except (ValueError, RuntimeError, MemoryError):
            continue
    return False
