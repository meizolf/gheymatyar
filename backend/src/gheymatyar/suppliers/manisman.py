"""Manisman (مانیسمان) price list: sinks, cooktops, hoods and ovens, 6 pages.

The list is a Word export with ruled tables, found with PyMuPDF's table
finder. Cell text is rebuilt from glyph positions, because the text layer's
own order garbles mixed Persian and Latin (sizes, «1/5», «CH13T(S)»):

* page 1: ordinary and industrial sinks; a type column (تک لگنه, لگن وسط,
  دو لگنه, صنعتی) merged over its rows, and two price columns, براق
  (glossy) and آبی (blue), each a product of its own;
* pages 2–3: built-in and surface fancy sinks, two tables side by side;
* pages 4–5: cooktops, two tables side by side, then furnished cookers;
* page 6: hoods side by side, then built-in ovens.

A product is a description cell with its price cell and, where printed,
its code cell. Prices are Rial as printed. Zero, blank and unreadable prices
are skipped with reasons. The note that 10% VAT is added is ignored: no tax
is read or applied. Codes repeat between sections, so names identify
products; a code Word wrapped onto two lines is not kept.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from pathlib import Path

import pymupdf

from gheymatyar.domain.sale_policy import PIONEERS_SALE_CURRENCY, PRICE_BASIS_PRINTED
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_product_name
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError

BRAND = "مانیسمان"
PRICE = re.compile(r"^\d{1,3}(?:,\d{3})+$")
CODE = re.compile(r"^[0-9A-Za-z]+(?:/[0-9A-Za-z]+)?$")
LATIN = re.compile(r"[A-Za-z]")
DIGITS = str.maketrans({"ي": "ی", "ك": "ک", "،": ",",
                        **{chr(0x660 + d): str(d) for d in range(10)},
                        **{chr(0x6F0 + d): str(d) for d in range(10)}})
#: Section titles (tatweel and spaces removed) → words that start each name.
SECTIONS = {
    "سینکهایمعمولیوصنعتی": "سینک",
    "سینکهایفانتزیتوکار": "سینک فانتزی توکار",
    "سینکهایفانتزیروکار": "سینک فانتزی روکار",
    "اجاقگازهایشیشهایواستیل": "اجاق گاز",
    "هودهایشیشهایواستیل": "",  # each description starts with «هود»
}
#: Page 1 type column (tatweel and spaces removed) → printed type.
SINK_TYPES = {"تکلگنه": "تک لگنه", "لگنوسط": "لگن وسط", "دولگنه": "دو لگنه", "صنعتی": "صنعتی"}
VARIANTS = ("براق", "آبی")


def _key(text: str) -> str:
    return re.sub(r"[\sـ]", "", text)


# --- cell text ----------------------------------------------------------------


def _chars(page: pymupdf.Page) -> list[dict]:
    out = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for c in span["chars"]:
                    x0, y0, x1, y1 = c["bbox"]
                    # Latin letters set in a Persian-only font print as empty boxes.
                    blank = bool(LATIN.match(c["c"])) and "Nazanin" in span["font"]
                    out.append({"c": unicodedata.normalize("NFKC", c["c"]).translate(DIGITS),
                                "x0": x0, "x1": x1, "y": (y0 + y1) / 2, "size": span["size"],
                                "blank": blank})
    return out


def _strong(ch: str) -> str | None:
    if re.match(r"[0-9A-Za-z]", ch):
        return "L"
    if "؀" <= ch <= "ۿ" or "ﭐ" <= ch <= "﻿":
        return "R"
    return None


def _place_zero_width(chars: list[dict]) -> list[dict]:
    """A lam-alef's zero-width alef goes visually left of the lam it follows."""
    out: list[dict] = []
    for c in chars:
        if c["x1"] - c["x0"] < 0.3:
            at = next((i for i, o in enumerate(out) if abs(o["x1"] - c["x0"]) < 0.3), None)
            if at is not None:
                out.insert(at, c)
                continue
        out.append(c)
    return out


