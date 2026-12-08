"""Read the digits of the scanned Polymer Golpayegan (PG 234) list.

The PDF is a scan that Acrobat converted with ClearScan: the page image had
its recognised text erased, and the text is redrawn on top as vector glyphs
from synthesised fonts. Those glyphs show the printed shapes, but their
Unicode map is Acrobat's guess (Persian digits come out as «V», «A», «f», …)
and is not reliable. Acrobat also left some words only in the image.

So the text is read from its shapes:

1. Every page is rendered with only its text: images and path painting are
   dropped from the content streams of an in-memory copy.
2. Each product row is found from its Latin code («PG 0022 P»), whose text
   layer is reliable. The row's band left of the code is cut into connected
   ink components, one per printed character.
3. Each component is compared with labelled templates (``pg_glyphs``) by its
   bitmap and its size and position against the row's digit height. A
   character is accepted only when the nearest template is close and the
   nearest template of any other character is clearly farther. Anything
   else reads as «?».

Text the conversion left in the page image is checked separately: a value
with dark leftover ink beside or inside it is not used, because a digit of
it may be missing from the vector text.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops

ZOOM = 5  # 360 dpi: the ClearScan glyphs are vector, so this is cheap and sharp
INK = 170  # grey level below which a text pixel is ink
GLYPH = 16  # template bitmap side
MAX_DISTANCE = 0.6
MIN_MARGIN = 0.06
WORD_GAP = 0.55  # gap between words, in digit heights
RASTER_INK = 110  # grey level of leftover printed text in the page image
LINE_INK = 180  # grey level still part of a ruling line
LINE_RUN = 12  # scan pixels: a dark run this long across is a ruling line

_PAINT = re.compile(rb"(?<=\s)(?:S|s|f\*?|F|B\*?|b\*?)(?=\s)")
_DRAW_XOBJECT = re.compile(rb"/[^\s/\[\]()<>]+\s+Do(?=\s)")
_CODE = re.compile(r"PG\s*([0-9IlOoi|]{4,5})\s*([PF])")
_CODE_DIGITS = str.maketrans({"I": "1", "l": "1", "i": "1", "|": "1", "O": "0", "o": "0"})


@dataclass
class Word:
    text: str
    x0: int
    x1: int
    y0: int
    y1: int


def text_only_document(path: str | Path) -> pymupdf.Document:
    """An in-memory copy whose pages draw only their text."""
    doc = pymupdf.open(path)
    for page in doc:
        for xref in page.get_contents():
            stream = doc.xref_stream(xref)
            doc.update_stream(xref, _DRAW_XOBJECT.sub(b"", _PAINT.sub(b"n", stream)))
    return doc


def page_codes(page: pymupdf.Page) -> list[dict]:
    """Product codes in the text layer: «PG», four or five digits, P or F."""
    words = sorted(page.get_text("words"), key=lambda w: w[0])
    found = []
    for word in words:
        if not word[4].startswith("PG"):
            continue
        middle = (word[1] + word[3]) / 2
        parts = [word]
        for other in words:
            if (other is not word and abs((other[1] + other[3]) / 2 - middle) < 3
                    and parts[-1][2] - 3 <= other[0] <= parts[-1][2] + 12):
                parts.append(other)
                if len(parts) == 3:
                    break
        for size in range(len(parts), 0, -1):
            text = " ".join(p[4] for p in parts[:size])
            match = _CODE.fullmatch(text)
            if match:
                digits = match.group(1).translate(_CODE_DIGITS)
                found.append({"code": f"PG {digits} {match.group(2)}", "text": text,
                              "x0": word[0], "x1": parts[size - 1][2], "y": middle})
                break
    return found


def _runs(values, *, gap: int = 0) -> list[tuple[int, int]]:
    """(start, end) of nonzero runs; runs closer than ``gap`` merge."""
    runs: list[list[int]] = []
    for i, v in enumerate(values):
        if v:
            if runs and i - runs[-1][1] <= gap + 1:
                runs[-1][1] = i
            else:
                runs.append([i, i])
    return [(a, b + 1) for a, b in runs]


def _components(ink: Image.Image, top: int, bottom: int):
    """Characters whose ink centre lies in rows top..bottom of a binary image.

    Characters are separated by blank columns inside the band; each one's
    vertical extent is followed in the full crop, so a glyph that crosses the
    band's edge stays whole and a glyph of the next row is left out.
    """
    band = ink.crop((0, top, ink.width, bottom))
    columns = band.resize((band.width, 1), Image.BOX).get_flattened_data()
    found = []
    for x0, x1 in _runs(columns):
        strip = ink.crop((x0, 0, x1, ink.height))
        rows = strip.resize((1, strip.height), Image.BOX).get_flattened_data()
        for y0, y1 in _runs(rows):
            if not top <= (y0 + y1) / 2 < bottom:
                continue
            piece = strip.crop((0, y0, x1 - x0, y1))
            box = piece.getbbox()
            if box:
                found.append((x0 + box[0], y0 + box[1], x0 + box[2], y0 + box[3],
                               piece.crop(box)))
    return found


def _reference(boxes, members) -> tuple[float, float]:
    """Digit height and baseline of a word, from its taller characters."""
    heights = sorted(boxes[k][3] - boxes[k][1] for k in members)
    height = heights[min(len(heights) - 1, int(len(heights) * 0.9))]
    tall = [boxes[k][3] for k in members if boxes[k][3] - boxes[k][1] > 0.7 * height]
    return height, statistics.median(tall)


def _row_reference(boxes) -> tuple[float, float]:
    """The most common character height in the row (digits outnumber letters)."""
    heights = [b[3] - b[1] for b in boxes if b[3] - b[1] >= 6]
    if not heights:
        return 1.0, 0.0
    mode = max(heights, key=lambda h: sum(1 for g in heights if abs(g - h) <= 0.1 * h))
    near = [b for b in boxes if abs((b[3] - b[1]) - mode) <= 0.1 * mode]
    return statistics.median(b[3] - b[1] for b in near), statistics.median(b[3] for b in near)


def features(mask: Image.Image, box, height: float, base: float) -> dict:
    width, tall = mask.size
    side = max(width, tall)
    square = Image.new("L", (side, side), 0)
    square.paste(mask, ((side - width) // 2, (side - tall) // 2))
    return {
        "img": square.resize((GLYPH, GLYPH), Image.BOX),
        "h": tall / height, "w": width / height,
        "top": (base - box[1]) / height, "bot": (base - box[3]) / height,
    }


def distance(a: dict, b: dict) -> float:
    pixels = ImageChops.difference(a["img"], b["img"]).resize((1, 1), Image.BOX).getpixel((0, 0)) / 255
    return (pixels + 0.3 * (abs(a["h"] - b["h"]) + abs(a["w"] - b["w"]))
            + 0.1 * (abs(a["top"] - b["top"]) + abs(a["bot"] - b["bot"])))


@lru_cache(maxsize=1)
def templates() -> tuple[tuple[str, dict], ...]:
    from gheymatyar.suppliers.pg_glyphs import TEMPLATES

    out = []
    for char, h, w, top, bot, pixels in TEMPLATES:
        image = Image.frombytes("L", (GLYPH, GLYPH), bytes(int(c, 16) * 17 for c in pixels))
        out.append((char, {"img": image, "h": h, "w": w, "top": top, "bot": bot}))
    return tuple(out)


def _nearest(feature: dict, *, prefilter: bool) -> list[tuple[str, float]]:
    """Each character's nearest template distance, nearest first."""
    best: dict[str, float] = {}
    for char, template in templates():
        if prefilter and (abs(template["h"] - feature["h"]) > 0.35
                          or abs(template["w"] - feature["w"]) > 0.35):
            continue
        d = distance(feature, template)
        if d < best.get(char, 9.0):
            best[char] = d
    return sorted(best.items(), key=lambda t: t[1])


