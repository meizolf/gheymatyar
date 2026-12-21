"""Perfect Faucets (شیرآلات پرفکت) consumer price list, 23 pages.

Page 1 is a cover. The rest are tables, read by ``perfect_layout``:

* model matrices (pages 2–8): a model in a merged cell, a row per product
  type (ظرفشویی, دوش, توالت, روشویی, روشویی بلند) and a column per finish;
* cards (pages 9–14): a title bar over finish columns and one price row;
* hoses, pot fillers, built-in valves and their trims (pages 12–21);
* the classic range (pages 22–23), where page 23 turns the matrix around:
  rows are model and finish, columns are product types.

One product is made per finish. A heading such as «استیل مات | شیری | مشکی»
prices three finishes the same; «طلا براق - مات» is gold gloss and gold
matte. The «جمع ست» total is never a product. Where a model's four set parts
are printed with their total, the parts must add up to it; when they do not
(a misprint), the whole set is skipped. Malformed prices, cells with no
column heading, and names printed twice with different prices are skipped
with reasons.

The list prints no currency word; the owner confirmed its prices are
Rial. They are used as printed: nothing is converted.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf

from gheymatyar.domain.sale_policy import PIONEERS_SALE_CURRENCY, PRICE_BASIS_PRINTED
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_product_name
from gheymatyar.suppliers import perfect_layout
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError

BRAND = "شیرآلات پرفکت"
SET_TOTAL = "جمع ست"
SET_PARTS = ("ظرفشویی", "دوش", "توالت", "روشویی")
TYPES = (*SET_PARTS, "روشویی بلند", SET_TOTAL)
PRICE_HEADING = "قیمت"
#: «گروه …» headings as printed → words before and after the rest of the name.
GROUPS = {
    "محصولات CLASSIC) کلاسیک (": ("کلاسیک", ""),
    "ظرفشویی شاوری": ("ظرفشویی", ""),
    "ظرفشویی دومنظوره | شاوری دومنظوره": ("ظرفشویی", ""),
    "ظرفشویی های دومنظوره": ("ظرفشویی", ""),
    "ظرفشویی | روشویی اهرمی 360 درجه": ("", ""),
    "شیرآلات چشمی": ("", ""),
    "شلنگ ها ریزبافت | سوپر لوکس": ("شلنگ", ""),
    "قابلمه پرکن": ("شیر قابلمه پرکن", ""),
    "شیرمرکزی توکار ویکو": ("", "ویکو"),
    "شیرمرکزی توکار فونیکس": ("", "فونیکس"),
    "شیرمرکزی توکار مدل های ریوانو | پریمیوم": ("", "توکار"),
    "ملزومات توکار ویکو": ("", "توکار"),
    "ملزومات توکار فونیکس": ("", "توکار"),
    "ملزومات توکار مدل های ریوانو | پریمیوم": ("", "توکار"),
}
_FINISH_WORDS = ("کروم", "استیل", "مات", "شیری", "مشکی", "گرافیت", "نسکافه", "تیتانیوم",
                 "طلا", "طلایی", "براق", "سفید")


def is_finish(text: str) -> bool:
    words = [w for w in re.split(r"[|/\-\s]+", text.replace("طلابراق", "طلا براق")) if w]
    return bool(words) and all(w == "ای" or w.startswith(_FINISH_WORDS) for w in words)


def finishes(text: str) -> list[str]:
    """«استیل مات | شیری» → each finish; «طلا براق - مات» → طلا براق, طلا مات.

    Combinations such as «طلا / سفید» are one finish.
    """
    out = []
    for part in text.split("|"):
        part = " ".join(part.replace("طلابراق", "طلا براق").split())
        part = re.sub(r"\s*/\s*", "/", part)
        pair = re.fullmatch(r"(طلا|طلایی) ?(براق)? ?- ?مات", part)
        if pair:
            out += [f"{pair[1]} براق" if pair[2] else pair[1], f"{pair[1]} مات"]
        elif part:
            out.append(part)
    return out


def clean(text: str) -> str:
    """Brackets dropped, «a | b» as «a/b», a word repeated next to itself once."""
    text = re.sub(r"\s*\|\s*", "/", re.sub(r"[()]", " ", text))
    words: list[str] = []
    for word in text.split():
        if not words or words[-1] != word:
            words.append(word)
    return " ".join(words)


def _amount(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def products(ctxs: list[tuple[int, perfect_layout.Context]]) -> tuple[list[dict], list[str]]:
    """One record per price and finish, plus reasons for cells left out."""
    found: list[dict] = []
    skipped: list[str] = []
    for page, ctx in ctxs:
        cell = ctx.cell
        where = f"page {page} {cell.text}"
        if cell.kind == "dash":
            continue  # not sold in this finish
        if ctx.heading is None:
            skipped.append(f"{where}: price has no column heading")
            continue
        labels = [t for lines in ctx.labels for t in lines]
        finish_texts = [t for t in [ctx.heading, *labels] if is_finish(t)]
        kinds = [t for t in [ctx.heading, *labels] if t in TYPES]
        if is_finish(ctx.heading) and len(finish_texts) > 1:
            skipped.append(f"{where}: finish given by both row and column")
            continue
        if len(kinds) > 1:
            skipped.append(f"{where}: two product types")
            continue
        kind = kinds[0] if kinds else ""
        others = [" ".join(t for t in lines if not is_finish(t) and t not in TYPES) for lines in ctx.labels]
        before, after = [], []
        for heading in ctx.groups:
            text = heading.removeprefix(perfect_layout.GROUP)
            b, a = GROUPS.get(text, (text, ""))
            before.append(b)
            after.append(a)
        if ctx.titles:  # a titled table: the row label narrows the title
            base = [*before, *ctx.titles, *after, *others, kind]
        else:  # a model matrix: type, then model
            base = [*before, kind, *others, *after]
        if not is_finish(ctx.heading) and ctx.heading not in TYPES and ctx.heading != PRICE_HEADING:
            base.append(ctx.heading)
        record = {"page": page, "price_text": cell.text, "valid": cell.kind == "price", "kind": kind,
                  "set_key": clean(" ".join(t for t in base if t != kind))}
        for finish in [f for t in finish_texts for f in finishes(t)] or [""]:
            found.append({**record, "finish": finish, "name": clean(" ".join([BRAND, *base, finish]))})
    return found, skipped


def finalize(found: list[dict], skipped: list[str]) -> tuple[list[dict], list[str]]:
    """Drop set totals, check them against their parts, skip unsafe prices."""
    skipped = list(skipped)
    sets: dict[tuple, dict[str, list[dict]]] = {}
    for r in found:
        if r["kind"] in (*SET_PARTS, SET_TOTAL):
            sets.setdefault((r["page"], r["set_key"], r["finish"]), {}).setdefault(r["kind"], []).append(r)
    misprinted = set()
    for key, kinds in sets.items():
        if any(len(rs) != 1 for rs in kinds.values()) or set(kinds) != {*SET_PARTS, SET_TOTAL}:
            continue
        if not all(rs[0]["valid"] for rs in kinds.values()):
            continue
        parts = sum(_amount(kinds[k][0]["price_text"]) for k in SET_PARTS)
        if parts != _amount(kinds[SET_TOTAL][0]["price_text"]):
            misprinted.add(key)
    by_name: dict[str, list[dict]] = {}
    for r in found:
        where = f"page {r['page']} {r['name']} {r['price_text']}"
        if r["kind"] == SET_TOTAL:
            continue
        if not r["valid"]:
            skipped.append(f"{where}: malformed price")
        elif r["kind"] in SET_PARTS and (r["page"], r["set_key"], r["finish"]) in misprinted:
            skipped.append(f"{where}: set parts do not add up to the printed set total")
        else:
            by_name.setdefault(r["name"], []).append(r)
    out = []
    for name, rs in by_name.items():
        prices = sorted({r["price_text"] for r in rs})
        if len(prices) > 1:
            skipped.append(f"{name}: printed with different prices {', '.join(prices)}")
        else:
            out.append(rs[0])
    return out, skipped


class PerfectProcessor(BaseSupplierProcessor):
    supplier_key = "perfect_faucets"
    display_name = "شیرآلات پرفکت"

    def detection_rules(self) -> DetectionRules:
        # The brand is only in the vector logo. These strings are the raw text
        # layer (presentation forms) and were chosen from what every edition
        # prints whatever its month or tables: «سال ضمانت» (the rest of that
        # line changes), «لیست مصرف کننده», the made-to-order finishes
        # «نسکافه ای» and «گرافیت», and any one of the brand's own models
        # «ویکو», «الیت», «فونیکس».
        shared = ("ﺳﺎل ﺿﻤﺎﻧﺖ", "ﻟﯿﺴﺖ ﻣﺼﺮف ﮐﻨﻨﺪه", "ﻧﺴﮑﺎﻓﻪ ای", "ﮔﺮاﻓﯿﺖ")
        return DetectionRules(
            layout_marker_sets=tuple((*shared, model) for model in ("وﯾﮑﻮ", "اﻟﯿﺖ", "ﻓﻮﻧﯿﮑﺲ")),
        )

    def normalize_supplier_name(self, name: str) -> str:
        return normalize_product_name(name)

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        try:
            with pymupdf.open(source) as doc:
                ctxs = [(number, ctx) for number in range(2, len(doc) + 1)
                        for ctx in perfect_layout.contexts(doc[number - 1])]
        except Exception as exc:  # noqa: BLE001 - PyMuPDF failures
            raise SupplierPdfError(f"could not read Perfect Faucets PDF: {exc}") from exc
        found, skipped = finalize(*products(ctxs))
        if not found:
            raise SupplierPdfError("Perfect Faucets list has no readable prices")
        items = [self._item(r) for r in found]
        warnings = [f"skipped {len(skipped)} prices that could not be used safely"] if skipped else []
        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings + skipped,
            source_metadata={"source": "pdf", "file": source.name, "item_count": len(items),
                             "prices_found": sum(1 for _, c in ctxs if c.cell.kind != "dash"),
                             "skipped": len(skipped)},
        )

    def _item(self, record: dict) -> SupplierPriceItem:
        return SupplierPriceItem(
            supplier_id=self.supplier_key,
            supplier_code=None,
            supplier_name=record["name"],
            price=_amount(record["price_text"]),
            raw_values={
                "currency": PIONEERS_SALE_CURRENCY,  # confirmed by the owner; not printed
                "price_basis": PRICE_BASIS_PRINTED,
                "page": record["page"],
                "finish": record["finish"],
            },
        )