def line_text(chars: list[dict]) -> str:
    """One line of glyphs, in visual order, as text in reading order.

    A simplified bidi pass: Persian runs are reversed, Latin and number runs
    kept. Spaces and punctuation between Latin text stay with it («CS 590 B»,
    «GH11 (S)»); a slash between digits joins them («1/5», «18/1»); anything
    else, such as «*» in a size, follows the right-to-left line.
    """
    flat = [ch for c in _place_zero_width(sorted(chars, key=lambda c: c["x0"])) for ch in c["c"]]
    kinds = [_strong(ch) for ch in flat]
    resolved = list(kinds)
    i = 0
    while i < len(flat):
        if kinds[i]:
            i += 1
            continue
        j = i
        while j < len(flat) and not kinds[j]:
            j += 1
        kind = "R"
        if 0 < i and j < len(flat) and kinds[i - 1] == "L" and kinds[j] == "L":
            if LATIN.match(flat[i - 1]) or LATIN.match(flat[j]) or "".join(flat[i:j]).strip() in ("/", ",", "."):
                kind = "L"
        resolved[i:j] = [kind] * (j - i)
        i = j
    for m, ch in enumerate(flat):  # the «)» closing a Latin «(S»
        if ch == ")" and resolved[m] == "R" and m and resolved[m - 1] == "L":
            opened = sum(1 for q in range(m) if flat[q] == "(" and resolved[q] == "L")
            closed = sum(1 for q in range(m) if flat[q] == ")" and resolved[q] == "L")
            if opened > closed:
                resolved[m] = "L"
    runs: list[list] = []
    for ch, kind in zip(flat, resolved):
        if runs and runs[-1][0] == kind:
            runs[-1][1].append(ch)
        else:
            runs.append([kind, [ch]])
    text = "".join("".join(cs) if kind == "L" else "".join(reversed(cs)) for kind, cs in reversed(runs))
    text = re.sub(r"(\d) */ *(\d)", r"\1/\2", text)
    return " ".join(text.split())


def _inside(chars: list[dict], rect: tuple) -> list[dict]:
    x0, y0, x1, y1 = rect
    return [c for c in chars if x0 <= (c["x0"] + c["x1"]) / 2 <= x1 and y0 <= c["y"] <= y1]


def cell_lines(chars: list[dict], rect: tuple) -> list[str]:
    inside = _inside(chars, rect)
    lines: list[list[dict]] = []
    for c in sorted(inside, key=lambda c: c["y"]):
        for line in lines:
            if abs(line[0]["y"] - c["y"]) < 0.4 * c["size"]:
                line.append(c)
                break
        else:
            lines.append([c])
    return [t for t in (line_text(line) for line in lines) if t]


# --- tables -------------------------------------------------------------------


def _role(text: str) -> str | None:
    key = _key(text)
    if "شرح" in key:
        return "desc"
    if "قیمت" in key:
        return "price"
    if key in VARIANTS:
        return key
    if "کد" in key or "دک" in key:
        return "code"
    if key in ("نوع", "ونع"):
        return "type"
    return None


def _overlap(a: tuple, b: tuple) -> float:
    return min(a[2], b[2]) - max(a[0], b[0])


def read_tables(page: pymupdf.Page, previous: list[tuple] | None = None) -> list[dict]:
    """Each table: its title (if printed in it) and its rows as {column: text}.

    Columns come from the header rows, the rows above the first price; a
    table continued from the previous page without headers keeps that
    page's columns. Each data cell joins the header column it overlaps most.
    """
    chars = _chars(page)
    tables = []
    for table in page.find_tables().tables:
        grid = [[None if c is None else (cell_lines(chars, c), c) for c in row.cells] for row in table.rows]
        blank = {tuple(c) for row in table.rows for c in row.cells
                 if c is not None and any(ch["blank"] for ch in _inside(chars, c))}
        title, columns, data = "", [], []
        for row in grid:
            cells = [(" ".join(lines), rect) for lines, rect in (c for c in row if c) if lines]
            if not cells:
                continue
            if any(PRICE.match(t) or t == "0" for t, _ in cells):
                if not columns and not data and previous:
                    columns = list(previous)
                if columns:
                    data.append(row)
                    continue
            roles = [(_role(t), rect) for t, rect in cells]
            if not columns and len(cells) == 1 and roles[0][0] is None:
                title = cells[0][0]
                continue
            columns += [(role, rect) for role, rect in roles if role]
        # A price column split into براق and آبی is two variant columns.
        if any(role in VARIANTS for role, _ in columns):
            columns = [(role, rect) for role, rect in columns
                       if role != "price" or not any(r in VARIANTS and _overlap(rect, x) > 0 for r, x in columns)]
        rows = []
        for row in data:
            values: dict[int, list[str]] = {}
            for c in row:
                if c is None:
                    continue
                lines, rect = c
                best = max(range(len(columns)), key=lambda k: _overlap(rect, columns[k][1]))
                if _overlap(rect, columns[best][1]) > 0:
                    values.setdefault(best, []).extend(lines)
                    if tuple(rect) in blank:
                        values.setdefault("blank", []).append(best)
            rows.append(values)
        tables.append({"title": title, "columns": columns, "rows": rows})
        previous = columns
    return tables


