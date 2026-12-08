"""Maziran Bast (مازیران بست) pipe clamp and support price list, five pages.

Every page is one table: ردیف، عکس محصول، نوع بست، [سایز مهره]، سایز
(اینچ)، سایز (میلی متر)، تعداد در کارتن، قیمت (ریال). A product type's
name is one merged cell over all its size rows, so it is carried down to
the rows below it. The «سایز مهره» column exists only on page 1: the eco
clamp has one row per nut (8 and 8/10); they are two products, named
«مهره M8» and «مهره M8/M10». Where a merged name cell covers the inch or
millimetre columns (threaded rod, nut, anchor bolt, profiles), the name is
taken from that cell and an 8 or 10 left in the millimetre column is the
thread size (M8, M10).

Prices are Rial as printed: never converted, never multiplied by the
carton count or a length. «طبق سفارش» and blank prices are skipped.
"""

from __future__ import annotations

import re
from pathlib import Path

import pdfplumber

from gheymatyar.domain.sale_policy import PIONEERS_SALE_CURRENCY, PRICE_BASIS_PRINTED
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_digits
from gheymatyar.suppliers.azin_pipe import fix_reversed_persian
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.fitting_sizes import inch_part
from gheymatyar.suppliers.textutil import contains_arabic, parse_grouped_amount, polish_persian

BRAND = "مازیران"
#: Header words (spaces removed) → column key. «nut» is optional.
_HEADER = (("price", "قیمت"), ("carton", "تعداددر"), ("mm", "سایزمیلی"),
           ("inch", "سایزاینچ"), ("nut", "سایزمهره"), ("type", "نوعبست"),
           ("row", "ردیف"))
_REQUIRED = ("price", "carton", "mm", "type", "row")
_NUT = re.compile(r"^(8|10)(?:/(10))?$")
_MM = re.compile(r"^\d+(?:-\d+)?$")
_CODE = re.compile(r"[A-Z]{1,4}")
_EMPTY_BRACKETS = re.compile(r"\(\s*\)")
_MIRROR = str.maketrans("()", ")(")
_NUMBER_OR_TEXT = re.compile(r"\d+(?:[./]\d+)?|\D+")
#: Price or carton cell values that are not product labels.
_NOT_LABELS = {"طبق سفارش"}
# Inch size → millimetre size the list prints for it; a row that disagrees
# is kept as printed and reported.
_INCH_MM = {"1/2": "16-20", "3/4": "25", "1": "32", "1 1/4": "40", "1 1/2": "50",
            "2": "63", "2 1/2": "75", "3": "90", "4": "110", "5": "125", "6": "160",
            "8": "200", "10": "250"}


def _plain(cell: str | None) -> str:
    return re.sub(r"\s", "", polish_persian(fix_reversed_persian(cell or "")))


def _logical(line: str) -> str:
    """One visual-order cell line in reading order.

    Token order and Persian letters are reversed, numbers inside a token are
    kept, and brackets are mirrored back. (The shared helper moves leading
    brackets to the end, which breaks «( گلابی )».)
    """
    tokens = []
    for token in reversed(line.split()):
        if contains_arabic(token):
            parts = _NUMBER_OR_TEXT.findall(token)
            token = "".join(p if p[0].isdigit() else p[::-1] for p in reversed(parts))
        tokens.append(token.translate(_MIRROR))
    return " ".join(tokens)


def _persian(cell: str | None) -> str | None:
    """A Persian label cell in reading order, or None.

    Latin model codes sit on their own line in the cell («MBR», «T», «U»),
    and a printed «( )» means the code goes inside brackets: «بست روکشدار
    رگلاژی (MBR)». Otherwise a code follows «سوپرفیکس», or ends the name.
    """
    if not cell or not contains_arabic(cell):
        return None
    # «لا» ligatures; the cell is reversed below, so write them reversed.
    raw = cell.replace("ﻻ", "ال").replace("ﻼ", "ال")
    bracketed = bool(_EMPTY_BRACKETS.search(raw))
    raw = _EMPTY_BRACKETS.sub(" ", raw)
    lines = [line.strip() for line in raw.split("\n") if line.strip()]
    codes = [line for line in lines if _CODE.fullmatch(line)]
    text = " ".join(_logical(line) for line in lines if line not in codes)
    text = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", text))
    text = " ".join(polish_persian(text).replace(":", " ").split())
    for code in codes:
        if bracketed:
            text = f"{text} ({code})"
        elif "سوپرفیکس " in text:
            text = text.replace("سوپرفیکس ", f"سوپرفیکس {code} ", 1)
        else:
            text = f"{text} {code}"
    if not text or text in _NOT_LABELS:
        return None
    return text


def _nut(cell: str) -> str | None:
    match = _NUT.match(cell)
    if not match:
        return None
    return f"M{match.group(1)}/M{match.group(2)}" if match.group(2) else f"M{match.group(1)}"


