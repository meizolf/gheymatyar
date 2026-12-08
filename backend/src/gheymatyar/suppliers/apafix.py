"""APAFIX (آپافیکس, Arman Paydar Apadana) clamp price list, 12 pages.

Each page holds one or two product tables under a product title («بست روکش
دار» / «مهره جوشی»). The usual columns are کد کالا، سایز (inch and mm side
by side)، تعداد در کارتن، قیمت (ریال). Page 1 has two price columns, «قیمت
M8» and «قیمت M10/M8»: each priced cell is its own product («مهره M8»,
«مهره M8/M10») under the same code. Page 12 is a U-bolt matrix: sizes down
the right, one price column per rod («مفتول 8», «مفتول 10», …).

The table rules are drawn without column lines, so pdfplumber merges every
row into one cell. Words are placed instead by position: the header words
are grouped into columns, and each value goes to the nearest column. A
carton count can never land in a price column this way, and a blank carton
or M8 cell stays blank.

Codes are eight digits with a leading zero (01301600) and stay strings.
Prices are Rial as printed: never converted and never multiplied by the
carton count. «استعلام» (ask for price) rows are skipped.
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from gheymatyar.domain.sale_policy import PIONEERS_SALE_CURRENCY, PRICE_BASIS_PRINTED
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_digits
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.fitting_sizes import inch_part
from gheymatyar.suppliers.textutil import contains_arabic, parse_grouped_amount, polish_persian

BRAND = "آپافیکس"
_CODE = re.compile(r"^\d{8}$")
_ASK = "استعلام"
_LINE = 4.0  # points: words whose middles are this close share a line
_COLUMN_GAP = 6.0  # points between header words of different columns
_MIRROR = str.maketrans("()", ")(")


def _clean(text: str) -> str:
    return polish_persian(normalize_digits(text).replace("ﻻ", "لا").replace("ﻼ", "لا"))


def _lines(page: pymupdf.Page) -> list[list[tuple[float, float, str]]]:
    """Words as (x0, x1, text), grouped into lines from top to bottom."""
    words = sorted(page.get_text("words"), key=lambda w: (w[1] + w[3]) / 2)
    lines: list[list] = []
    last = None
    for x0, top, x1, bottom, text, *_ in words:
        middle = (top + bottom) / 2
        if lines and middle - last <= _LINE:
            lines[-1].append((x0, x1, _clean(text)))
        else:
            lines.append([(x0, x1, _clean(text))])
        last = middle
    return lines


def _persian_line(line) -> str:
    """A right-to-left line in reading order, brackets mirrored back."""
    text = " ".join(word for _x0, _x1, word in sorted(line, key=lambda w: -w[0]))
    # The «لا» ligature is a word of its own in this text layer: «رگ لا ژی».
    text = re.sub(r"\s*لا\s*", "لا", text.translate(_MIRROR))
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", text))


def _columns(header) -> list[dict]:
    """Header words grouped into columns, each with its x range and role."""
    groups: list[list] = []
    for word in sorted(header, key=lambda w: w[0]):
        if groups and word[0] - groups[-1][-1][1] < _COLUMN_GAP:
            groups[-1].append(word)
        else:
            groups.append([word])
    columns = []
    for group in groups:
        words = [w[2] for w in group]
        text = " ".join(words)
        column = {"x0": group[0][0], "x1": group[-1][1], "variant": None}
        if "قیمت" in words:
            column["role"] = "price"
            if "M10/M8" in words:
                column["variant"] = "مهره M8/M10"
            elif "M8" in words:
                column["variant"] = "مهره M8"
        elif "کارتن" in words:
            column["role"] = "carton"
        elif "سایز" in words:
            column["role"] = "size"
        elif "کد" in words:
            column["role"] = "code"
        elif "مفتول" in words or "بلند" in words:
            column["role"] = "price"
            column["variant"] = _persian_line(group)  # «مفتول 8»
        else:
            raise SupplierPdfError(f"APAFIX: unknown header column {text!r}")
        columns.append(column)
    return columns


def _nearest(columns, word) -> dict:
    middle = (word[0] + word[1]) / 2
    return min(columns, key=lambda c: abs((c["x0"] + c["x1"]) / 2 - middle))


class ApafixProcessor(BaseSupplierProcessor):
    supplier_key = "apafix"
    display_name = "آپافیکس"

    def detection_rules(self) -> DetectionRules:
        # The APA FIX logo is an image; the site and Instagram name are text.
        return DetectionRules(
            strong_markers=("apasazeh",),
            weak_markers=("روكش دار", "رگلاژی", "اسپرينكلر"),
        )

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        rows: list[dict] = []
        skipped: list[str] = []
        try:
            with pymupdf.open(source) as doc:
                for index, page in enumerate(doc, start=1):
                    rows.extend(self._page_rows(_lines(page), index, skipped))
        except SupplierPdfError:
            raise
        except Exception as exc:  # noqa: BLE001 - PyMuPDF failures
            raise SupplierPdfError(f"could not read APAFIX PDF: {exc}") from exc
        if not rows:
            raise SupplierPdfError("APAFIX list has no priced products")
        names = [row["name"] for row in rows]
        if len(names) != len(set(names)):
            repeated = sorted({n for n in names if names.count(n) > 1})
            raise SupplierPdfError(f"APAFIX list repeats products: {repeated[:3]}")
        items = [self._item(row) for row in rows]
        warnings = [f"skipped {len(skipped)} prices marked {_ASK}"] if skipped else []
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings + skipped[:20],
            source_metadata={"source": "pdf", "file": source.name, "item_count": len(items)},
        )

    def _page_rows(self, lines, page: int, skipped: list[str]) -> list[dict]:
        out: list[dict] = []
        title: list[str] = []
        columns: list[dict] | None = None
        for line in lines:
            words = {w[2] for w in line}
            if "apasazeh" in " ".join(words) or "www.apasazeh.com" in words:
                break  # footer
            if "شهریور" in words:
                title, columns = [], None  # page banner
                continue
            if "سایز" in words and ({"کارتن", "مفتول", "کد"} & words):
                if not title:
                    raise SupplierPdfError(f"APAFIX page {page}: table without a title")
                columns = _columns(line)
                product = " ".join(title)
                title = []
                continue
            if columns is not None:
                row = self._row(line, columns, product, page, skipped)
                if row is not None:
                    out.extend(row)
                    continue
                columns = None  # the table ended
            joined = re.sub(r"[\s()]", "", "".join(sorted(words)))
            if contains_arabic(joined) and joined not in {"ریالقیمت", "قیمتریال"}:
                title.append(_persian_line(line))  # «قیمت (ریال)» over a matrix is not
        return out

    def _row(self, line, columns, product: str, page: int, skipped: list[str]):
        """Priced products of one table line, or None if it is not a row."""
        cells: dict[int, list] = {}
        for word in line:
            cells.setdefault(id(_nearest(columns, word)), []).append(word)
        size_column = next(c for c in columns if c["role"] == "size")
        size_words = cells.get(id(size_column), [])
        prices = [w for c in columns if c["role"] == "price" for w in cells.get(id(c), [])]
        if not prices or not any(any(ch.isdigit() for ch in w[2]) for w in size_words):
            return None  # not a table row (a title, or the footer's phone numbers)
        middle = (size_column["x0"] + size_column["x1"]) / 2
        has_mm = any(c["role"] == "code" or c["role"] == "carton" for c in columns)
        inch_words = [w for w in size_words if not has_mm or (w[0] + w[1]) / 2 < middle]
        mm_words = [w for w in size_words if has_mm and (w[0] + w[1]) / 2 >= middle]
        inch_text = " ".join(w[2] for w in sorted(inch_words, key=lambda w: w[0]))
        inch = inch_part(inch_text)
        mm_text = "".join(w[2] for w in mm_words)
        mm = re.sub(r"\D", "", mm_text)
        if inch is None or (has_mm and not mm):
            raise SupplierPdfError(f"APAFIX page {page}: size {inch_text!r} {mm_text!r} unreadable")
        size = f'سایز {inch}"'
        if mm:
            size += f" ({mm} میلی متر{' PVC' if 'PVC' in mm_text else ''})"

        def text(role: str) -> str:
            column = next((c for c in columns if c["role"] == role), None)
            words = cells.get(id(column), []) if column else []
            return " ".join(w[2] for w in sorted(words, key=lambda w: w[0]))

        code = text("code") or None
        if code is not None and not _CODE.match(code):
            raise SupplierPdfError(f"APAFIX page {page}: code {code!r} unreadable")
        carton = text("carton")
        out = []
        for column in (c for c in columns if c["role"] == "price"):
            printed = _persian_line(cells.get(id(column), []))
            if not printed:
                continue
            name = " ".join(filter(None, (BRAND, product, size, column["variant"])))
            if printed == _ASK:
                skipped.append(f"page {page}: {name}: {_ASK}")
                continue
            amount = parse_grouped_amount(printed)
            if amount is None:
                raise SupplierPdfError(f"APAFIX page {page}: {name}: price {printed!r} unreadable")
            out.append({"name": name, "code": code, "price": amount, "page": page,
                        "carton": carton if carton.isdigit() else None,
                        "variant": column["variant"]})
        return out

    def _item(self, row: dict) -> SupplierPriceItem:
        return SupplierPriceItem(
            supplier_id=self.supplier_key,
            supplier_code=row["code"],
            supplier_name=row["name"],
            price=row["price"],
            raw_values={
                "currency": PIONEERS_SALE_CURRENCY,
                "price_basis": PRICE_BASIS_PRINTED,
                "tax": "not_stated",
                "page": row["page"],
                "carton_count": row["carton"],
                "price_column": row["variant"],
            },
        )
