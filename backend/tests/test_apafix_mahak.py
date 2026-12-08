"""APAFIX clamps (12 pages, Rial) and Mahak sanitary parts (19 pages, Toman).

Each PDF is parsed once per module. Expected prices were read off the
rendered pages, one cell at a time.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gheymatyar.suppliers.apafix import ApafixProcessor
from gheymatyar.suppliers.detection import Confidence
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.mahak import MahakProcessor
from gheymatyar.suppliers.registry import get_default_registry

from .conftest import APAFIX_PDF, MAHAK_PDF, MAZIRAN_BAST_PDF, TOP_PDF

AF = "آپافیکس "
JOSH = AF + 'بست روکش دار مهره جوشی سایز 3/8" (16 میلی متر) '
UB = AF + "بست کرپی (یوبولت) سایز "
MK = "محک "
SUPPLIERS = {
    "apafix": (ApafixProcessor, APAFIX_PDF, 140),
    "mahak": (MahakProcessor, MAHAK_PDF, 257),
}


@pytest.fixture(scope="module")
def parsed():
    return {key: proc().parse_pdf(pdf) for key, (proc, pdf, _n) in SUPPLIERS.items()}


def _items(result) -> dict:
    return {item.supplier_name: item for item in result.items}


@pytest.mark.parametrize(
    ("supplier", "name", "code", "price"),
    [
        # Page 1: two price columns, two products under one leading-zero code.
        ("apafix", JOSH + "مهره M8", "01301600", 848_000),
        ("apafix", JOSH + "مهره M8/M10", "01301600", 912_000),
        ("apafix", AF + 'بست روکش دار رگلاژی سایز 2" (63 میلی متر)', "01306302", 1_848_000),
        ("apafix", AF + 'بست روکشدار نبشی سایز 3" (90 میلی متر PVC)', None, 2_694_000),
        ("apafix", AF + 'بست اسپرینکلر گلابی (آتش نشانی) سایز 12" (315 میلی متر)', "01331507", 7_114_000),
        ("apafix", AF + 'بست اسپیت (زرد) سایز 3/8" (16 میلی متر)', "01301614", 154_000),
        # Page 12: U-bolt matrix, one product per rod column.
        ("apafix", UB + '1/2" مفتول 8', None, 412_000),
        ("apafix", UB + '1 1/4" مفتول 8', None, 507_500),
        ("apafix", UB + '2" مفتول 10', None, 959_000),
        ("apafix", UB + '5" مفتول 10', None, 1_700_000),
        # Mahak prices stay as printed Toman on the item (converted once below).
        ("mahak", MK + "فلاش تانک مشکی با دکمه طلایی کد 850 BB", "850 BB", 7_000_000),  # heading family
        ("mahak", MK + "سیفون فانتزی با زیرآب گرد تکلگنه بدون سرریز کد 351", "351", 1_420_000),  # side label
        ("mahak", MK + "کفشوی پلیمری 10×10 با خروجی 2 اینچ کد 524", "524", 145_000),
        ("mahak", MK + "شلنگ توالت استیل سفید 120 cm کد 120 W", "120 W", 1_020_000),  # «cm 120»
        ("mahak", MK + "در فلاش تانک 850 L کد 1812", "1812", 414_000),  # «L 850»
        ("mahak", MK + "شیر شناور ورودی از کنار کد 810", "810", 945_000),  # same printed name
        ("mahak", MK + "شیر شناور ورودی از کنار کد 811", "811", 845_000),  # as 810
        ("mahak", MK + "کف خواب برای لولههای با قطر 6 کد 565-60", "565-60", 711_000),
        ("mahak", MK + "لاستیک فاضلاب 3×6 کد 632", "632", 77_000),  # spare parts, no family
    ],
)
def test_names_codes_and_prices(parsed, supplier, name, code, price) -> None:
    item = _items(parsed[supplier]).get(name)
    assert item is not None, name
    assert (item.supplier_code, item.price) == (code, Decimal(price))


def test_mahak_toman_converted_to_rial_once(parsed) -> None:
    processor = MahakProcessor()
    item = _items(parsed["mahak"])[MK + "فلاش تانک مشکی با دکمه طلایی کد 850 BB"]
    assert item.raw_values["original_currency"] == "toman"
    assert item.raw_values["carton_count"] == "4"  # reference only
    assert processor.calculate_final_sale_price(item) == Decimal(70_000_000)
    for each in parsed["mahak"].items:
        assert processor.calculate_final_sale_price(each) == each.price * 10


def test_apafix_prices_are_rial_as_printed(parsed) -> None:
    processor = ApafixProcessor()
    item = _items(parsed["apafix"])[JOSH + "مهره M8"]
    assert item.raw_values["carton_count"] == "270"
    assert processor.calculate_final_sale_price(item) == Decimal(848_000)


@pytest.mark.parametrize("supplier", list(SUPPLIERS))
def test_counts_unique_names_and_detection(parsed, supplier) -> None:
    processor, pdf, count = SUPPLIERS[supplier]
    items = parsed[supplier].items
    assert len(items) == count
    normalized = {processor().normalize_supplier_name(i.supplier_name) for i in items}
    assert len(normalized) == count  # matching keys stay distinct
    assert all(i.price > 0 and i.price == i.price.to_integral() for i in items)
    assert {i.raw_values["price_basis"] for i in items} == {"printed"}
    detection = get_default_registry().detect(pdf)
    assert (detection.detected_supplier_id, detection.confidence) == (supplier, Confidence.HIGH)
    get_default_registry().validate_pdf_for_supplier(pdf, supplier)


def test_unpriced_rows_are_skipped_not_guessed(parsed) -> None:
    apafix = parsed["apafix"]
    assert apafix.warnings[0] == "skipped 14 prices marked استعلام"
    assert all(i.supplier_code is None or len(i.supplier_code) == 8 for i in apafix.items)
    mahak = parsed["mahak"]
    assert not any(i.supplier_code == "120 P" for i in mahak.items)  # printed «-»
    assert any("120 P: price '-'" in w for w in mahak.warnings)


@pytest.mark.parametrize(
    ("supplier", "other_pdf"),
    [("apafix", pdf) for pdf in (MAZIRAN_BAST_PDF, TOP_PDF, MAHAK_PDF)]
    + [("mahak", pdf) for pdf in (TOP_PDF, MAZIRAN_BAST_PDF, APAFIX_PDF)],
)
def test_confirmation_rejects_other_lists(supplier, other_pdf) -> None:
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(other_pdf, supplier)


def test_registered_for_upload(client) -> None:
    listed = {item["key"]: item["source"] for item in client.get("/api/suppliers").json()}
    assert {k: listed.get(k) for k in SUPPLIERS} == dict.fromkeys(SUPPLIERS, "pdf")