def classify(feature: dict) -> tuple[str, float, float]:
    """(character, distance, margin); «?» when the match is not clear."""
    ranked = _nearest(feature, prefilter=True)
    if len(ranked) < 2:  # the size filter left one character: compare with all
        ranked = _nearest(feature, prefilter=False)
    if not ranked:
        return "?", 9.0, 0.0
    margin = ranked[1][1] - ranked[0][1] if len(ranked) > 1 else 0.0
    if ranked[0][1] > MAX_DISTANCE or margin < MIN_MARGIN:
        return "?", ranked[0][1], margin
    return ranked[0][0], ranked[0][1], margin


def segment_row(image: Image.Image, *, left: float, right: float, top: float, bottom: float):
    """Characters left of a code whose centre lies between top and bottom (points)."""
    span = bottom - top
    x0, x1 = int(left * ZOOM) + 2, int(right * ZOOM) - 3
    y0, y1 = int((top - span / 2) * ZOOM), int((bottom + span / 2) * ZOOM)
    ink = image.crop((x0, y0, x1, y1)).point(lambda v: 255 if v < INK else 0)
    found = _components(ink, int(top * ZOOM) - y0, int(bottom * ZOOM) - y0)
    found = [(x0 + c[0], y0 + c[1], x0 + c[2], y0 + c[3], c[4]) for c in found]
    found.sort(key=lambda c: c[0])
    return found


def row_bands(codes: list[dict]) -> list[tuple[dict, float, float, float]]:
    """(code, left, top, bottom) in points for every code on a page.

    Codes stacked in one column are one table: each row reaches halfway to
    its neighbours. A table to the left ends where the codes of the next
    table to its right start.
    """
    out = []
    for code in codes:
        column = sorted(c["y"] for c in codes if abs(c["x0"] - code["x0"]) < 30)
        gaps = [b - a for a, b in zip(column, column[1:]) if b - a > 4]
        pitch = statistics.median(gaps) if gaps else 14.0
        above = [y for y in column if y < code["y"] - 4]
        below = [y for y in column if y > code["y"] + 4]
        top = (above[-1] + code["y"]) / 2 if above and code["y"] - above[-1] < 1.6 * pitch else code["y"] - pitch / 2
        bottom = (below[0] + code["y"]) / 2 if below and below[0] - code["y"] < 1.6 * pitch else code["y"] + pitch / 2
        left = max([c["x1"] for c in codes if c["x1"] < code["x0"] - 5] + [25.0])
        out.append((code, left, top, bottom))
    return out