class MaziranBastProcessor(BaseSupplierProcessor):
    supplier_key = "maziran_bast"
    display_name = "مازیران بست"

    def detection_rules(self) -> DetectionRules:
        # Title «لیست قیمت مازیران بست» (Arabic «ي» in the text layer).
        return DetectionRules(
            strong_markers=("مازیران بست", "مازيران بست", "مازیران", "مازيران"),
            weak_markers=("بست روكشدار", "بست رگﻼژي", "سوپرفيكس"),
        )

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        rows: list[dict] = []
        skipped: list[str] = []
        warnings: list[str] = []
        try:
            with pdfplumber.open(source) as pdf:
                for page in pdf.pages:
                    for table in page.find_tables():
                        rows.extend(self._rows(table.extract(), page.page_number,
                                               skipped, warnings))
        except SupplierPdfError:
            raise
        except Exception as exc:  # noqa: BLE001 - pdfplumber failures
            raise SupplierPdfError(f"could not read Maziran Bast PDF: {exc}") from exc
        if not rows:
            raise SupplierPdfError("Maziran Bast list has no priced products")
        names = [row["name"] for row in rows]
        if len(names) != len(set(names)):
            repeated = sorted({n for n in names if names.count(n) > 1})
            raise SupplierPdfError(f"Maziran Bast list repeats products: {repeated[:3]}")
        items = [self._item(row) for row in rows]
        if skipped:
            warnings.insert(0, f"skipped {len(skipped)} rows without a price")
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings + skipped[:20],
            source_metadata={"source": "pdf", "file": source.name, "item_count": len(items)},
        )

    def _rows(self, cells: list[list[str | None]], page: int,
              skipped: list[str], warnings: list[str]) -> list[dict]:
        header_at = next((i for i, row in enumerate(cells)
                          if any(_plain(c).startswith("نوعبست") for c in row)), None)
        if header_at is None:
            raise SupplierPdfError(f"Maziran Bast page {page}: table header not found")
        header = [_plain(cell) for cell in cells[header_at]]
        columns = {
            key: next((i for i, text in enumerate(header) if text.startswith(word)), None)
            for key, word in _HEADER
        }
        if any(columns[key] is None for key in _REQUIRED):
            raise SupplierPdfError(f"Maziran Bast page {page}: table columns not recognized")
        type_at, row_at = columns["type"], columns["row"]

        out: list[dict] = []
        label: str | None = None
        group: str | None = None
        for row in cells[header_at + 1:]:
            def cell(key: str) -> str:
                index = columns[key]
                return normalize_digits((row[index] or "").strip()) if index is not None else ""

            if row[row_at]:
                group = normalize_digits(row[row_at].strip())
            # A merged name cell starts in its leftmost column: look from the
            # type column towards the price column for the first label. The
            # columns it spans hold no size of their own.
            found = next((i for i in range(type_at, 0, -1) if _persian(row[i])), None)
            if found is not None:
                label = _persian(row[found])
            if label is None or group is None:
                raise SupplierPdfError(f"Maziran Bast page {page}: row before a product name")
            where = f"page {page} row {group}"

            def free(key: str) -> str:
                index = columns[key]
                covered = index is None or (found is not None and found <= index)
                return "" if covered else cell(key)

            descriptor = _persian(row[columns["mm"]]) if free("mm") else None
            mm = "" if descriptor else free("mm")
            inch = inch_part(free("inch")) if free("inch") else None
            nut = _nut(free("nut")) if free("nut") else None
            if mm and not _MM.match(mm):
                raise SupplierPdfError(f"Maziran Bast {where}: size {mm!r} unreadable")
            if free("inch") and inch is None:
                raise SupplierPdfError(f"Maziran Bast {where}: inch size {free('inch')!r} unreadable")
            if free("nut") and nut is None:
                raise SupplierPdfError(f"Maziran Bast {where}: nut size {free('nut')!r} unreadable")
            if inch and mm and _INCH_MM.get(inch) != mm:
                warnings.append(f"{where}: printed {inch}\" with {mm} mm; kept as printed")

            name = self._name(label, inch=inch, mm=mm, nut=nut, descriptor=descriptor)
            amount = parse_grouped_amount(cell("price"))
            if amount is None:
                printed = _logical(cell("price"))
                skipped.append(f"{where}: {name}: price {printed!r}")
                continue
            out.append({"name": name, "price": amount, "page": page, "row": group,
                        "carton": free("carton") if free("carton").isdigit() else None,
                        "nut": nut})
        return out

    @staticmethod
    def _name(label: str, *, inch: str | None, mm: str, nut: str | None,
              descriptor: str | None) -> str:
        parts = [BRAND, label]
        if descriptor:
            parts.append(descriptor)
        if inch and mm:
            parts.append(f'سایز {inch}" ({mm} میلی متر)')
        elif inch:
            parts.append(f'سایز {inch}"')
        elif mm in {"8", "10"}:
            # Threaded rod, nut, anchor bolt, washer: the thread size.
            if f"{mm}×" not in label:
                parts.append(f"M{mm}")
        elif mm:
            parts.append(f"سایز {mm} میلی متر")
        if nut:
            parts.append(f"مهره {nut}")
        return " ".join(parts)

    def _item(self, row: dict) -> SupplierPriceItem:
        return SupplierPriceItem(
            supplier_id=self.supplier_key,
            supplier_name=row["name"],
            price=row["price"],
            raw_values={
                "currency": PIONEERS_SALE_CURRENCY,
                "price_basis": PRICE_BASIS_PRINTED,
                "tax": "not_stated",
                "page": row["page"],
                "source_row_number": row["row"],
                "carton_count": row["carton"],
                "nut_size": row["nut"],
            },
        )
