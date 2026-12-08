"""Polymer Golpayegan PG 234 (22 scanned pages read from glyph shapes).

The PDF is parsed once per module (about 5 s). Every expected price below
was read off the rendered page by eye, one cell at a time, and the samples
cover each table layout: pressure pipes, conduit, sewage pipes, fittings
with merged size cells, reducers, PG POOL pipes and fittings, and the ECCO
repeats on page 22. The price safety rules are also tested on small
hand-made rows, without reading the PDF.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gheymatyar.domain.enums import ReviewDecision
from gheymatyar.domain.product import PioneersProduct
from gheymatyar.services.matching import match_supplier_items
from gheymatyar.services.price_validation import (
    apply_price_warnings,
    approval_state,
    is_exportable,
)
from gheymatyar.suppliers.detection import Confidence
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.pg_catalog import CATALOG
from gheymatyar.suppliers.pg_reader import Word
from gheymatyar.suppliers.polymer_golpayegan import (
    VAT_POLICY_BLOCKER,
    PolymerGolpayeganProcessor,
    find_price,
    has_size,
)
from gheymatyar.suppliers.registry import get_default_registry

from .conftest import APAFIX_PDF, DINA_PDF, MAHAK_PDF, PG234_PDF, TOP_PDF

BRAND = "پلیمر گلپایگان "


@pytest.fixture(scope="module")
def parsed():
    return PolymerGolpayeganProcessor().parse_pdf(PG234_PDF)


@pytest.fixture(scope="module")
def by_code(parsed):
    return {item.supplier_code: item for item in parsed.items}


@pytest.mark.parametrize(
    ("code", "page", "price"),
    [
        ("PG 5772 P", 2, 1_566_943_000),  # pressure pipe, ten-digit price
        ("PG 0061 P", 2, 10_569_000),  # right-hand table of the same page
        ("PG 3593 F", 3, 266_700),  # conduit coupling, three-row table
        ("PG 0790 P", 3, 1_127_600),  # conduit bend with a merged remark
        ("PG 46019 P", 4, 249_870_000),
        ("PG 0997 P", 5, 44_972_000),  # sewage pipe SN4
        ("PG 5774 P", 6, 956_918_000),  # SN16, only on page 6
        ("PG 70146 F", 7, 4_005_000),  # ECCO, repeated on page 22
        ("PG 0702 F", 8, 4_106_000),  # size printed in a merged cell
        ("PG 2184 F", 10, 6_964_000),  # reducing tee «110-90»
        ("PG 3341 F", 11, 10_420_000),  # «110-110-110-110»
        ("PG 4144 F", 13, 70_383_000),  # manhole «250-125-110»
        ("PG 8048 F", 16, 14_354_000),  # stopper, no thickness
        ("PG 4234 F", 17, 94_944_000),  # orange page
        ("PG 45036 P", 18, 1_575_956_000),  # PG POOL pipe
        ("PG 3808 F", 20, 3_484_000),  # PG POOL fitting with pressure
        ("PG 8307 F", 21, 18_337_000),
        ("PG 71128 F", 22, 18_266_000),  # its page 9 row is left in the scan
    ],
)
def test_verified_prices_from_each_layout(by_code, code, page, price) -> None:
    item = by_code[code]
    assert item.price == Decimal(price)
    assert item.raw_values["page"] == page
    assert item.supplier_name == f"{BRAND}{CATALOG[code][0]} کد {code}"


def test_names_carry_the_printed_details(by_code) -> None:
    assert by_code["PG 5772 P"].supplier_name == (
        BRAND + "لوله آبرسانی تحت فشار چسبی طوسی سبز سایز 355×21.1 میلی متر فشار 16 بار "
        "شاخه 6 متری لوله و کوپله ISO 1452-2 کد PG 5772 P"
    )
    assert by_code["PG 70146 F"].supplier_name == (
        BRAND + "زانو 87.5 درجه یکسرکوپله اکو ECCO سایز 110 میلی متر ضخامت 3.2 میلی متر "
        "فاضلابی چسبی بدون سرب طوسی EN 1329-1 کد مصرف BD (زیر یا روی کار) کد PG 70146 F"
    )
    # Same size, different products: the code and the group keep them apart.
    assert by_code["PG 0146 F"].supplier_name != by_code["PG 70146 F"].supplier_name


def test_counts_and_rial_as_printed(parsed) -> None:
    items = parsed.items
    assert len(items) == 470
    assert parsed.source_metadata["rows_found"] == 543
    assert len({i.supplier_code for i in items}) == 470
    normalized = {PolymerGolpayeganProcessor().normalize_supplier_name(i.supplier_name) for i in items}
    assert len(normalized) == 470
    assert all(i.price > 0 and i.price == i.price.to_integral() for i in items)
    assert {i.raw_values["currency"] for i in items} == {"rial"}
    assert {i.raw_values["tax"] for i in items} == {"excluded_vat_added"}
    item = items[0]
    assert PolymerGolpayeganProcessor().calculate_final_sale_price(item) == item.price  # no VAT added


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("PG 1701 F", "price 6,252,000 is partly left in the scanned image"),
        ("PG 1742 F", "no single readable price"),  # printed 940,000
        ("PG 0022 P", "size 20x1/5 not read on the row"),  # printed 6,260,000
        ("PG 6178 P", "size 400x29/4 not read on the row"),  # its price splits into pieces
    ],
)
def test_unsafe_rows_are_skipped_with_reasons(parsed, by_code, code, reason) -> None:
    assert code not in by_code
    assert any(code in w and reason in w for w in parsed.warnings), code


def test_repeat_unread_on_one_page_says_where_the_price_came_from(parsed, by_code) -> None:
    assert by_code["PG 70126 F"].raw_values["page"] == 7
    assert "page 22 PG 70126 F: size 110 not read on the row (priced from page 7)" in parsed.warnings


def test_vat_note_blocks_approval_and_export(by_code) -> None:
    item = by_code["PG 0061 P"]
    assert item.raw_values["pricing_blockers"] == [VAT_POLICY_BLOCKER]
    product = PioneersProduct(row_number=2, name=item.supplier_name, code="P-1",
                              sale_price=Decimal(9_000_000), unit="شاخه")
    candidate = apply_price_warnings(
        match_supplier_items([item], [product], processor=PolymerGolpayeganProcessor()).candidates
    )[0]
    assert candidate.status == "MATCHED"
    approved = candidate.model_copy(update={"review_decision": ReviewDecision.APPROVE})
    assert VAT_POLICY_BLOCKER in approved.pricing_blockers
    assert is_exportable(approved) is False
    assert approval_state(approved) == "blocked"


# --- price rules on hand-made rows ---------------------------------------

H = 20.0  # digit height in render pixels


class _Raster:
    def __init__(self, ink: bool) -> None:
        self.ink = ink

    def has_ink(self, box, *, top, bottom) -> bool:
        return self.ink


def _row(*cells: tuple[str, float]) -> list[Word]:
    """Words laid out left to right, each at (text, x0), 10 px per character."""
    return [Word(text, x0, x0 + 10 * len(text), 0, H) for text, x0 in cells]


def test_price_needs_clear_space_on_both_sides() -> None:
    clean = _row(("6,260,000", 0), ("18", 200), ("16", 300))
    assert find_price(clean, H, _Raster(False), top=0, bottom=H) == (Decimal(6_260_000), "")
    # «2,415,306,000» read as «?2,4» + «15,306,000»: the gap is under 1.2 heights.
    split = _row(("?2,4", 0), ("15,306,000", 52), ("301.500", 250))
    assert find_price(split, H, _Raster(False), top=0, bottom=H) == (
        None, "price 15,306,000 touches other text")


def test_price_rejected_when_two_amounts_or_ink_left_in_the_scan() -> None:
    two = _row(("46,300", 0), ("1,700", 200), ("20", 300))
    assert find_price(two, H, _Raster(False), top=0, bottom=H)[1] == "no single readable price"
    unread = _row(("1,?59,064,000", 0), ("8", 300))
    assert find_price(unread, H, _Raster(False), top=0, bottom=H)[1] == "no single readable price"
    one = _row(("6,252,000", 0), ("27", 200))
    assert find_price(one, H, _Raster(True), top=0, bottom=H) == (
        None, "price 6,252,000 is partly left in the scanned image")


def test_size_check_joins_split_words_and_allows_merged_cells() -> None:
    row = _row(("7,840,000", 0), ("12/5", 200), ("25x", 300), ("1/5", 340))
    assert has_size(row, "25x1/5")
    assert not has_size(row, "25x1/9")
    assert has_size(row, None)  # printed once for several rows


def test_same_code_with_two_prices_is_skipped() -> None:
    proc = PolymerGolpayeganProcessor()
    words = _row(("18,266,000", 0))
    rows = [
        {"page": 9, "code": "PG 71128 F", "words": words, "price": Decimal(18_266_000), "reason": ""},
        {"page": 22, "code": "PG 71128 F", "words": words, "price": Decimal(18_226_000), "reason": ""},
        {"page": 22, "code": "PG 99999 F", "words": words, "price": Decimal(1_000), "reason": ""},
    ]
    items, skipped = proc._products(rows, "excluded_vat_added")
    assert items == []
    assert skipped == ["page 22 PG 99999 F: code is not in the product catalog",
                       "PG 71128 F: printed twice with different prices"]


# --- registration and detection ------------------------------------------


def test_detected_and_confirmed() -> None:
    registry = get_default_registry()
    detection = registry.detect(PG234_PDF)
    assert (detection.detected_supplier_id, detection.confidence) == (
        "polymer_golpayegan", Confidence.HIGH)
    registry.validate_pdf_for_supplier(PG234_PDF, "polymer_golpayegan")


@pytest.mark.parametrize("other_pdf", [TOP_PDF, DINA_PDF, APAFIX_PDF, MAHAK_PDF])
def test_confirmation_rejects_other_lists(other_pdf) -> None:
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(other_pdf, "polymer_golpayegan")


@pytest.mark.parametrize("other", ["mahak", "dina_polymer", "apafix"])
def test_other_suppliers_refuse_this_list(other) -> None:
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(PG234_PDF, other)


def test_registered_for_upload(client) -> None:
    listed = {item["key"]: item["source"] for item in client.get("/api/suppliers").json()}
    assert listed.get("polymer_golpayegan") == "pdf"
