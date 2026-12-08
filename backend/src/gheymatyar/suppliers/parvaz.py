"""Parvaz (پرواز) gas valve price list: one table over two pages.

Columns: ردیف، شرح، سایز، تعداد در کارتن، قیمت به ریال. pdfplumber keeps
each row in its cells; the Persian description is character-reversed and
digits are Arabic-Indic. Prices use «/» between thousands (11/750/000 =
11,750,000 Rial) and are used as printed: never converted, never multiplied
by the carton count, and no VAT is added.

The description keeps every distinguishing word (سبک، مغزی‌دار، سوپرپایپی،
کوپلی‌دار، مولر، مینی، مگنتی، …) and the size goes after it, so one
description in several sizes stays several products.

The list prints no brand name or logo text. Detection can only suggest it
from the table layout at LOW confidence; the user must confirm Parvaz.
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
from gheymatyar.suppliers.textutil import parse_grouped_amount, polish_persian

BRAND = "پرواز"
#: Header words (spaces removed) → column key.
_HEADER = (("price", "قیمت"), ("carton", "تعداددر"), ("size", "سایز"),
           ("name", "شرح"), ("row", "ردیف"))
# «قطع ووصل» is printed on some rows and «قطع و وصل» on others.
_SPELLING = ((re.compile(r"\bووصل\b"), "و وصل"),)


def _plain(cell: str | None) -> str:
    return re.sub(r"\s", "", polish_persian(fix_reversed_persian(cell or "")))


def _description(cell: str | None) -> str | None:
    text = polish_persian(fix_reversed_persian(cell or ""))
    for pattern, replacement in _SPELLING:
        text = pattern.sub(replacement, text)
    return " ".join(text.split()) or None


class ParvazProcessor(BaseSupplierProcessor):
    supplier_key = "parvaz"
    display_name = "پرواز"

    def detection_rules(self) -> DetectionRules:
        # No brand text anywhere in the list: layout only, never HIGH.
        return DetectionRules(
            weak_markers=("شیر خودکار", "شیر شبکه"),
            layout_marker_sets=(
                ("قیمت به ریال", "تعداد در کارتن", "شیر خودکار", "شیر شبکه",
                 "شیر قطع و وصل", "شیر سوئیچی"),
            ),
        )

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        rows: list[dict] = []
        skipped: list[str] = []
        try:
            with pdfplumber.open(source) as pdf:
                for page in pdf.pages:
                    for table in page.find_tables():
                        rows.extend(self._rows(table.extract(), page.page_number, skipped))
        except SupplierPdfError:
            raise
        except Exception as exc:  # noqa: BLE001 - pdfplumber failures
            raise SupplierPdfError(f"could not read Parvaz PDF: {exc}") from exc
        if not rows:
            raise SupplierPdfError("Parvaz list has no priced products")
        names = [row["name"] for row in rows]
        if len(names) != len(set(names)):
            repeated = sorted({n for n in names if names.count(n) > 1})
            raise SupplierPdfError(f"Parvaz list repeats products: {repeated[:3]}")
        items = [self._item(row) for row in rows]
        warnings = [f"skipped {len(skipped)} rows without a clear price"] if skipped else []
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
        header = [_plain(cell) for cell in cells[0]]
        columns = {
            key: next((i for i, text in enumerate(header) if text.startswith(word)), None)
            for key, word in _HEADER
        }
        if any(index is None for index in columns.values()):
            raise SupplierPdfError(f"Parvaz page {page}: table columns not recognized")

        out = []
        for row in cells[1:]:
            def cell(key: str) -> str:
                return normalize_digits((row[columns[key]] or "").strip())

            where = f"page {page} row {cell('row') or '-'}"
            name = _description(row[columns["name"]])
            size = inch_part(cell("size"))
            if name is None or size is None:
                raise SupplierPdfError(f"Parvaz {where}: description or size unreadable")
            amount = parse_grouped_amount(cell("price").replace("/", ","))
            if amount is None:
                skipped.append(f"{where}: price {cell('price')!r}")
                continue
            out.append({
                "name": f'{BRAND} {name} سایز {size}"', "price": amount, "page": page,
                "row": cell("row"), "carton": cell("carton") or None,
            })
        return out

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
            },
        )