def _halves(columns: list[tuple]) -> list[dict]:
    """Side-by-side tables: each description column with the price, variant,
    code and type columns between it and its neighbours."""
    descs = sorted((k for k, (role, _) in enumerate(columns) if role == "desc"),
                   key=lambda k: columns[k][1][0])
    halves = []
    for n, d in enumerate(descs):
        left = columns[descs[n - 1]][1][2] if n else -1e9
        right = columns[descs[n + 1]][1][0] if n + 1 < len(descs) else 1e9
        x = columns[d][1]
        prices = [k for k, (role, r) in enumerate(columns)
                  if role in ("price", *VARIANTS) and left <= r[0] and r[2] <= x[0] + 1]
        after = [k for k, (role, r) in enumerate(columns) if x[2] - 1 <= r[0] and r[2] <= right + 1]
        halves.append({"desc": d, "prices": prices,
                       "code": next((k for k in after if columns[k][0] == "code"), None),
                       "type": next((k for k in after if columns[k][0] == "type"), None)})
    return halves


# --- products -----------------------------------------------------------------


def clean_name(text: str) -> str:
    """Spaces where Persian meets digits, sizes with «×», brackets only
    around a Latin letter («GH8(S)»), a word repeated next to itself once."""
    text = re.sub(r"\((\s*[A-Za-z]\s*)\)", lambda m: "\0" + m[1].strip() + "\1", text)
    text = re.sub(r"[()]", " ", text).replace("\0", "(").replace("\1", ")")
    text = re.sub(r"\s*\*\s*", "×", text)
    text = re.sub(r"([؀-ۿ])(\d)", r"\1 \2", text)
    text = re.sub(r"(\d)([؀-ۿ])", r"\1 \2", text)
    text = re.sub(r"([؀-ۿ])([A-Za-z])", r"\1 \2", text)
    text = re.sub(r"([A-Za-z])([؀-ۿ])", r"\1 \2", text)
    # A dash between Persian words is spaced; one inside a model («CS-130») is not.
    text = re.sub(r"\s*[-–]\s*(?=[؀-ۿ])|(?<=[؀-ۿ])\s*[-–]\s*|\s+[-–]\s*|\s*[-–]\s+", " - ", text)
    words: list[str] = []
    for word in text.split():
        if not words or words[-1] != word:
            words.append(word)
    return " ".join(words).strip(" -–")


def _name(prefix: str, sink_type: str, desc: str, variant: str) -> str:
    desc = clean_name(desc)
    if prefix and desc.startswith(prefix):
        prefix = ""
    stem = sink_type.replace("لگنه", "لگن")
    if sink_type and _key(stem) in _key(desc):
        sink_type = ""  # «تک لگن 50×50» already says it
    for word in ("توکار", "روکار"):
        if word in prefix.split():
            desc = " ".join(w for w in desc.split() if w != word)
    return clean_name(" ".join(p for p in (prefix, sink_type, desc, variant) if p))


