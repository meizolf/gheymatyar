"""Parvaz valves (2 pages), Maziran Bast clamps (5 pages), SitCO SCH40 (1 page).

Each PDF is parsed once per module. Expected prices were read off the
rendered pages, one cell at a time. Parvaz and SitCO print no brand text,
so detection may only suggest them at LOW confidence from their layout.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gheymatyar.suppliers.detection import Confidence
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.maziran_bast import MaziranBastProcessor
from gheymatyar.suppliers.parvaz import ParvazProcessor
from gheymatyar.suppliers.registry import get_default_registry
from gheymatyar.suppliers.sitco import SitcoProcessor

from .conftest import AZIN_PDF, MAZIRAN_BAST_PDF, PARVAZ_PDF, SAHARGAS_PDF, SITCO_PDF, TEXA_PDF

PV = "پرواز "
MB = "مازیران "
ECO = MB + "بست روکشدار مهره جوش اکو "
SC = "سیتکو "
SUPPLIERS = {
    "parvaz": (ParvazProcessor, PARVAZ_PDF, 40, Confidence.LOW),
    "maziran_bast": (MaziranBastProcessor, MAZIRAN_BAST_PDF, 151, Confidence.HIGH),
    "sitco": (SitcoProcessor, SITCO_PDF, 58, Confidence.LOW),
}


@pytest.fixture(scope="module")
def parsed():
    return {key: proc().parse_pdf(pdf) for key, (proc, pdf, _n, _c) in SUPPLIERS.items()}


def _prices(result) -> dict[str, Decimal]:
    return {item.supplier_name: item.price for item in result.items}


@pytest.mark.parametrize(
    ("supplier", "name", "rial"),
    [
        # «/» thousands; سبک, مغزی‌دار, سوپرپایپی stay separate products.
        ("parvaz", PV + 'شیر خودکار سایز 1/2"', 11_750_000),
        ("parvaz", PV + 'شیر خودکار سبک سایز 1/2"', 10_760_000),
        ("parvaz", PV + 'شیر خودکار سایز 1 1/2"', 58_400_000),  # printed 1-1/2
        ("parvaz", PV + 'شیر خودکار مغزی دار چپ سایز 1/2"', 16_200_000),
        ("parvaz", PV + 'شیر شبکه سوپرپایپی سایز 3/4"', 21_050_000),
        ("parvaz", PV + 'شیر قطع و وصل سوپرپایپی سایز 1/2"', 27_900_000),  # «ووصل»
        ("parvaz", PV + 'شیر قطع و وصل سایز 2"', 253_800_000),
        ("parvaz", PV + 'شیر سوئیچی مگنتی مغزی دار سایز 1/2"', 14_800_000),  # page 2
        # One size, two nut variants: two products.
        ("maziran_bast", ECO + 'سایز 1/2" (16-20 میلی متر) مهره M8', 636_656),
        ("maziran_bast", ECO + 'سایز 1/2" (16-20 میلی متر) مهره M8/M10', 806_021),
        ("maziran_bast", ECO + 'سایز 5" (125 میلی متر) مهره M8/M10', 2_552_949),
        ("maziran_bast", MB + 'بست روکشدار مهره جوش پرو سایز 6" (160 میلی متر) مهره M10', 3_260_508),
        ("maziran_bast", MB + 'بست روکشدار رگلاژی (MBR) سایز 2" (63 میلی متر)', 1_715_379),
        ("maziran_bast", MB + "بست رگلاژی بدون میله (گلابی) سایز 135 میلی متر", 4_249_569),
        ("maziran_bast", MB + 'بست دو پایه ضخیم (لاک سفید، روکش دار) سایز 1" (32 میلی متر)', 556_772),
        ("maziran_bast", MB + 'بست دنباله جوشی (T) سایز 6" (160 میلی متر)', 3_775_882),
        ("maziran_bast", MB + "پیچ متری (1 متری) M10", 1_120_000),
        ("maziran_bast", MB + "واشر دور پهن 10×40×2", 59_000),
        ("maziran_bast", MB + "سوپرفیکس U ضخامت 1.5 میلی متر یک شاخه دو متری", 14_240_000),
        ("maziran_bast", MB + "درپوش فیکسر U", 160_000),
        # Each price with its own family block and size, in both halves.
        ("sitco", SC + 'سه راه جوشی رده 40 سایز 3"×1 1/4"', 23_000_000),
        ("sitco", SC + 'سه راه جوشی رده 40 سایز 8"×5"', 145_000_000),
        ("sitco", SC + 'سه راه جوشی رده 40 سایز 3"×1/2"', 23_000_000),
        ("sitco", SC + 'تبدیل جوشی رده 40 سایز 3"×1 1/2"', 1_415_000),
        ("sitco", SC + 'زانو 45 درجه جوشی رده 40 سایز 1 1/2"', 1_900_000),
        ("sitco", SC + 'زانو 45 درجه جوشی رده 40 سایز 8"', 73_000_000),
        ("sitco", SC + 'کپ جوشی رده 40 سایز 2 1/2"', 3_200_000),
    ],
)
def test_names_and_rial_prices(parsed, supplier, name, rial) -> None:
    assert _prices(parsed[supplier]).get(name) == Decimal(rial), name


@pytest.mark.parametrize("supplier", list(SUPPLIERS))
def test_counts_rial_unique_names_and_detection(parsed, supplier) -> None:
    processor, pdf, count, confidence = SUPPLIERS[supplier]
    items = parsed[supplier].items
    assert len(items) == count
    normalized = {processor().normalize_supplier_name(i.supplier_name) for i in items}
    assert len(normalized) == count  # matching keys stay distinct
    assert all(i.price > 0 and i.price == i.price.to_integral() for i in items)
    assert {(i.raw_values["currency"], i.raw_values["price_basis"]) for i in items} == {
        ("rial", "printed")
    }
    detection = get_default_registry().detect(pdf)
    assert (detection.detected_supplier_id, detection.confidence) == (supplier, confidence)
    get_default_registry().validate_pdf_for_supplier(pdf, supplier)


def test_invalid_prices_are_skipped_not_guessed(parsed) -> None:
    sitco = _prices(parsed["sitco"])
    for name in (
        'سه راه جوشی رده 40 سایز 3"×2"',  # 0
        'سه راه جوشی رده 40 سایز 14"',  # تماس بگیرید
        'کپ جوشی رده 40 سایز 3"',  # 0
    ):
        assert SC + name not in sitco
    assert not any("زانو 90 درجه" in name for name in sitco)  # every price 0
    assert any("تماس بگیرید" in w for w in parsed["sitco"].warnings)
    bast = parsed["maziran_bast"]
    assert MB + 'بست رگلاژی با میله سایز 8" (200 میلی متر)' not in _prices(bast)  # طبق سفارش
    assert any("طبق سفارش" in w for w in bast.warnings)
    # A printed size that disagrees with its mm column is kept and reported.
    assert any('page 1 row 4: printed 1/2" with 50 mm' in w for w in bast.warnings)
    # Carton counts are reference only.
    eco = next(i for i in bast.items if i.supplier_name.endswith("مهره M8") and i.price == 636_656)
    assert eco.raw_values["carton_count"] == "450"


@pytest.mark.parametrize("supplier", ["parvaz", "sitco", "maziran_bast"])
@pytest.mark.parametrize("other_pdf", [AZIN_PDF, TEXA_PDF, SAHARGAS_PDF])
def test_confirmation_rejects_other_lists(supplier, other_pdf) -> None:
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(other_pdf, supplier)


def test_registry_and_low_confidence_detect_then_confirm(client) -> None:
    listed = {item["key"]: item["source"] for item in client.get("/api/suppliers").json()}
    assert {k: listed.get(k) for k in SUPPLIERS} == dict.fromkeys(SUPPLIERS, "pdf")

    sid = client.post("/api/sessions").json()["session_id"]
    with PARVAZ_PDF.open("rb") as handle:
        # The file name says nothing; only the table layout is used.
        detect = client.post(f"/api/sessions/{sid}/supplier-pdf/detect",
                             files={"file": ("list.pdf", handle, "application/pdf")})
    assert detect.status_code == 200, detect.text
    body = detect.json()
    assert body["detection"]["detected_supplier_id"] == "parvaz"
    assert body["detection"]["confidence"] == "LOW"
    assert body["detection"]["requires_confirmation"] is True
    assert body["summary"]["supplier_item_count"] == 0
    wrong = client.post(f"/api/sessions/{sid}/supplier-pdf/confirm", json={"supplier_key": "sitco"})
    assert wrong.status_code == 400
    confirmed = client.post(f"/api/sessions/{sid}/supplier-pdf/confirm",
                            json={"supplier_key": "parvaz"})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["supplier_item_count"] == 40
