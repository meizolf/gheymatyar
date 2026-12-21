"""Reading the Perfect Faucets price tables from the PDF's text and drawings.

The list is an Illustrator export. Its text layer is usable, with three quirks
handled here:

* Persian is stored as presentation forms in visual (left-to-right) order, so
  each line is cut into runs at wide gaps and put back into reading order.
* A few letters come out as Cyrillic glyphs (Ѱ for ی, ҥ for ت, …) and digits
  as Arabic-Indic; both are mapped back.
* The alef of a lam-alef is a zero-width glyph and must stay beside its lam.

Table structure comes from the drawn cells: a price belongs to the column
headings stacked above it (a finish, a product type or «قیمت», then
possibly a title bar) and to the row labels to its right, including merged
cells such as a model name spanning several rows.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import pymupdf

GLYPHS = str.maketrans({
    "Ѯ": "ی", "ѫ": "ی", "Ѱ": "ی", "ѱ": "ی", "Ѭ": "ی", "ҥ": "ت", "ң": "ت", "ӳ": "م", "ӵ": "م",
    "У": "پ", "ي": "ی", "ك": "ک", "،": ",",
    **{chr(0x660 + d): str(d) for d in range(10)}, **{chr(0x6F0 + d): str(d) for d in range(10)},
})
PRICE = re.compile(r"^\d{1,3}(?:,\d{3})+$")
DASH = re.compile(r"^-{3,}$")
DIGITS = re.compile(r"^[\d, ]+$")  # any part of a number
MALFORMED = re.compile(r"^\d[\d,]{4,}$")  # digit groups that are not a well-formed price
GROUP = "گروه "
#: Column headings that never describe the product.
NOT_HEADINGS = ("مدل", "عکس", "تصویر", "محصول", "رنگ", "نوع ملزومات")
BADGES = ("NEW", "order")
_LTR = re.compile(r"[0-9A-Za-z,.]")


@dataclass(eq=False)
class Run:
    """One piece of text on a line, in reading order, and the cell around it."""

    text: str
    x0: float
    x1: float
    y: float
    size: float
    kind: str = "text"  # text, price, dash or malformed
    box: tuple = (None, None, None, None)  # left, top, right, bottom; None when unbounded
    span: tuple | None = None  # top and bottom of a merged label cell
    chain: list[Run] = field(default_factory=list)  # column heading, then the title

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def is_cell(self) -> bool:
        return self.kind != "text"


@dataclass
class Context:
    """Everything printed around one price cell."""

    cell: Run
    heading: str | None  # the column heading, None when the column has none
    titles: list[str]  # a title bar over the table
    labels: list[list[str]]  # row label cells right to left, each cell's lines top to bottom
    groups: list[str]  # «گروه …» headings, outermost first


# --- text -------------------------------------------------------------------


def _chars(page: pymupdf.Page) -> list[tuple]:
    out = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            tilt = dy if abs(dy) < 0.2 else 0.0  # some prices are typed a few degrees off
            for span in line["spans"]:
                for c in span["chars"]:
                    text = unicodedata.normalize("NFKC", c["c"]).translate(GLYPHS)
                    x0, y0, x1, y1 = c["bbox"]
                    ox, oy = c["origin"]
                    baseline = oy * dx - ox * dy if tilt else oy
                    out.append((text, x0, x1, (y0 + y1) / 2, span["size"], baseline, tilt))
    return out


def _place_zero_width(chars: list[tuple]) -> list[tuple]:
    """A zero-width alef goes visually left of the lam that ends where it stands."""
    out: list[tuple] = []
    for c in chars:
        if c[2] - c[1] < 0.3:
            at = next((i for i, o in enumerate(out) if abs(o[2] - c[1]) < 0.3), None)
            if at is not None:
                out.insert(at, c)
                continue
        out.append(c)
    return out


def visual_to_logical(glyphs: list[tuple]) -> str:
    """Glyphs in visual order → text in reading order.

    Persian segments are reversed, Latin letters and numbers are kept, and a
    space goes where the gap between glyphs is over a fifth of the font size.
    """
    spaced: list[tuple] = []
    right = None
    pending: list[tuple] = []  # zero-width glyphs stay with the glyph after them
    for c in glyphs:
        if c[2] - c[1] < 0.3:
            pending.append(c)
            continue
        if right is not None and c[1] - right > 0.2 * c[4]:
            spaced.append((" ",))
        spaced += pending + [c]
        pending = []
        right = c[2] if right is None else max(right, c[2])
    spaced += pending
    segments: list[list] = []
    for c in spaced:
        if c[0] == " ":
            if segments:
                segments[-1][1].append(" ")
            continue
        ltr = bool(_LTR.match(c[0]))
        if segments and segments[-1][0] == ltr:
            segments[-1][1].append(c[0])
        else:
            segments.append([ltr, [c[0]]])
    out = ""
    for ltr, chars in reversed(segments):
        part = ("".join(chars) if ltr else "".join(reversed(chars))).strip()
        if out and part:
            if out[-1].isalnum() and part[0].isalnum() and out[-1].isascii() != part[0].isascii():
                out += " "  # Persian letters meeting Latin letters or digits
            elif not out.endswith(" ") and (part[0] in "-|" or out[-1] in "-|"):
                out += " "
        out += part
    return " ".join(out.split())


def runs(page: pymupdf.Page) -> list[Run]:
    """Text runs: glyphs on one line, cut where the gap exceeds the font size.

    Lines are told apart by baseline: one price can mix fonts whose glyph
    boxes sit at different heights, but its glyphs share a baseline (measured
    along the text direction). Two numbers are also cut apart at a smaller
    gap, since adjacent price cells can sit closer than a font size.
    """
    lines: list[dict] = []
    for c in sorted(_chars(page), key=lambda c: c[5]):
        for line in lines:
            if (abs(line["y"] - c[5]) < 2.5 and abs(line["size"] - c[4]) < 1.5
                    and abs(line["tilt"] - c[6]) < 0.005):
                line["chars"].append(c)
                break
        else:
            lines.append({"y": c[5], "size": c[4], "tilt": c[6], "chars": [c]})
    pieces = []
    for line in lines:
        chars = _place_zero_width(sorted((c for c in line["chars"] if c[0].strip()), key=lambda c: c[1]))
        if not chars:
            continue
        piece = [chars[0]]
        for c in chars[1:]:
            gap = c[1] - piece[-1][2]
            if gap > line["size"] or (gap > 0.4 * line["size"] and c[0].isdigit() and piece[-1][0].isdigit()):
                pieces.append(piece)
                piece = [c]
            else:
                piece.append(c)
        pieces.append(piece)
    out = []
    for piece in pieces:
        text = visual_to_logical(piece)
        kind = ("price" if PRICE.match(text) else "dash" if DASH.match(text)
                else "malformed" if MALFORMED.match(text) else "text")
        out.append(Run(text, min(c[1] for c in piece), max(c[2] for c in piece),
                       sum(c[3] for c in piece) / len(piece), piece[0][4], kind))
    return out


# --- drawn cells ------------------------------------------------------------


@dataclass
class Geometry:
    rects: list[tuple]  # filled or stroked rectangles over 5 pt each way
    rules_h: list[tuple]  # (y, x0, x1)
    rules_v: list[tuple]  # (x, y0, y1)

    @classmethod
    def of(cls, page: pymupdf.Page) -> Geometry:
        rects, rules_h, rules_v = [], [], []
        for drawing in page.get_drawings():
            for item in drawing["items"]:
                if item[0] == "re":
                    r = item[1]
                    if r.width > 5 and r.height > 5:
                        rects.append((r.x0, r.y0, r.x1, r.y1))
                    elif r.height < 2.5 and r.width > 3:
                        rules_h.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
                    elif r.width < 2.5 and r.height > 3:
                        rules_v.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
                elif item[0] == "l":
                    a, b = item[1], item[2]
                    if abs(a.y - b.y) < 0.6 and abs(a.x - b.x) > 3:
                        rules_h.append(((a.y + b.y) / 2, min(a.x, b.x), max(a.x, b.x)))
                    elif abs(a.x - b.x) < 0.6 and abs(a.y - b.y) > 3:
                        rules_v.append(((a.x + b.x) / 2, min(a.y, b.y), max(a.y, b.y)))
        return cls(rects, rules_h, rules_v)

    def _sides(self, x: float, y: float) -> tuple:
        left = max([v[0] for v in self.rules_v if v[1] - 1 <= y <= v[2] + 1 and v[0] < x - 2], default=None)
        right = min([v[0] for v in self.rules_v if v[1] - 1 <= y <= v[2] + 1 and v[0] > x + 2], default=None)
        return left, right

    def cell(self, x: float, y: float) -> tuple:
        """The cell around a point: the nearest rules, inside the smallest rectangle."""
        left, right = self._sides(x, y)
        top = max([h[0] for h in self.rules_h if h[1] - 1 <= x <= h[2] + 1 and h[0] < y - 2], default=None)
        bottom = min([h[0] for h in self.rules_h if h[1] - 1 <= x <= h[2] + 1 and h[0] > y + 2], default=None)
        inside = [r for r in self.rects if r[0] - .5 <= x <= r[2] + .5 and r[1] - .5 <= y <= r[3] + .5]
        if not inside:
            return left, top, right, bottom
        r = min(inside, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
        return (r[0] if left is None else max(r[0], left), r[1] if top is None else max(r[1], top),
                r[2] if right is None else min(r[2], right), r[3] if bottom is None else min(r[3], bottom))

    def span(self, x: float, y: float) -> tuple | None:
        """Top and bottom of a merged label cell.

        Only borders across the whole column count: badges and the tight
        background boxes behind single labels are smaller than the cell.
        """
        left, right = self._sides(x, y)
        if left is None or right is None:
            return None
        a, b = left + 1.5, right - 1.5
        top = max([h[0] for h in self.rules_h if h[1] - 1 <= a and b <= h[2] + 1 and h[0] < y - 2], default=None)
        bottom = min([h[0] for h in self.rules_h if h[1] - 1 <= a and b <= h[2] + 1 and h[0] > y + 2], default=None)
        fills = [r for r in self.rects if r[0] - .5 <= x <= r[2] + .5 and r[1] - .5 <= y <= r[3] + .5
                 and r[2] - r[0] >= right - left - 3]
        if fills:
            r = min(fills, key=lambda r: r[3] - r[1])
            top = r[1] if top is None else max(top, r[1])
            bottom = r[3] if bottom is None else min(bottom, r[3])
        return None if top is None or bottom is None else (top, bottom)


# --- table context ------------------------------------------------------------


def _overlap(run: Run, a: float, b: float) -> float:
    return min(run.x1, b) - max(run.x0, a)


def _bands_above(cell: Run, page_runs: list[Run]) -> list[list[Run]]:
    """Runs above a cell, nearest first, grouped into lines."""
    above = sorted((r for r in page_runs if r.y < cell.y - 6 and r is not cell and r.text not in BADGES),
                   key=lambda r: -r.y)
    bands: list[list[Run]] = []
    for r in above:
        if bands and abs(bands[-1][0].y - r.y) < 5:
            bands[-1].append(r)
        else:
            bands.append([r])
    return bands


def _touches(upper: Run, lower: Run) -> bool:
    """Whether ``upper``'s cell sits directly on ``lower``'s, as within one table."""
    return None in (upper.box[3], lower.box[1]) or abs(upper.box[3] - lower.box[1]) < 3


def _same_column(a: Run, b: Run) -> bool:
    return None not in (a.box[0], a.box[2], b.box[0], b.box[2]) and (
        abs(a.box[0] - b.box[0]) < 3 and abs(a.box[2] - b.box[2]) < 3)


def _chain(cell: Run, page_runs: list[Run]) -> list[Run]:
    """The cell's column heading, then the title over its table if there is one.

    Empty when no single heading stands over the cell. The search never leaves
    the table: text above it belongs to another product, whatever columns the
    two tables have.
    """
    width = cell.x1 - cell.x0
    a, b = cell.x0 - 0.3 * width, cell.x1 + 0.3 * width
    chain: list[Run] = []
    table = None
    for band in _bands_above(cell, page_runs):
        if any(r.text.startswith(GROUP) for r in band):
            break
        if any(r.is_cell and _overlap(r, a, b) > 0 for r in band):
            if chain:
                break  # the table above
            continue  # prices of this column in earlier rows
        texts = [r for r in band if not r.is_cell]
        own = sorted((r for r in texts if _overlap(r, a, b) > 0.3 * width or _same_column(r, cell)),
                     key=lambda r: -_overlap(r, a, b))
        if own:
            if chain and not _touches(own[0], chain[-1]):
                break  # the table above
            if own[0].text in NOT_HEADINGS:
                if not chain:
                    return []
                continue
            if len(own) > 1 and _overlap(own[1], a, b) > 0.5 * _overlap(own[0], a, b):
                return []  # two headings over one price
            chain.append(own[0])
            if table is None:
                celled = [r for r in texts if None not in r.box] or own
                table = (min(r.box[0] if r.box[0] is not None else r.x0 for r in celled),
                         max(r.box[2] if r.box[2] is not None else r.x1 for r in celled))
            continue
        if not chain or table is None:
            if any(None not in r.box and r.box[0] <= cell.x0 and cell.x1 <= r.box[2] for r in texts):
                return []  # a title bar reached with no column heading under it
            continue
        # A title sits in a drawn cell spanning this column, or in a bar over
        # the whole table whose cell a «NEW» badge cuts short.
        boxed = [r for r in texts if None not in r.box and r.box[0] - 1 <= cell.cx <= r.box[2] + 1]
        if len(boxed) == 1:
            if _touches(boxed[0], chain[-1]):
                chain.append(boxed[0])
            break
        inside = [r for r in texts if table[0] - 2 <= r.cx <= table[1] + 2 and r.box[0] is not None]
        if not boxed and len(inside) == 1 and inside[0].box[2] is not None and inside[0].box[2] >= table[1] - 2:
            if _touches(inside[0], chain[-1]):
                chain.append(inside[0])
            break
    return chain


def contexts(page: pymupdf.Page) -> list[Context]:
    page_runs = runs(page)
    geometry = Geometry.of(page)
    for r in page_runs:
        r.box = geometry.cell(r.cx, r.y)
        r.span = geometry.span(r.cx, r.y)
    for r in page_runs:
        # Digits left beside a price in its own cell: the price may be cut short.
        if r.kind == "price" and None not in r.box and any(
                o is not r and o.box == r.box and DIGITS.match(o.text) for o in page_runs):
            r.kind = "malformed"
    texts = [r for r in page_runs if not r.is_cell]
    cells = [r for r in page_runs if r.is_cell]
    groups = sorted((r for r in texts if r.text.startswith(GROUP)), key=lambda r: r.y)
    for cell in cells:
        cell.chain = _chain(cell, page_runs)
    headings = {id(r) for cell in cells for r in cell.chain}
    # A heading with another heading under it and no prices between is a page
    # banner: it applies to every table below it.
    banners = [g for g, h in zip(groups, groups[1:]) if h.y - g.y > 5
               and not any(g.y < c.y < h.y for c in cells)]

    def heading_line(g: Run) -> str:
        line = sorted((r for r in texts if abs(r.y - g.y) < 2 and r.box == g.box), key=lambda r: -r.x1)
        return " ".join(r.text for r in line)

    out = []
    for cell in cells:
        out.append(Context(
            cell=cell,
            heading=cell.chain[0].text if cell.chain else None,
            titles=[r.text for r in cell.chain[1:]],
            labels=_row_labels(cell, page_runs, headings),
            groups=[heading_line(g) for g in _headings_over(cell, groups, banners)],
        ))
    return out


def _headings_over(cell: Run, groups: list[Run], banners: list[Run]) -> list[Run]:
    above = [g for g in groups if g.y < cell.y]
    if not above:
        return []
    return [g for g in above[:-1] if g in banners] + [above[-1]]


def _row_labels(cell: Run, page_runs: list[Run], headings: set[int]) -> list[list[str]]:
    """Labels to the right of a cell on its row, or in merged cells spanning it.

    Collection stops at another price column once a label is found, so a
    table beside this one does not lend its labels.
    """
    left, top, right, bottom = cell.box
    top = cell.y - 8 if top is None else top
    bottom = cell.y + 8 if bottom is None else bottom
    labels: list[Run] = []
    for r in sorted((r for r in page_runs if r.x0 > cell.x1 - 2 and r is not cell), key=lambda r: r.x0):
        same_row = top - 1 <= r.y <= bottom + 1
        extent = r.span or ((r.box[1], r.box[3]) if r.box[1] is not None and r.box[3] is not None else None)
        merged = not r.is_cell and extent is not None and extent[0] - 1 <= cell.y <= extent[1] + 1
        if not (same_row or merged):
            continue
        if r.is_cell:
            if r.chain and labels:
                break
            continue
        if id(r) in headings or r.text in NOT_HEADINGS or r.text.startswith(GROUP):
            continue
        labels.append(r)
    by_cell: dict[tuple, list[Run]] = {}
    for r in labels:
        by_cell.setdefault(tuple(r.box), []).append(r)
    ordered = sorted(by_cell.values(), key=lambda rs: -max(r.x1 for r in rs))
    return [[r.text for r in sorted(rs, key=lambda r: r.y)] for rs in ordered]