def products(pages: list[list[dict]]) -> tuple[list[dict], list[str]]:
    found: list[dict] = []
    skipped: list[str] = []
    section = None
    for number, tables in enumerate(pages, start=1):
        for table in tables:
            if table["title"]:
                key = _key(table["title"])
                if key not in SECTIONS:
                    raise SupplierPdfError(f"Manisman: unknown section {table['title']!r} on page {number}")
                section = key
            elif section is None:
                raise SupplierPdfError(f"Manisman: table without a section on page {number}")
            prefix = SECTIONS[section]
            columns = table["columns"]
            for half in _halves(columns):
                sink_type = ""
                for values in table["rows"]:
                    if half["type"] is not None and values.get(half["type"]):
                        # Printed vertically, a letter per line: compare the letters.
                        letters = sorted(_key(" ".join(values[half["type"]])))
                        sink_type = next((t for k, t in SINK_TYPES.items() if sorted(k) == letters), "")
                        if not sink_type:
                            raise SupplierPdfError(f"Manisman: unknown sink type on page {number}")
                    desc = " ".join(values.get(half["desc"], []))
                    if not desc:
                        continue
                    if half["desc"] in values.get("blank", []):
                        skipped.append(f"page {number} {clean_name(desc)}: model letters print as empty boxes")
                        continue
                    code_lines = values.get(half["code"], []) if half["code"] is not None else []
                    code = code_lines[0] if len(code_lines) == 1 and CODE.match(code_lines[0]) else None
                    for k in half["prices"]:
                        role = columns[k][0]
                        variant = role if role in VARIANTS else ""
                        name = _name(prefix, sink_type, desc, variant)
                        text = " ".join(values.get(k, []))
                        where = f"page {number} {name}"
                        if not text:
                            skipped.append(f"{where}: no price")
                        elif text == "0":
                            skipped.append(f"{where}: price 0")
                        elif not PRICE.match(text):
                            skipped.append(f"{where}: unreadable price {text!r}")
                        else:
                            found.append({"page": number, "name": name, "code": code,
                                          "price": Decimal(text.replace(",", "")),
                                          "section": prefix or "هود و فر", "wrapped_code": len(code_lines) > 1})
    by_name: dict[str, list[dict]] = {}
    for r in found:
        by_name.setdefault(r["name"], []).append(r)
    out = []
    for name, rs in by_name.items():
        codes = [r["code"] for r in rs]
        if len(rs) > 1 and None not in codes and len(set(codes)) == len(codes):
            # One description under different codes: the code tells them apart.
            out += [{**r, "name": f"{name} کد {r['code']}"} for r in rs]
        elif len({r["price"] for r in rs}) > 1 or len(set(codes)) > 1:
            skipped.append(f"{name}: printed more than once with different prices or codes")
        else:
            out.append(rs[0])
    return out, skipped


class ManismanProcessor(BaseSupplierProcessor):
    supplier_key = "manisman"
    display_name = "مانیسمان"

    def detection_rules(self) -> DetectionRules:
        # The brand is not printed in the list; its tables are recognized.
        return DetectionRules(
            layout_marker_sets=(("سینکهای معمولی و صنعتی", "سایزCM", "قیمت همکار", "تک لگن"),),
        )

    def normalize_supplier_name(self, name: str) -> str:
        return normalize_product_name(name)

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        try:
            pages: list[list[dict]] = []
            with pymupdf.open(source) as doc:
                for page in doc:
                    last = next((t["columns"] for tables in reversed(pages) for t in reversed(tables)), None)
                    pages.append(read_tables(page, last))
        except Exception as exc:  # noqa: BLE001 - PyMuPDF failures
            raise SupplierPdfError(f"could not read Manisman PDF: {exc}") from exc
        found, skipped = products(pages)
        if not found:
            raise SupplierPdfError("Manisman list has no readable prices")
        warnings = [f"skipped {len(skipped)} prices that could not be used safely"] if skipped else []
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=[self._item(r) for r in found],
            warnings=warnings + skipped,
            source_metadata={"source": "pdf", "file": source.name, "item_count": len(found),
                             "skipped": len(skipped)},
        )

    def _item(self, record: dict) -> SupplierPriceItem:
        return SupplierPriceItem(
            supplier_id=self.supplier_key,
            supplier_code=record["code"],
            supplier_name=f"{BRAND} {record['name']}",
            price=record["price"],
            raw_values={
                "currency": PIONEERS_SALE_CURRENCY,
                "price_basis": PRICE_BASIS_PRINTED,
                "page": record["page"],
                "section": record["section"],
            },
        )