def read_row(components) -> tuple[list[Word], float]:
    """Group components into words and read each character."""
    if not components:
        return [], 1.0
    boxes = [c[:4] for c in components]
    row_height, row_base = _row_reference(boxes)
    groups = [[0]]
    for k in range(1, len(boxes)):
        if boxes[k][0] - boxes[k - 1][2] > WORD_GAP * row_height:
            groups.append([k])
        else:
            groups[-1].append(k)
    words = []
    for members in groups:
        height, base = _reference(boxes, members) if len(members) >= 3 else (row_height, row_base)
        height = max(height, 1.0)
        chars = []
        for k in members:
            char = _read_char(components[k][4], boxes[k], height, base)
            chars.append(char)
            if char == "?" and k == members[0] and len(members) > 2:
                chars.extend("?" * (len(members) - 1))  # Persian text, not a number
                break
        text = "".join(chars)
        words.append(Word(text, boxes[members[0]][0], boxes[members[-1]][2],
                          min(boxes[k][1] for k in members), max(boxes[k][3] for k in members)))
    return words, row_height


_CACHE: dict[tuple, str] = {}


def _read_char(mask: Image.Image, box, height: float, base: float) -> str:
    """Classify one component; identical shapes at the same place in the line reuse it."""
    feature = features(mask, box, height, base)
    key = (mask.size, mask.tobytes(), round(feature["top"], 2), round(feature["bot"], 2),
           round(height, 1))
    if key not in _CACHE:
        if len(_CACHE) > 50_000:
            _CACHE.clear()
        _CACHE[key] = classify(feature)[0]
    return _CACHE[key]


class RasterCheck:
    """Leftover printed text in a page's scanned image (where ClearScan missed it)."""

    def __init__(self, doc: pymupdf.Document, page: pymupdf.Page) -> None:
        infos = [i for i in page.get_image_info(xrefs=True) if i["xref"]]
        self.image = None
        if not infos:
            return
        info = max(infos, key=lambda i: i["width"] * i["height"])
        pix = pymupdf.Pixmap(doc, info["xref"])
        if pix.n - pix.alpha != 1:
            pix = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        self.image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        x0, y0, x1, y1 = info["bbox"]
        self.origin = (x0, y0)
        self.scale = (pix.width / (x1 - x0), pix.height / (y1 - y0))

    def has_ink(self, box: tuple[float, float, float, float], *, top: float, bottom: float) -> bool:
        """Dark printed specks in the box (points).

        Ruling lines are not specks: a dark run at least ``LINE_RUN`` pixels
        long across, or spanning most of the row (top..bottom) down, is a
        line, even when the scan is slightly skewed.
        """
        if self.image is None:
            return False
        (ox, oy), (sx, sy) = self.origin, self.scale
        x0, x1 = int((box[0] - ox) * sx), int((box[2] - ox) * sx) + 1
        r0, r1 = int((min(top, box[1]) - oy) * sy), int((max(bottom, box[3]) - oy) * sy) + 1
        b0, b1 = int((box[1] - oy) * sy) - r0, int((box[3] - oy) * sy) + 1 - r0
        if x1 <= x0 or r1 <= r0:
            return False
        crop = self.image.crop((x0, r0, x1, r1))
        width, height = crop.size
        levels = crop.get_flattened_data()
        dark = [v < RASTER_INK for v in levels]
        inked = [v < LINE_INK for v in levels]  # lines are followed through grey pixels
        line = [False] * len(dark)
        for y in range(height):  # long horizontal runs
            x = 0
            while x < width:
                if inked[y * width + x]:
                    end = x
                    while end < width and inked[y * width + end]:
                        end += 1
                    if end - x >= LINE_RUN:
                        for k in range(x, end):
                            line[y * width + k] = True
                    x = end
                else:
                    x += 1
        tall = max(int(0.8 * (bottom - top) * sy), LINE_RUN)
        for x in range(width):  # long vertical runs; a run cut by the crop counts at half
            y = 0
            while y < height:
                if inked[y * width + x]:
                    end = y
                    while end < height and inked[end * width + x]:
                        end += 1
                    cut = y == 0 or end == height
                    if end - y >= (tall // 2 if cut else tall):
                        for k in range(y, end):
                            line[k * width + x] = True
                    y = end
                else:
                    y += 1
        specks = 0
        for y in range(max(b0, 2), min(b1, height - 2)):
            for x in range(2, width - 2):  # ink at the crop's edge belongs to what lies beyond
                i = y * width + x
                if dark[i] and not line[i] and not any(
                        line[j] for j in (i - 1, i + 1, i - width, i + width)):
                    specks += 1
        return specks >= 4
