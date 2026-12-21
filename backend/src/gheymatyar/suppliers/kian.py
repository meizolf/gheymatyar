"""گروه تولیدی صنعتی کیان (Kian Industrial Group) hose price-list processor.

Two editions are supported. Mehr 1405 has 5 pages: priced tables on 1–4 and
construction notes on page 5. Azar 1405 has 4 pages, each with its own notes
under the tables, a new «بیسیک» tier, an aluminium tier for one-inch hoses, and
colours instead of grades on the shower page. The parser does not look for an
edition: columns come from the printed header labels, and rows from the drawn
row boxes relative to the table edges. Packaging and discount notes are not
applied.

Confirmed rule: printed prices are Toman. Pioneers ``نرخ فروش اصلی`` is Rial,
so ``calculate_final_sale_price`` multiplies by 10 with ``Decimal`` exactly
once. Carton quantities and the bulk-order discount are not part of the price.

A row may carry several materials (بیسیک، اکونومی، آلومینیوم، استیل) or two
grades (A و B). Each priced code becomes its own product. A price cell is
missing only when every nonblank token is a dash; that variant is not
invented. A dash or minus sign next to an amount is a blocked cell, not a
positive price. A cell is accepted only when its tokens are one amount,
including an unambiguous decimal. Leftover text blocks export. The product
name is one Persian string: brand, type, connection, size, color, material or
grade, and the construction note printed for that label.

Printed codes are list positions, not product numbers: code 101 is «اکونومی»
in Mehr and «بیسیک» in Azar. Saved decisions therefore follow the product name
to its new code (``codes_are_renumbered``) and are never moved by code.
"""

from __future__ import annotations

import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import pymupdf

from gheymatyar.domain.sale_policy import (
    PIONEERS_SALE_CURRENCY,
    PRICE_BASIS_PRINTED,
    TOMAN_TO_RIAL,
)
from gheymatyar.domain.supplier_item import SupplierPriceItem
from gheymatyar.services.name_normalization import normalize_digits, normalize_product_name
from gheymatyar.suppliers.base import BaseSupplierProcessor, SupplierParseResult
from gheymatyar.suppliers.detection import DetectionRules
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.textutil import parse_grouped_amount, polish_persian

SUPPLIER_KEY = "kian"
SUPPLIER_DISPLAY_NAME = "گروه تولیدی صنعتی کیان"

_CODE_RE = re.compile(r"^\d{3,4}$")
_NUMBER_RE = re.compile(r"^\d{2,3}$")
_PAREN_LINE_RE = re.compile(r"^\([^)]*\)$")
# Hyphen, figure dash, en dash, em dash, and the Unicode minus sign.
_DASH_RE = re.compile(r"^[-‒–—−]+$")
_FRACTION_TOKEN_RE = re.compile(r"^\.\d+$")
_COMMA_DECIMAL_RE = re.compile(r"^(\d{1,3}(?:,\d{3})+)\.(\d+)$")
_PRICE_CELL_BLOCKER = "price cell is not a single amount; automatic export is blocked"

# Mehr states these on page 5, away from the tables. A note printed on the same
# page as the table takes precedence. They belong in the name, not in the price.
_MATERIAL_SPEC = {
    "اکونومی": "بافت آلومینیوم دنباله برنجی اتصالات استیل بدون لیبل و کارتن",
    "آلومینیوم": "بافت آلومینیوم قطعات برنجی با لیبل و کارتن",
    "استیل": "بافت استیل قطعات برنجی با لیبل و کارتن",
}
# The text layer writes قلاب as قالب and نری as نرک, the same glyph mix-up as طلا/طال.
_GRADE_SPEC = {
    "A": "تمامی قطعات برنجی زره کروم دوسربوش بلند دسته آسان شور قلاب گرد",
    "B": "کونیک زینک زره پولیش مهره استیل نری برنجی دوسربوش کوتاه قلاب ساده",
}
_LINE_Y_TOLERANCE = 7.0
_BLOCK_GAP = 4.0
_MATERIALS = ("بیسیک", "اکونومی", "آلومینیوم", "استیل")
_DIACRITICS_RE = re.compile(r"[\u064b-\u0652]")

