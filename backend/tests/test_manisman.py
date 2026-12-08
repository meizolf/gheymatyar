"""Manisman sinks, cooktops, hoods and ovens (6 pages, Word tables).

Parsed once per module. Expected prices were read off the rendered pages.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gheymatyar.domain.enums import ReviewDecision
from gheymatyar.domain.product import PioneersProduct
from gheymatyar.services.matching import match_supplier_items
from gheymatyar.services.price_validation import apply_price_warnings, is_exportable
from gheymatyar.suppliers.detection import Confidence
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.manisman import ManismanProcessor
from gheymatyar.suppliers.registry import get_default_registry

from .conftest import MANISMAN_PDF, PERFECT_PDF, SITCO_PDF

MN = "مانیسمان "


@pytest.fixture(scope="module")
def parsed():
    return ManismanProcessor().parse_pdf(MANISMAN_PDF)


@pytest.fixture(scope="module")
def by_name(parsed):
    return {item.supplier_name: item for item in parsed.items}


@pytest.mark.parametrize(
    ("name", "code", "price"),
    [
        # Page 1: glossy and blue columns. Sizes read as printed («۱۰۰*۵۰» on the page).
        ("سینک تک لگن 50×50 براق", None, 56_330_000),
        ("سینک تک لگن 50×100 براق", None, 67_520_000),
        ("سینک تک لگن 50×100 آبی", None, 73_520_000),
        ("سینک تک لگنه 43×86 توکار براق", None, 75_760_000),  # type from the merged column
        # Pages 2–3: two tables side by side, codes kept.
        ("سینک فانتزی توکار ردیوس 1/5 لگن 50×80", "127", 118_320_000),
        ("سینک فانتزی توکار پروانه 3/S 51×100", "11", 144_650_000),
        ("سینک فانتزی روکار کلاسیک 60×100", "124", 155_600_000),
        # Pages 4–6: cooktops (continued on page 5 without headers), hoods, ovens.
        ("اجاق گاز چهار شعله مشکی قطعات خارجی CG-640", "3/1", 496_840_000),
        ("اجاق گاز پنج شعله استیل CS-590VR", "36", 328_420_000),
        ("اجاق گاز مبله کوروا استیل", None, 1_549_410_000),
        ("هود CH13T(S) سایز 90", "1/S", 311_920_000),
        ("فر گاز و برق سفید بغل استیل", "101", 1_035_640_000),
    ],
)
def test_verified_prices(by_name, name, code, price) -> None:
    item = by_name[MN + name]
    assert (item.supplier_code, item.price) == (code, Decimal(price))


def test_variants_stay_separate(by_name) -> None:
    glossy, blue = by_name[MN + "سینک لگن وسط 50×100 براق"], by_name[MN + "سینک لگن وسط 50×100 آبی"]
    assert (glossy.price, blue.price) == (Decimal(65_980_000), Decimal(71_990_000))
    # Same description under two codes: the code tells them apart.
    assert by_name[MN + "سینک فانتزی روکار سامر 60×120 کد 134"].price == Decimal(235_550_000)
    assert by_name[MN + "سینک فانتزی روکار سامر 60×120 کد C/128"].price == Decimal(235_600_000)


def test_zero_blank_and_unreadable_prices_are_skipped(parsed, by_name) -> None:
    assert MN + "سینک تک لگن 50×50 آبی" not in by_name  # printed 0
    assert "page 1 سینک تک لگن 50×50 آبی: price 0" in parsed.warnings
    assert "page 1 سینک لگن صنعتی 30×50×60 آبی: no price" in parsed.warnings
    assert MN + "اجاق گاز پنج شعله CS-590A" not in by_name
    assert sum("model letters print as empty boxes" in w for w in parsed.warnings) == 3


def test_counts_and_rial_as_printed(parsed) -> None:
    items = parsed.items
    assert len(items) == 296
    names = {ManismanProcessor().normalize_supplier_name(i.supplier_name) for i in items}
    assert len(names) == 296
    assert {i.raw_values["currency"] for i in items} == {"rial"}
    assert all("tax" not in i.raw_values for i in items)
    item = items[0]
    assert ManismanProcessor().calculate_final_sale_price(item) == item.price  # no VAT added


def test_approved_price_exports_as_printed(by_name) -> None:
    item = by_name[MN + "سینک تک لگن 50×100 آبی"]
    product = PioneersProduct(row_number=2, name=item.supplier_name, code="MN-1",
                              sale_price=Decimal(70_000_000))
    candidate = apply_price_warnings(
        match_supplier_items([item], [product], processor=ManismanProcessor()).candidates
    )[0]
    approved = candidate.model_copy(update={"review_decision": ReviewDecision.APPROVE})
    assert approved.pricing_blockers == []
    assert approved.new_price == Decimal(73_520_000)
    assert is_exportable(approved) is True


def test_layout_detection_and_registration(client) -> None:
    registry = get_default_registry()
    detection = registry.detect(MANISMAN_PDF)
    assert (detection.detected_supplier_id, detection.confidence) == ("manisman", Confidence.LOW)
    registry.validate_pdf_for_supplier(MANISMAN_PDF, "manisman")
    for other_pdf in (PERFECT_PDF, SITCO_PDF):
        with pytest.raises(SupplierPdfError):
            registry.validate_pdf_for_supplier(other_pdf, "manisman")
    with pytest.raises(SupplierPdfError):
        registry.validate_pdf_for_supplier(MANISMAN_PDF, "perfect_faucets")
    listed = {item["key"]: item["source"] for item in client.get("/api/suppliers").json()}
    assert listed.get("manisman") == "pdf"
