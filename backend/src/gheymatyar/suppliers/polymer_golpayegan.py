"""Polymer Golpayegan (پلیمر گلپایگان) PG 234 price list, 22 scanned pages.

Page 1 is a cover. Pages 2–22 are PVC-u pipe and fitting tables: pressure
pipes, conduit, sewage pipes, sewage fittings, PG POOL pipes and fittings,
and the ECCO fittings that page 22 repeats from earlier pages.

The pages are scans converted by Acrobat ClearScan, so the text layer's
Persian is unusable. ``pg_reader`` reads digits from the vector glyph
shapes; this module turns its rows into products:

* A row is anchored on its Latin code («PG 0141 F»). Its product name comes
  from ``pg_catalog``, transcribed from this list and checked by eye. A code
  missing from the catalog is skipped and reported, never guessed.
* The size the catalog expects must be read on the row, so a price is never
  taken from a neighbouring row or from a product the catalog does not
  describe. Sizes printed once in a cell shared by several rows are the
  exception: the catalog marks them and they cannot be checked per row.
* The price is the row's single grouped amount (۱,۲۳۴,۰۰۰). It is used only
  when every character of it was read with confidence, it stands clear of
  any other word, and no printed ink was left in the page image beside or
  inside it. Anything else skips the row with its reason.

Prices are Rial as printed and are never multiplied by carton counts. The
cover says VAT is added to these prices. The final sale price policy (with
or without VAT) is not approved yet, so every product carries a pricing
blocker: it can be matched and reviewed, but not exported.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf
from PIL import Image

from gheymatyar.domain.sale_policy import PIONEERS_SALE_CURRENCY, PRICE_BASIS_PRINTED
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_product_name
from gheymatyar.suppliers import pg_reader
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.pg_catalog import CATALOG

BRAND = "پلیمر گلپایگان"
_PRICE = re.compile(r"^\d{1,3}(?:,\d{3})+$")
CLEAR_GAP = 1.2  # digit heights of blank space around a price
VAT_POLICY_BLOCKER = (
    "the list says VAT is added to these prices; the final Rial sale price "
    "policy for Polymer Golpayegan is not approved, so export is blocked"
)
_VAT_NOTE = re.compile(r"ماليات|مالیات")


def find_price(words: list[pg_reader.Word], height: float, raster: pg_reader.RasterCheck,
               *, top: float, bottom: float) -> tuple[Decimal | None, str]:
    """The row's price, or None and why it is not safe to use."""
    found = [i for i, w in enumerate(words) if _PRICE.match(w.text)]
    if len(found) != 1:
        return None, "no single readable price"
    at = found[0]
    word = words[at]
    if at > 0 and word.x0 - words[at - 1].x1 < CLEAR_GAP * height:
        return None, f"price {word.text} touches other text"
    if at + 1 < len(words) and words[at + 1].x0 - word.x1 < CLEAR_GAP * height:
        return None, f"price {word.text} touches other text"
    z = pg_reader.ZOOM
    box = ((word.x0 - CLEAR_GAP * height) / z, (word.y0 - 0.2 * height) / z,
           (word.x1 + CLEAR_GAP * height) / z, (word.y1 + 0.2 * height) / z)
    if raster.has_ink(box, top=top, bottom=bottom):
        return None, f"price {word.text} is partly left in the scanned image"
    return Decimal(word.text.replace(",", "")), ""


def has_size(words: list[pg_reader.Word], size: str | None) -> bool:
    """The catalog size appears as one word or as up to three adjacent words.

    None is a size printed once for several rows (a merged cell), which no
    single row carries.
    """
    if size is None:
        return True
    texts = [w.text for w in words]
    for start in range(len(texts)):
        for count in (1, 2, 3):
            if "".join(texts[start:start + count]) == size:
                return True
    return False