# Product nouns. Connection words such as دوسر مهره are qualifiers, not heads.
_HEAD_ORDER = (
    "آبگرمکن",
    "پکیجی",
    "پیسواری",
    "تکپایه",
    "رابط",
    "تست",
    "توالت",
    "دوش",
    "یکسر",
    "دوسر",
)

# «دوسر مهره پکیجی 3/4» and «پکیجی 3/4 دوسر مهره» are the same product.
_LEADING_CONNECTION_RE = re.compile(
    r"^دوسر مهره (آبگرمکن|پکیجی|پیسواری)((?: \d+/\d+)?)(?=\s|$)"
)
_SHARED_NOTE_RE = re.compile(r"^شلنگ های (?P<types>.+) هر دو سر نرک (?P<part>\S+)$")


class _Variant(NamedTuple):
    """One price column, the code column beside it, and what it stands for."""

    price_role: str
    code_role: str
    material: str | None
    grade: str | None


class _Header(NamedTuple):
    anchors: list[tuple[str, float]]
    variants: list[_Variant]


def _yc(word: tuple) -> float:
    return (word[1] + word[3]) / 2.0


def _xc(word: tuple) -> float:
    return (word[0] + word[2]) / 2.0


def _polish_fragment(text: str) -> str:
    cleaned = polish_persian(text)
    cleaned = re.sub(r"(یکسر|دوسر)(?=مهره|تبدیل)", r"\1 ", cleaned)
    cleaned = re.sub(r"(?<![\u0600-\u06FF])طال(?![\u0600-\u06FF])", "طلا", cleaned)
    cleaned = re.sub(r"\(\s+", "(", cleaned)
    cleaned = re.sub(r"\s+\)", ")", cleaned)
    cleaned = re.sub(r"\s*\*\s*", " * ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _cluster_lines(words: list[tuple]) -> list[str]:
    if not words:
        return []
    ordered = sorted(words, key=lambda word: (_yc(word), -_xc(word)))
    lines: list[list[tuple]] = []
    for word in ordered:
        if lines and abs(_yc(word) - _yc(lines[-1][0])) <= _LINE_Y_TOLERANCE:
            lines[-1].append(word)
        else:
            lines.append([word])
    texts: list[str] = []
    for line in lines:
        tokens = [word[4] for word in sorted(line, key=lambda word: -_xc(word))]
        text = _polish_fragment(" ".join(tokens))
        if text:
            texts.append(text)
    return texts


def _compose_description(lines: list[str]) -> str:
    """Put the product noun first and parenthetical qualifiers last."""
    if not lines:
        return ""
    parens = [line for line in lines if _PAREN_LINE_RE.match(line)]
    body = [line for line in lines if line not in parens]
    if not body:
        return _polish_fragment(" ".join(parens))

    def rank(line: str) -> int:
        for index, marker in enumerate(_HEAD_ORDER):
            if marker in line:
                return index
        return len(_HEAD_ORDER)

    best = min(range(len(body)), key=lambda index: (rank(body[index]), index))
    ordered = [body[best], *[line for index, line in enumerate(body) if index != best]]
    text = _polish_fragment(" ".join([*ordered, *parens]))
    return _LEADING_CONNECTION_RE.sub(r"\1\2 دوسر مهره", text)


def _length_text(words: list[tuple]) -> str | None:
    number: str | None = None
    unit = False
    for word in words:
        token = normalize_digits(word[4])
        if token in {"سانت", "سانتی", "سانتیمتر"}:
            unit = True
        elif _NUMBER_RE.fullmatch(token):
            number = token
    if number and unit:
        return f"{number} سانت"
    return None


class _PriceCell(NamedTuple):
    kind: str
    text: str
    amount: Decimal | None
    blocker: str | None


def _amount_token(token: str) -> str:
    return (
        normalize_digits(token)
        .replace(" ", "")
        .replace("\u066c", ",")
        .replace("\u060c", ",")
        .replace("٬", ",")
        .replace("٫", ".")
        .strip()
    )


def _parse_amount_text(token: str) -> Decimal | None:
    """Parse one complete amount. Grouped integers stay integers.

    A comma is a thousands separator. A dot is a decimal point only when the
    cell is not a thousands-grouped integer such as ``260.800``. Mixed
    ``260,800.5`` is one Decimal. Anything else, including leftover text, is
    not an amount.
    """
    compact = _amount_token(token)
    if not compact or _DASH_RE.fullmatch(compact):
        return None
    if not re.fullmatch(r"[\d.,]+", compact):
        return None
    grouped = parse_grouped_amount(compact)
    if grouped is not None:
        return grouped
    mixed = _COMMA_DECIMAL_RE.fullmatch(compact)
    if mixed:
        amount = Decimal(mixed.group(1).replace(",", "") + "." + mixed.group(2))
        return amount if amount > 0 else None
    if re.fullmatch(r"\d+\.\d+", compact) and not re.fullmatch(
        r"\d{1,3}(?:\.\d{3})+", compact
    ):
        amount = Decimal(compact)
        return amount if amount > 0 else None
    if re.fullmatch(r"\d+", compact):
        amount = Decimal(compact)
        return amount if amount > 0 else None
    return None


def _read_price_cell(words: list[tuple]) -> _PriceCell:
    """Accept a cell only when its tokens are exactly one amount.

    ``260,800`` plus ``.5`` is ``260800.5``. ``260,800`` plus ``#N/A``, or a
    dash or minus sign beside an amount, is blocked. The diagnostic text keeps
    every token. A cell is missing only when every nonblank token is a dash.
    """
    ordered = [
        word[4].strip()
        for word in sorted(words, key=lambda item: (item[0], item[1]))
        if word[4].strip()
    ]
    if not ordered:
        return _PriceCell("absent", "", None, None)
    text = " ".join(ordered)
    if all(_DASH_RE.fullmatch(token) for token in ordered):
        return _PriceCell("dashed", text, None, None)
    amount = _accepted_cell_amount(ordered)
    if amount is not None:
        return _PriceCell("ok", text, amount, None)
    partials = [
        parsed
        for token in ordered
        if (parsed := _parse_amount_text(token)) is not None
    ]
    if len(partials) == 1:
        return _PriceCell("blocked", text, partials[0], f"{_PRICE_CELL_BLOCKER}: {text}")
    return _PriceCell("unreadable", text, None, None)


def _accepted_cell_amount(tokens: list[str]) -> Decimal | None:
    if len(tokens) == 1:
        return _parse_amount_text(tokens[0])
    if len(tokens) == 2 and _FRACTION_TOKEN_RE.fullmatch(_amount_token(tokens[1])):
        return _parse_amount_text(tokens[0] + tokens[1])
    return None


def _codes(words: list[tuple]) -> list[str]:
    found: list[str] = []
    for word in words:
        token = normalize_digits(word[4].strip())
        if _CODE_RE.fullmatch(token):
            found.append(token)
    return found


def _body_rows(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Drawn row boxes: flush with the table's left edge, short of its right one.

    The merged black cell fills the remaining width on the right. Titles,
    column headers and notes span the full table and are not rows.
    """
    boxes = [drawing["rect"] for drawing in page.get_drawings() if drawing.get("rect")]
    if not boxes:
        return []
    # The full-width header gives the table bounds even on a larger sheet.
    table = max(boxes, key=lambda rect: rect.width)
    found = [
        rect
        for rect in boxes
        if 9 <= rect.height <= 40
        and abs(rect.x0 - table.x0) < 3
        and 0.60 * table.width <= rect.width < 0.95 * table.width
    ]
    found.sort(key=lambda rect: (rect.y0, rect.x0))
    rows: list[pymupdf.Rect] = []
    for rect in found:
        if rows and abs(rect.y0 - rows[-1].y0) < 1.5:
            continue
        rows.append(rect)
    return rows


def _blocks(rows: list[pymupdf.Rect]) -> list[list[pymupdf.Rect]]:
    blocks: list[list[pymupdf.Rect]] = []
    current: list[pymupdf.Rect] = []
    for rect in rows:
        if current and rect.y0 - current[-1].y1 > _BLOCK_GAP:
            blocks.append(current)
            current = []
        current.append(rect)
    if current:
        blocks.append(current)
    return blocks


def _line_groups(words: list[tuple]) -> list[list[tuple]]:
    ordered = sorted(words, key=lambda word: (_yc(word), word[0]))
    lines: list[list[tuple]] = []
    for word in ordered:
        if lines and abs(_yc(word) - _yc(lines[-1][0])) <= _LINE_Y_TOLERANCE:
            lines[-1].append(word)
        else:
            lines.append([word])
    return lines


def _read_header(words: list[tuple]) -> _Header | None:
    """Column roles from the printed labels, whatever their number or position.

    Read right to left, every price column follows its own «کد» column.
    """
    if any(parse_grouped_amount(word[4]) is not None for word in words):
        return None
    letters = [word for word in words if word[4].strip() in _GRADE_SPEC]
    anchors: list[tuple[str, float]] = []
    variants: list[_Variant] = []
    code_role: str | None = None
    for word in sorted(words, key=_xc, reverse=True):
        label = _DIACRITICS_RE.sub("", polish_persian(word[4]))
        if label == "کد":
            if code_role is not None:
                return None
            code_role = f"code_{len(variants)}"
            anchors.append((code_role, _xc(word)))
            continue
        plain_role = {"شرح": "description", "اندازه": "size", "رنگ": "color"}.get(label)
        if plain_role is not None:
            anchors.append((plain_role, _xc(word)))
            continue
        material = label if label in _MATERIALS else None
        grade = None
        if label == "گرید" and letters:
            grade = min(letters, key=lambda other: abs(_xc(other) - _xc(word)))[4].strip()
        if material is None and grade is None and label != "قیمت":
            continue
        if code_role is None:
            return None
        price_role = f"price_{len(variants)}"
        anchors.append((price_role, _xc(word)))
        variants.append(_Variant(price_role, code_role, material, grade))
        code_role = None
    roles = [role for role, _ in anchors]
    if (
        not variants
        or code_role is not None
        or "description" not in roles
        or len(set(roles)) != len(roles)
        or not {"size", "color"} & set(roles)
    ):
        return None
    return _Header(anchors, variants)


def _printed_notes(words: list[tuple]) -> dict[str, str]:
    """Construction notes printed on the page, keyed by tier or color label.

    The text layer reverses the لا pair in قلاب and پلاتور.
    """
    notes: dict[str, str] = {}
    shared: list[re.Match[str]] = []
    for line in _line_groups(words):
        ordered = sorted(line, key=lambda word: -_xc(word))
        text = _polish_fragment(" ".join(word[4] for word in ordered))
        text = _DIACRITICS_RE.sub("", text)
        text = text.replace("قالب", "قلاب").replace("پالتور", "پلاتور")
        if (match := _SHARED_NOTE_RE.match(text)) is not None:
            shared.append(match)
            continue
        label, separator, body = text.partition(":")
        if separator and " - " in body:
            body = re.sub(r"\s*-\s+|\s+-\s*", " ", body)
            notes.setdefault(label.strip(), _polish_fragment(body))
    for match in shared:
        # «شلنگ های دوش و رابط دوش پولیش هر دو سر نرک استیل» overrides the
        # نرک part of the پولیش note for the product types it lists.
        color = next(
            (
                label
                for label in sorted(notes, key=len, reverse=True)
                if match["types"].endswith(f" {label}")
            ),
            None,
        )
        if color is None:
            continue
        listed = match["types"].removesuffix(f" {color}")
        fixed = re.sub(
            r"نرک یکسر \S+ \+ یکسر \S+", f"نرک دو سر {match['part']}", notes[color]
        )
        for product in listed.split(" و "):
            notes[f"{product.strip()} {color}"] = fixed
    return notes


def _bands(
    anchors: list[tuple[str, float]], *, cell_right: float
) -> list[tuple[str, float, float]]:
    ordered = sorted(anchors, key=lambda item: item[1])
    edges = [0.0]
    for (_, left), (_, right) in zip(ordered, ordered[1:]):
        edges.append((left + right) / 2.0)
    edges.append(10_000.0)
    bands = [
        (role, edges[index], edges[index + 1]) for index, (role, _) in enumerate(ordered)
    ]
    # Header labels sit in the middle of a column, so the midpoint between
    # اندازه/شرح (or رنگ/شرح) cuts into the right-hand cell. The drawn body
    # ends at the real column boundary.
    if len(bands) >= 2 and bands[-2][1] < cell_right < bands[-1][2]:
        previous = bands[-2]
        last = bands[-1]
        bands[-2] = (previous[0], previous[1], cell_right)
        bands[-1] = (last[0], cell_right, last[2])
    return bands


def _role_at(bands: list[tuple[str, float, float]], word: tuple) -> str | None:
    center = _xc(word)
    for role, left, right in bands:
        if left <= center < right:
            return role
    return None


def _row_index(rows: list[pymupdf.Rect], yc: float) -> int | None:
    best: int | None = None
    best_distance = 10_000.0
    for index, rect in enumerate(rows):
        if rect.y0 - 1.0 <= yc <= rect.y1 + 1.0:
            distance = abs(yc - (rect.y0 + rect.y1) / 2.0)
            if distance < best_distance:
                best = index
                best_distance = distance
    return best


def _descriptive_parts(
    *,
    description: str,
    length: str | None,
    color: str | None,
    one_inch: bool,
) -> list[str]:
    parts: list[str] = []
    if one_inch:
        parts.append("یک اینچ")
    if description:
        parts.append(description)
    if length and "سانت" not in description:
        parts.append(length)
    if color:
        parts.append(color)
    return parts


def _legacy_product_name(
    *,
    description: str,
    length: str | None,
    color: str | None,
    material: str | None,
    grade: str | None,
    one_inch: bool,
) -> str:
    """Name formula used before the brand and construction notes were added."""
    parts = [
        "شیلنگ",
        *_descriptive_parts(
            description=description,
            length=length,
            color=color,
            one_inch=one_inch,
        ),
    ]
    if material:
        parts.append(material)
    if grade:
        parts.append(f"گرید {grade}")
    return _polish_fragment(" ".join(parts))


def _core_name(
    *,
    description: str,
    length: str | None,
    color: str | None,
    material: str | None,
    grade: str | None,
    one_inch: bool,
) -> str:
    """Every distinguishing attribute, before the construction note."""
    parts = [
        "شیلنگ",
        "کیان",
        *_descriptive_parts(
            description=description,
            length=length,
            color=color,
            one_inch=one_inch,
        ),
    ]
    if material:
        parts.append(material)
    if grade:
        parts.append(f"گرید {grade}")
    return _polish_fragment(" ".join(parts))


def _construction_note(
    notes: dict[str, str],
    *,
    description: str,
    color: str | None,
    material: str | None,
    grade: str | None,
) -> str | None:
    if material:
        return notes.get(material) or _MATERIAL_SPEC.get(material)
    if grade:
        return notes.get(f"گرید {grade}") or _GRADE_SPEC.get(grade)
    if color:
        return notes.get(f"{description} {color}") or notes.get(color)
    return None


@lru_cache(maxsize=4096)
def _normalized(name: str) -> str:
    return normalize_product_name(name)


class KianProcessor(BaseSupplierProcessor):
    """Processor for گروه تولیدی صنعتی کیان building-hose price lists."""

    supplier_key = SUPPLIER_KEY
    display_name = SUPPLIER_DISPLAY_NAME
    codes_are_renumbered = True

    def detection_rules(self) -> DetectionRules:
        return DetectionRules(
            strong_markers=("گروه تولیدی صنعتی کیان",),
            weak_markers=("اکونومی", "پیسواری", "شلنگ های پکیج"),
            websites=(),
        )

    def calculate_final_sale_price(self, item: SupplierPriceItem) -> Decimal:
        """Convert one printed Toman amount to Rial. No second factor is applied."""
        sale = item.price * TOMAN_TO_RIAL
        integral = sale.to_integral_value()
        if integral == sale:
            return integral
        return sale

    def normalize_supplier_name(self, name: str) -> str:
        return normalize_product_name(name)

    def prior_normalized_names(self, item: SupplierPriceItem) -> tuple[str, ...]:
        legacy = item.raw_values.get("legacy_name")
        if not isinstance(legacy, str) or not legacy.strip():
            return ()
        previous = self.normalize_supplier_name(legacy)
        current = self.normalize_supplier_name(item.supplier_name)
        if not previous or previous == current:
            return ()
        return (previous,)

    def accepts_renamed_variant(
        self, previous_normalized: str, item: SupplierPriceItem
    ) -> bool:
        """Same product when only the construction note was reworded.

        Type, connection, size, color and tier must all be equal. A colored
        product without a tier has no closing label to compare up to, so only
        its exact name is accepted.
        """
        if previous_normalized in {
            _normalized(item.supplier_name),
            _normalized(str(item.raw_values.get("legacy_name") or "")),
        }:
            return True
        core = _normalized(str(item.raw_values.get("core_name") or ""))
        if not core or not (item.raw_values.get("material") or item.raw_values.get("grade")):
            return False
        return previous_normalized == core or previous_normalized.startswith(f"{core} ")

    def parse_pdf(self, path: str | Path) -> SupplierParseResult:
        source = Path(path)
        if not source.is_file():
            raise SupplierPdfError(f"PDF not found: {source}")

        items: list[SupplierPriceItem] = []
        warnings: list[str] = []
        page_counts: dict[int, int] = {}
        try:
            with pymupdf.open(source) as doc:
                if doc.page_count == 0:
                    raise SupplierPdfError("PDF has no pages")
                for page_index, page in enumerate(doc):
                    page_number = page_index + 1
                    page_items, page_warnings = self._parse_page(
                        page, page_number=page_number
                    )
                    items.extend(page_items)
                    warnings.extend(page_warnings)
                    page_counts[page_number] = len(page_items)
                    if not page_items:
                        text = page.get_text("text") or ""
                        if "تخفیف" in text or "بسته" in text:
                            warnings.append(
                                f"page {page_number}: packaging quantities and discount notes "
                                "were not applied"
                            )
        except SupplierPdfError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise SupplierPdfError(f"failed to read Kian PDF: {exc}") from exc

        if not items:
            raise SupplierPdfError(
                "No priced products could be extracted from the Kian PDF."
            )

        seen: dict[str, str] = {}
        for item in items:
            code = item.supplier_code or ""
            if code and code in seen:
                warnings.append(
                    f"duplicate supplier code {code} "
                    f"({seen[code]!r} and {item.supplier_name!r})"
                )
            elif code:
                seen[code] = item.supplier_name

        return SupplierParseResult(
            supplier_key=self.supplier_key,
            supplier_display_name=self.display_name,
            items=items,
            warnings=warnings,
            source_metadata={
                "source_path": str(source),
                "page_count": len(page_counts),
                "item_count": len(items),
                "items_per_page": {
                    str(page): count for page, count in page_counts.items()
                },
                "currency": PIONEERS_SALE_CURRENCY,
                "original_currency": "toman",
                "pricing_rule": "toman_times_10_to_rial",
                "package_multiplier_applied": False,
                "discount_applied": False,
            },
        )

    def _parse_page(
        self, page: pymupdf.Page, *, page_number: int
    ) -> tuple[list[SupplierPriceItem], list[str]]:
        words = page.get_text("words")
        headers = [
            (_yc(line[0]), header)
            for line in _line_groups(words)
            if (header := _read_header(line)) is not None
        ]
        first_header = min((y for y, _ in headers), default=0)
        title = {word[4] for word in words if _yc(word) < first_header}
        one_inch = {"یک", "اینچ"} <= title
        notes = _printed_notes(words)
        items: list[SupplierPriceItem] = []
        warnings: list[str] = []
        for block in _blocks(_body_rows(page)):
            block_top = block[0].y0
            header = max(
                (entry for entry in headers if entry[0] < block_top - 2),
                default=None,
                key=lambda entry: entry[0],
            )
            if header is None:
                warnings.append(f"page {page_number}: priced block has no column header")
                continue
            anchors, variants = header[1]
            bands = _bands(anchors, cell_right=block[0].x1)
            block_bottom = block[-1].y1
            in_block = [
                word
                for word in words
                if block_top - 1 <= _yc(word) <= block_bottom + 1
            ]
            by_row: list[dict[str, list[tuple]]] = [
                {} for _ in block
            ]
            for word in in_block:
                role = _role_at(bands, word)
                if role is None:
                    continue
                index = _row_index(block, _yc(word))
                if index is None:
                    continue
                by_row[index].setdefault(role, []).append(word)

            # The rightmost column is one merged cell for the whole block. The
            # other text column, if any, has its own value on every row.
            merged_role = bands[-1][0]
            merged = _compose_description(
                _cluster_lines(
                    [word for word in in_block if _role_at(bands, word) == merged_role]
                )
            )

            def texts(role: str) -> list[str]:
                if role == merged_role:
                    return [merged for _ in by_row]
                return [
                    _compose_description(_cluster_lines(row.get(role, [])))
                    for row in by_row
                ]

            descriptions = texts("description")
            colors = texts("color")

            for index, row in enumerate(by_row):
                length = _length_text(row.get("size", []))
                description = descriptions[index]
                color = colors[index] or None
                if not description:
                    if any(row.get(role) for role, _, _, _ in variants):
                        warnings.append(
                            f"page {page_number}: row without a product description"
                        )
                    continue
                for price_role, code_role, material, grade in variants:
                    cell = _read_price_cell(row.get(price_role, []))
                    codes = _codes(row.get(code_role, []))
                    if cell.kind in {"absent", "dashed"}:
                        if cell.kind == "absent" and len(codes) == 1:
                            warnings.append(
                                f"page {page_number}: missing price for code {codes[0]}"
                            )
                        continue
                    if len(codes) != 1 or cell.kind == "unreadable" or cell.amount is None:
                        warnings.append(
                            f"page {page_number}: unreadable price/code "
                            f"in {price_role} (price={cell.text!r}, codes={codes!r})"
                        )
                        continue
                    name_fields = {
                        "description": description,
                        "length": length,
                        "color": color,
                        "material": material,
                        "grade": grade,
                        "one_inch": one_inch,
                    }
                    core_name = _core_name(**name_fields)
                    note = _construction_note(
                        notes,
                        description=description,
                        color=color,
                        material=material,
                        grade=grade,
                    )
                    blockers = [cell.blocker] if cell.blocker else []
                    items.append(
                        SupplierPriceItem(
                            supplier_id=self.supplier_key,
                            supplier_code=codes[0],
                            supplier_name=_polish_fragment(f"{core_name} {note or ''}"),
                            price=cell.amount,
                            raw_values={
                                "currency": PIONEERS_SALE_CURRENCY,
                                "original_currency": "toman",
                                "original_price": format(cell.amount, "f"),
                                "original_price_text": cell.text,
                                "price_basis": PRICE_BASIS_PRINTED,
                                "page": page_number,
                                "material": material,
                                "grade": grade,
                                "color": color,
                                "length": length,
                                "core_name": core_name,
                                "legacy_name": _legacy_product_name(**name_fields),
                                "review_warnings": [],
                                "pricing_blockers": blockers,
                            },
                        )
                    )
        return items, warnings
