"""Mahak (محک) flush tank, siphon, and spare-part price list, 19 pages.

A Word export (the 1405 Aban «MCPL0508» list). Every table has the
columns ردیف، نام محصول، کد محصول، تعداد در کارتن، قیمت/بها (تومان), and some
add a rotated family label down the right edge («سیفون فانتزی گرد»،
«کفشوی پلیمری»، «پمپ تخلیه», …) that covers a group of rows. Pages
without that label take the family from the page heading («فهرست بهای
سیفون‌های معمولی محک» → «سیفون معمولی»); the spare-parts list has none.

The text layer is unreliable as text: spaces fall inside words, kashida
stretch the letters, and the «لا» ligature is stored as «ال». Cell text is
therefore rebuilt from glyph positions (see :func:`_line_text`): glyphs
right to left, a word break wherever there is a visible gap, kashida
dropped, and digits and Latin letters kept left to right inside a word.

Several products share a printed name and differ only by code («شیر شناور
ورودی از کنار» 810 and 811), so every name ends with its code. A «*» on a
name or code refers to a page footnote; it is dropped and recorded.

Prices are printed in Toman (the header says so on every page that has
one). The item keeps the printed Toman amount; :meth:`calculate_final_sale_price`
converts it to Rial once (× 10). Carton counts are never multiplied in, and
a «-» price is skipped.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pdfplumber
import pymupdf

from gheymatyar.domain.sale_policy import (
    PIONEERS_SALE_CURRENCY,
    PRICE_BASIS_PRINTED,
    TOMAN_TO_RIAL,
)
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_digits
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.textutil import parse_grouped_amount, polish_persian

BRAND = "محک"
_LETTER = re.compile(r"[ء-غف-يپچژکگیۀ-ۓ]")
# Glyphs that take their place from the right-to-left text around them.
_RTL_MARKS = frozenset("()،؛")
_CODE = re.compile(r"^[0-9]+(?:-[0-9]+)?(?: [0-9A-Z]{1,3})?$")
#: Heading families that are not a product type.
_NO_FAMILY = {"لوازم یدکی"}
_GAP = 0.2  # a word gap, as a share of the font size
# Visual order puts a unit before its number and a model letter before its
# number («cm 120», «L 850»); they read «120 cm» and «850 L».
_UNIT_FIRST = re.compile(r"\b(cm|mm) ([0-9][0-9.×]*)")
_LETTER_FIRST = re.compile(r"\b([A-Z]{1,3}) ([0-9]{3})\b")
#: Misprints in the list, fixed so equal products get equal names.
_SPELLING = (("اس تیل", "استیل"),)


def _glyphs(page: pymupdf.Page) -> list[tuple[str, tuple[float, float, float, float], float]]:
    """Every non-space glyph on the page with its box and font size.

    Kashida are kept here (they fill the space between letters, so they
    matter for word gaps) and dropped when words are built.

    The «لا» ligature is stored as a zero-width «ا» on the lam's left edge
    followed by the lam; it is folded into one «لا» glyph with the lam's box.
    """
    out = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            if line["dir"] != (1.0, 0.0):
                continue  # rotated family labels are read on their own
            for span in line["spans"]:
                chars = span["chars"]
                for i, char in enumerate(chars):
                    c, box = char["c"], char["bbox"]
                    if not c.strip():
                        continue
                    if c == "ا" and box[2] - box[0] < 0.01:
                        continue  # folded into the lam below
                    if c == "ل" and i and chars[i - 1]["c"] == "ا" and (
                        chars[i - 1]["bbox"][2] - chars[i - 1]["bbox"][0] < 0.01
                    ):
                        c = "لا"
                    out.append((c, box, span["size"]))
    return out


def _word(glyphs: list) -> str:
    """One word from glyphs ordered right to left."""
    glyphs = [g for g in glyphs if g[0] != "ـ"]
    text = "".join(g[0] for g in glyphs)
    if _LETTER.search(text):
        return text
    # Digits and Latin read left to right; brackets and «،» keep their
    # right-to-left place around them.
    parts: list[str] = []
    run: list[str] = []
    for g in glyphs:
        if g[0] in _RTL_MARKS:
            parts.append("".join(reversed(run)))
            run = []
            parts.append(g[0])
        else:
            run.append(g[0])
    parts.append("".join(reversed(run)))
    return "".join(parts)


def _line_text(glyphs: list) -> str:
    glyphs = sorted(glyphs, key=lambda g: -(g[1][0] + g[1][2]) / 2)
    words: list[list] = []
    for g in glyphs:
        if words and words[-1][-1][1][0] - g[1][2] <= g[2] * _GAP:
            words[-1].append(g)
        else:
            words.append([g])
    texts = [_word(w) for w in words]
    if not any(_LETTER.search(t) for t in texts):
        texts.reverse()  # a code or number line reads left to right
    return " ".join(t for t in texts if t)


def _cell_text(glyphs: list, box: tuple[float, float, float, float]) -> str:
    x0, top, x1, bottom = box
    inside = [g for g in glyphs
              if x0 <= (g[1][0] + g[1][2]) / 2 <= x1 and top <= (g[1][1] + g[1][3]) / 2 <= bottom]
    inside.sort(key=lambda g: (g[1][1] + g[1][3]) / 2)
    lines: list[list] = []
    for g in inside:
        middle = (g[1][1] + g[1][3]) / 2
        if lines and abs((lines[-1][0][1][1] + lines[-1][0][1][3]) / 2 - middle) < g[2] * 0.5:
            lines[-1].append(g)
        else:
            lines.append([g])
    text = " ".join(_line_text(line) for line in lines)
    return " ".join(normalize_digits(text).replace("`", "").split())


def _rotated_text(page: pymupdf.Page, box: tuple[float, float, float, float]) -> str:
    """A rotated family label: its vertical text lines, in reading order.

    Single letters and letter pairs drawn beside a label («ا», «ات») are
    not part of it.
    """
    x0, top, x1, bottom = box
    parts = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            lx0, ltop, lx1, lbottom = line["bbox"]
            if line["dir"] == (1.0, 0.0) or not (
                x0 <= (lx0 + lx1) / 2 <= x1 and top <= (ltop + lbottom) / 2 <= bottom
            ):
                continue
            text = "".join(c["c"] for span in line["spans"] for c in span["chars"])
            text = " ".join(text.replace("ـ", "").split())
            if len(_LETTER.findall(text)) >= 3:
                parts.append(text)
    return polish_persian(" ".join(parts))


def _heading_family(text: str) -> str | None:
    """«فهرست بهای سیفون‌های معمولی محک» → «سیفون معمولی»."""
    words = text.split()
    if words[:2] != ["فهرست", "بهای"]:
        return None
    words = [w for w in words[2:] if w != BRAND]
    family = " ".join(re.sub(r"(?:های|ها)$", "", w) for w in words)
    family = polish_persian(family)
    return None if not family or family in _NO_FAMILY else family


def _with_family(name: str, family: str | None) -> str:
    """Put the family in the name once.

    «پمپ تخلیه» + «پمپ تخلیه فلاش تانک 820» stays as is; «زیرآب معمولی» +
    «زیرآب 4» → «زیرآب معمولی 4»; «زیرآب فانتزی» + «توری فانتزی گرد» stays
    (the label's words are already there); otherwise the family goes first.
    """
    if not family:
        return name
    label, words = family.split(), name.split()
    if words[0] == label[0]:
        missing = [w for w in label[1:] if w not in words]
        return " ".join([words[0], *missing, *words[1:]])
    if all(w in words for w in label[1:]) and len(label) > 1:
        return name
    return f"{family} {name}"


class MahakProcessor(BaseSupplierProcessor):
    supplier_key = "mahak"
    display_name = "محک"

    def detection_rules(self) -> DetectionRules:
        # Page headers print «… محصولات محک …» (kashida in the text layer)
        # and the list number; the website is on the cover.
        return DetectionRules(
            strong_markers=("MCPL0508", "mahak.co", "m a h a k . c o"),
            weak_markers=("فـالش تانک", "سیفون"),
            supporting_markers=("تومان", "تومـان"),
        )

    def calculate_final_sale_price(self, item: SupplierPriceItem) -> Decimal:
        """Printed Toman → Rial, once (× 10). Carton counts are ignored."""
        return item.price * TOMAN_TO_RIAL

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        rows: list[dict] = []
        skipped: list[str] = []
        try:
            with pdfplumber.open(source) as pdf, pymupdf.open(source) as doc:
                state = {"family": None, "toman": False}
                for page in pdf.pages:
                    rows.extend(self._page_rows(page, doc[page.page_number - 1],
                                                state, skipped))
        except SupplierPdfError:
            raise
        except Exception as exc:  # noqa: BLE001 - pdf library failures
            raise SupplierPdfError(f"could not read Mahak PDF: {exc}") from exc
        if not rows:
            raise SupplierPdfError("Mahak list has no priced products")
        names = [row["name"] for row in rows]
        if len(names) != len(set(names)):
            repeated = sorted({n for n in names if names.count(n) > 1})
            raise SupplierPdfError(f"Mahak list repeats products: {repeated[:3]}")
        items = [self._item(row) for row in rows]
        warnings = [f"skipped {len(skipped)} rows without a price"] if skipped else []
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings + skipped[:20],
            source_metadata={
                "source": "pdf", "file": source.name, "item_count": len(items),
                "currency": PIONEERS_SALE_CURRENCY, "original_currency": "toman",
                "pricing_rule": "toman_times_10_to_rial",
            },
        )

    def _page_rows(self, page, mpage: pymupdf.Page, state: dict, skipped: list[str]):
        tables = [t for t in page.find_tables() if t.bbox[2] - t.bbox[0] > 300]
        if not tables:
            return []
        glyphs = _glyphs(mpage)
        number = page.page_number
        heading = _cell_text(glyphs, (0, 60, page.width, tables[0].bbox[1]))
        if heading.startswith("فهرست بهای"):
            state["family"] = _heading_family(heading)
        out = []
        for table in tables:
            side: str | None = None
            for row in table.rows:
                boxes = sorted((c for c in row.cells if c), key=lambda c: c[0])
                texts = [(_cell_text(glyphs, box), box) for box in boxes]
                texts = [(t, box) for t, box in texts if t]
                # A rotated family label sits right of the row-number cell,
                # in the first row it covers (sometimes the header row).
                if texts:
                    edge = max(box[2] for _t, box in texts)
                    for box in boxes:
                        if box[0] >= edge - 1 and box[2] - box[0] > 5:
                            side = _rotated_text(mpage, box) or side
                values = [t for t, _box in texts]
                if any("تومان" in v for v in values):
                    state["toman"] = True
                if any("محصول" in v for v in values) or values in ([], ["(تومان)"]):
                    continue  # header rows
                if len(values) != 5 or not values[4].isdigit():
                    raise SupplierPdfError(f"Mahak page {number}: row not recognized: {values}")
                if not state["toman"]:
                    raise SupplierPdfError(f"Mahak page {number}: price currency not stated")
                price_text, carton, code_text, name_text, row_number = values
                rows_ = self._row(price_text, carton, code_text, name_text, row_number,
                                  family=side or state["family"], page=number,
                                  skipped=skipped)
                out.extend(rows_)
        return out

    def _row(self, price_text, carton, code_text, name_text, row_number, *,
             family, page, skipped):
        footnote = "*" in code_text or "*" in name_text
        code = " ".join(code_text.replace("*", " ").split())
        name = " ".join(name_text.replace("*", " ").split())
        name = re.sub(r"(\d)\s*×\s*(\d)", r"\1×\2", polish_persian(name))
        name = _LETTER_FIRST.sub(r"\2 \1", _UNIT_FIRST.sub(r"\2 \1", name))
        for wrong, right in _SPELLING:
            name = name.replace(wrong, right)
        if not _CODE.match(code):
            raise SupplierPdfError(f"Mahak page {page} row {row_number}: code {code!r} unreadable")
        if not carton.isdigit():
            raise SupplierPdfError(f"Mahak page {page} row {row_number}: carton {carton!r} unreadable")
        full = f"{BRAND} {_with_family(name, family)} کد {code}"
        amount = parse_grouped_amount(price_text)
        if amount is None:
            skipped.append(f"page {page} row {row_number}: {full}: price {price_text!r}")
            return []
        return [{"name": full, "code": code, "price": amount, "price_text": price_text,
                 "page": page, "row": row_number, "carton": carton, "footnote": footnote}]

    def _item(self, row: dict) -> SupplierPriceItem:
        return SupplierPriceItem(
            supplier_id=self.supplier_key,
            supplier_code=row["code"],
            supplier_name=row["name"],
            price=row["price"],  # printed Toman; see calculate_final_sale_price
            raw_values={
                "currency": PIONEERS_SALE_CURRENCY,
                "original_currency": "toman",
                "original_price": str(row["price"]),
                "original_price_text": row["price_text"],
                "price_basis": PRICE_BASIS_PRINTED,
                "tax": "not_stated",
                "page": row["page"],
                "source_row_number": row["row"],
                "carton_count": row["carton"],
                "footnote_marked": row["footnote"],
            },
        )
