"""SitCO (سیتکو) SCH40 welded fittings: one page, two side-by-side matrices.

Each half has four columns: «SCH40 / رده چهل» (the product family, one
merged cell per family), «تعداد در کارتن», «SIZE», «PRICE/﷼». Families are
stacked down each half with an empty or grey row between them: tees then
reducers on the left; 90° elbows, 45° elbows, caps and more tees on the
right. pdfplumber writes a merged family cell's text into one of its rows,
so each half is cut into blocks at the empty rows and every block must
hold exactly one family label.

Prices are Rial as printed: never converted and never multiplied by the
carton count. Zero, blank and «تماس بگیرید» prices are skipped.

The SitCO name is only in the logo image. Detection can only suggest the
list from its table layout at LOW confidence; the user must confirm SitCO.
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
from gheymatyar.suppliers.fitting_sizes import size_groups, size_text
from gheymatyar.suppliers.textutil import contains_arabic, parse_grouped_amount, polish_persian

BRAND = "سیتکو"
GRADE = "رده 40"
#: Family labels as printed (after reading order) → product words.
FAMILIES = {
    "سه راه": "سه راه جوشی",
    "تبدیل جوشی": "تبدیل جوشی",
    "زانو 90 درجه": "زانو 90 درجه جوشی",
    "زانو 45 درجه": "زانو 45 درجه جوشی",
    "کپ": "کپ جوشی",
}


def _text(cell: str | None) -> str:
    return normalize_digits((cell or "").replace("\n", " ").strip())


def _family(cell: str | None) -> str | None:
    """A family label cell, or None when the cell holds no Persian text."""
    if not cell or not contains_arabic(cell) or "SCH40" in cell:
        return None
    text = polish_persian(fix_reversed_persian(cell))
    text = re.sub(r"([؀-ۿ])(\d)", r"\1 \2", text)
    text = " ".join(text.split())
    if text == "رده 40":  # second header row
        return None
    if text not in FAMILIES:
        raise SupplierPdfError(f"SitCO: unknown product family {text!r}")
    return text


class SitcoProcessor(BaseSupplierProcessor):
    supplier_key = "sitco"
    display_name = "سیتکو"

    def detection_rules(self) -> DetectionRules:
        # Title «لیست اتصالات جوشی رده چهل»; the brand is only in the logo.
        return DetectionRules(
            weak_markers=("SCH40", "تبدیل جوشی"),
            layout_marker_sets=(
                ("PRICE/﷼", "SCH40 / رده چهل", "تبدیل جوشی", "زانو", "سه راه"),
            ),
        )

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        try:
            with pdfplumber.open(source) as pdf:
                tables = [(page.page_number, table.extract())
                          for page in pdf.pages for table in page.find_tables()]
        except Exception as exc:  # noqa: BLE001 - pdfplumber failures
            raise SupplierPdfError(f"could not read SitCO PDF: {exc}") from exc
        rows: list[dict] = []
        skipped: list[str] = []
        for page, cells in tables:
            rows.extend(self._rows(cells, page, skipped))
        if not rows:
            raise SupplierPdfError("SitCO list has no priced products")
        names = [row["name"] for row in rows]
        if len(names) != len(set(names)):
            repeated = sorted({n for n in names if names.count(n) > 1})
            raise SupplierPdfError(f"SitCO list repeats products: {repeated[:3]}")
        items = [self._item(row) for row in rows]
        warnings = [f"skipped {len(skipped)} sizes without a price"] if skipped else []
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings + skipped[:20],
            source_metadata={"source": "pdf", "file": source.name, "item_count": len(items)},
        )

    def _rows(self, cells: list[list[str | None]], page: int, skipped: list[str]) -> list[dict]:
        if not cells:
            return []
        header = [_text(cell) for cell in cells[0]]
        sizes = [i for i, text in enumerate(header) if text == "SIZE"]
        halves = []
        for size_at in sizes:
            family_at, carton_at, price_at = size_at - 2, size_at - 1, size_at + 1
            if (family_at < 0 or price_at >= len(header)
                    or "SCH40" not in header[family_at]
                    or not header[price_at].startswith("PRICE")):
                raise SupplierPdfError(f"SitCO page {page}: table columns not recognized")
            halves.append((family_at, carton_at, size_at, price_at))
        if not halves:
            raise SupplierPdfError(f"SitCO page {page}: table columns not recognized")

        out: list[dict] = []
        for half, columns in enumerate(halves, start=1):
            for block in self._blocks(cells[1:], columns):
                labels = {f for f in (_family(row[columns[0]]) for row in block) if f}
                if len(labels) != 1:
                    first = _text(block[0][columns[2]])
                    raise SupplierPdfError(
                        f"SitCO page {page}: block starting at {first!r} has "
                        f"{len(labels)} family labels"
                    )
                family = FAMILIES[labels.pop()]
                for row in block:
                    out.extend(self._priced(row, columns, family, page, half, skipped))
        return out

    @staticmethod
    def _blocks(rows: list[list[str | None]], columns: tuple[int, int, int, int]):
        """Runs of rows with a size, cut at empty rows."""
        block: list[list[str | None]] = []
        for row in rows:
            empty = not any(_text(row[i]) for i in columns[1:])
            if empty:
                if block:
                    yield block
                block = []
                continue
            block.append(row)
        if block:
            yield block

    @staticmethod
    def _priced(row, columns, family: str, page: int, half: int, skipped: list[str]):
        _family_at, carton_at, size_at, price_at = columns
        printed_size = _text(row[size_at])
        size = size_groups(printed_size.replace("''", '"'))
        if not size:
            raise SupplierPdfError(f"SitCO page {page}: {family} size {printed_size!r} unreadable")
        name = f"{BRAND} {family} {GRADE} سایز {size_text(size)}"
        printed = _text(row[price_at])
        amount = parse_grouped_amount(printed)
        if amount is None:
            shown = polish_persian(fix_reversed_persian(printed)) or "blank"
            skipped.append(f"{name}: price {shown!r}")
            return []
        carton = _text(row[carton_at])
        return [{"name": name, "price": amount, "page": page, "half": half,
                 "carton": carton if carton.isdigit() else None}]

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
                "column_block": "right" if row["half"] == 2 else "left",
                "carton_count": row["carton"],
            },
        )