class PolymerGolpayeganProcessor(BaseSupplierProcessor):
    supplier_key = "polymer_golpayegan"
    display_name = "پلیمر گلپایگان"

    def detection_rules(self) -> DetectionRules:
        # Site, e-mail and the Latin company name are reliable in the text layer.
        return DetectionRules(
            strong_markers=("pgproduct", "Golpayegan"),
            weak_markers=("PG234", "PG 234", "PVC-u Pipes & Fittings"),
        )

    def normalize_supplier_name(self, name: str) -> str:
        return normalize_product_name(name)

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        try:
            rows, tax = self._read(source)
        except SupplierPdfError:
            raise
        except Exception as exc:  # noqa: BLE001 - PyMuPDF / Pillow failures
            raise SupplierPdfError(f"could not read Polymer Golpayegan PDF: {exc}") from exc
        items, skipped = self._products(rows, tax)
        if not items:
            raise SupplierPdfError("Polymer Golpayegan list has no safely readable prices")
        warnings = [f"skipped {len(skipped)} rows that could not be read safely"] if skipped else []
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings + skipped,
            source_metadata={"source": "pdf", "file": source.name, "item_count": len(items),
                             "rows_found": len(rows), "rows_skipped": len(skipped)},
        )

    def _read(self, source: Path) -> tuple[list[dict], str]:
        """Every code row on pages 2+ with the words read left of it."""
        rows: list[dict] = []
        with pymupdf.open(source) as doc:
            tax = "excluded_vat_added" if _VAT_NOTE.search(doc[0].get_text()) else "not_stated"
            text_doc = pg_reader.text_only_document(source)
            try:
                for number in range(2, len(doc) + 1):
                    page = doc[number - 1]
                    codes = pg_reader.page_codes(page)
                    if not codes:
                        continue
                    raster = pg_reader.RasterCheck(doc, page)
                    pix = text_doc[number - 1].get_pixmap(
                        matrix=pymupdf.Matrix(pg_reader.ZOOM, pg_reader.ZOOM),
                        alpha=False, colorspace=pymupdf.csGRAY)
                    image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
                    for code, left, top, bottom in pg_reader.row_bands(codes):
                        parts = pg_reader.segment_row(image, left=left, right=code["x0"],
                                                      top=top, bottom=bottom)
                        words, height = pg_reader.read_row(parts)
                        price, reason = find_price(words, height, raster, top=top, bottom=bottom)
                        rows.append({"page": number, "code": code["code"], "words": words,
                                     "price": price, "reason": reason})
            finally:
                text_doc.close()
        return rows, tax

    def _products(self, rows: list[dict], tax: str) -> tuple[list[SupplierPriceItem], list[str]]:
        skipped: list[tuple[str, str]] = []
        chosen: dict[str, dict] = {}
        conflicts: set[str] = set()
        for row in rows:
            code = row["code"]
            where = f"page {row['page']} {code}"
            entry = CATALOG.get(code)
            if entry is None:
                skipped.append((code, f"{where}: code is not in the product catalog"))
                continue
            name, size = entry
            if not has_size(row["words"], size):
                skipped.append((code, f"{where}: size {size} not read on the row"))
                continue
            if row["price"] is None:
                skipped.append((code, f"{where}: {row['reason']}"))
                continue
            earlier = chosen.get(code)
            if earlier is None:
                chosen[code] = {**row, "name": name}
            elif earlier["price"] != row["price"]:
                conflicts.add(code)  # page 22 repeats ECCO rows; page 6 repeats page 5
        for code in sorted(conflicts):
            skipped.append((code, f"{code}: printed twice with different prices"))
            chosen.pop(code)
        # A code printed twice may be priced from one printing and unreadable
        # on the other; the skip is still reported, with where the price came from.
        notes = [msg if code not in chosen else f"{msg} (priced from page {chosen[code]['page']})"
                 for code, msg in skipped]
        items = [self._item(code, row, tax) for code, row in chosen.items()]
        return items, notes

    def _item(self, code: str, row: dict, tax: str) -> SupplierPriceItem:
        return SupplierPriceItem(
            supplier_id=self.supplier_key,
            supplier_code=code,
            supplier_name=f"{BRAND} {row['name']} کد {code}",
            price=row["price"],
            raw_values={
                "currency": PIONEERS_SALE_CURRENCY,
                "price_basis": PRICE_BASIS_PRINTED,
                "tax": tax,
                "page": row["page"],
                "pricing_blockers": [VAT_POLICY_BLOCKER],
            },
        )
