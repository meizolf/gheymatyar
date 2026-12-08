"""Perfect Faucets consumer list (23 pages, Illustrator text layer).

The PDF is parsed once per module (well under a second). Every expected
price below was read off the rendered page by eye, and the samples cover
each layout: model matrices, title cards, hoses, built-in valves and their
trims, and both classic pages.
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
from gheymatyar.suppliers.perfect import PerfectProcessor, finishes, is_finish
from gheymatyar.suppliers.registry import get_default_registry

from .conftest import MAHAK_PDF, PERFECT_PDF, SITCO_PDF, TOP_PDF

PF = "شیرآلات پرفکت "


@pytest.fixture(scope="module")
def parsed():
    return PerfectProcessor().parse_pdf(PERFECT_PDF)


@pytest.fixture(scope="module")
def by_name(parsed):
    return {item.supplier_name: item for item in parsed.items}


@pytest.mark.parametrize(
    ("name", "page", "price"),
    [
        ("ظرفشویی ناتل کروم", 2, 125_500_000),  # model matrix
        ("روشویی بلند ویکو گرافیت", 2, 202_400_000),
        ("ظرفشویی ونوس پلاس طلا مات", 5, 167_800_000),  # «ونوس» over «پلاس» in one cell
        ("روشویی بلند آرچر سفید کروم", 7, 131_660_000),
        ("ظرفشویی شاوری NEXO - نکسو گرافیت", 9, 249_200_000),  # title cut short by a NEW badge
        ("شلنگ سوپر لوکس تیتانیوم", 12, 26_970_000),
        ("شیر مرکزی توکار ویکو دوش تیپ 2/3/4", 15, 116_900_000),  # «قیمت» column, no finish
        ("ملزومات روشویی/توالت ویکو توکار توالت مشکی", 15, 120_500_000),
        ("کلاسیک ظرفشویی ویولت شاوری دو منظوره طلا مات", 22, 321_000_000),  # banner over two groups
        ("کلاسیک ظرفشویی شاوری لوکاس کروم", 22, 191_000_000),
        ("کلاسیک روشویی بلند ویکتوریا طلا براق", 23, 164_000_000),  # finishes as rows, types as columns
        ("کلاسیک روشویی اریکا کروم", 23, 79_500_000),
    ],
)
def test_verified_prices_from_each_layout(by_name, name, page, price) -> None:
    item = by_name[PF + name]
    assert (item.price, item.raw_values["page"]) == (Decimal(price), page)


def test_one_model_type_priced_per_finish(by_name) -> None:
    natel = {f: by_name[f"{PF}ظرفشویی ناتل {f}"].price for f in
             ("کروم", "استیل مات", "شیری", "مشکی", "نسکافه ای", "تیتانیوم", "گرافیت")}
    assert natel == {
        "کروم": 125_500_000,
        # One column «استیل مات | شیری | مشکی»: three products, one price.
        "استیل مات": 145_500_000, "شیری": 145_500_000, "مشکی": 145_500_000,
        "نسکافه ای": 150_200_000, "تیتانیوم": 150_200_000,
        "گرافیت": 153_200_000,
    }
    # «طلا براق - مات» is two finishes.
    assert by_name[PF + "ظرفشویی ونوس پلاس طلا براق"].price == Decimal(167_800_000)


def test_types_of_one_model_stay_apart(by_name) -> None:
    prices = {t: by_name[f"{PF}{t} ناتل کروم"].price for t in
              ("ظرفشویی", "دوش", "توالت", "روشویی", "روشویی بلند")}
    assert prices == {"ظرفشویی": 125_500_000, "دوش": 116_900_000, "توالت": 99_800_000,
                      "روشویی": 91_600_000, "روشویی بلند": 107_000_000}
    # The same model name in another range is another product.
    assert by_name[PF + "کلاسیک روشویی یاس کروم"].price == Decimal(46_500_000)
    assert by_name[PF + "یونیکا مدل یاس کروم"].price == Decimal(26_200_000)


def test_set_totals_and_unsafe_prices_are_not_products(parsed, by_name) -> None:
    assert not any("جمع ست" in name for name in by_name)
    assert PF + "روشویی بلند باران کروم" not in by_name  # printed «------»
    skips = parsed.warnings
    # 795,000,000 + 99,200,000 + 76,300,000 + 93,300,000 ≠ 348,300,000: the whole set is skipped.
    assert f"page 23 {PF}کلاسیک روشویی راشا کروم 795,000,000: set parts do not add up to the printed set total" in skips
    assert PF + "کلاسیک دوش راشا کروم" not in by_name
    assert f"page 23 {PF}کلاسیک ظرفشویی فابیا استیل مات 161,00,000: malformed price" in skips
    assert "page 12 26,970,000: price has no column heading" in skips  # hose column with no finish
    assert PF + "کلاسیک دوش فابیا استیل مات" in by_name  # the rest of the row is kept


def test_counts_names_and_rial_as_printed(parsed) -> None:
    items = parsed.items
    assert len(items) == 607
    assert parsed.source_metadata["skipped"] == 13
    normalized = {PerfectProcessor().normalize_supplier_name(i.supplier_name) for i in items}
    assert len(normalized) == 607  # matching keys stay distinct
    assert all(i.price > 0 and i.price == i.price.to_integral() for i in items)
    assert {i.raw_values["currency"] for i in items} == {"rial"}  # confirmed by the owner
    assert parsed.warnings[0] == "skipped 13 prices that could not be used safely"


def test_approved_price_exports_as_printed_rial(by_name) -> None:
    item = by_name[PF + "ظرفشویی ناتل کروم"]
    product = PioneersProduct(row_number=2, name=item.supplier_name, code="PF-1",
                              sale_price=Decimal(120_000_000))
    candidate = apply_price_warnings(
        match_supplier_items([item], [product], processor=PerfectProcessor()).candidates
    )[0]
    assert candidate.status == "MATCHED"
    approved = candidate.model_copy(update={"review_decision": ReviewDecision.APPROVE})
    assert approved.pricing_blockers == []
    assert approved.new_price == Decimal(125_500_000)  # nothing converted
    assert is_exportable(approved) is True
    assert approval_state(approved) == "manual"


def test_finish_headings() -> None:
    assert finishes("استیل مات | شیری | مشکی") == ["استیل مات", "شیری", "مشکی"]
    assert finishes("طلا براق - مات") == ["طلا براق", "طلا مات"]
    assert finishes("طلابراق-مات") == ["طلا براق", "طلا مات"]
    assert finishes("طلایی - مات") == ["طلایی", "طلایی مات"]
    assert finishes("طلا / سفید") == ["طلا/سفید"]  # a two-tone finish, not two products
    assert is_finish("نسکافه ای | تیتانیوم") and is_finish("سفید کروم")
    assert not is_finish("روشویی بلند") and not is_finish("قیمت")


# --- detection and confirmation ---------------------------------------------


def test_layout_detection_needs_confirmation() -> None:
    registry = get_default_registry()
    detection = registry.detect(PERFECT_PDF)
    assert (detection.detected_supplier_id, detection.confidence) == ("perfect_faucets", Confidence.LOW)
    registry.validate_pdf_for_supplier(PERFECT_PDF, "perfect_faucets")


@pytest.mark.parametrize("other_pdf", [TOP_PDF, SITCO_PDF, MAHAK_PDF])
def test_confirmation_rejects_other_lists(other_pdf) -> None:
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(other_pdf, "perfect_faucets")


@pytest.mark.parametrize("other", ["mahak", "sitco", "parvaz"])
def test_other_suppliers_refuse_this_list(other) -> None:
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(PERFECT_PDF, other)


def test_registered_for_upload(client) -> None:
    listed = {item["key"]: item["source"] for item in client.get("/api/suppliers").json()}
    assert listed.get("perfect_faucets") == "pdf"
