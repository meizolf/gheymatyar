"""NewPipe accessories list (two pages, two tables per page) on the NewPipe processor.

Expected prices were read off the rendered pages. The 1405/09/21 list has
smaller pages, reworded sections and no «نیوباکس» heading. The older NewPipe
pipe list stays covered by test_additional_supplier_pdfs.py.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gheymatyar.domain.enums import MatchStatus
from gheymatyar.domain.product import PioneersProduct
from gheymatyar.services.matching import (
    SavedNameMapping,
    link_renamed_decisions,
    match_supplier_items,
)
from gheymatyar.services.product_identity import supplier_product_identity
from gheymatyar.suppliers.detection import Confidence, SupplierDetector, matching_strong_markers
from gheymatyar.suppliers.errors import SupplierPdfError
from gheymatyar.suppliers.newpipe import NewPipeProcessor
from gheymatyar.suppliers.registry import get_default_registry

from .conftest import AZIN_PDF, NEWPIPE_ACCESSORIES_0921_PDF, NEWPIPE_ACCESSORIES_PDF, _require_pdf

NP = "نیوپایپ "


@pytest.fixture(scope="module")
def result():
    return NewPipeProcessor().parse_pdf(_require_pdf(NEWPIPE_ACCESSORIES_PDF))


@pytest.fixture(scope="module")
def result_0921():
    return NewPipeProcessor().parse_pdf(_require_pdf(NEWPIPE_ACCESSORIES_0921_PDF))


def _item(result, code: str):
    return next(item for item in result.items if item.supplier_code == code)


@pytest.mark.parametrize(
    ("code", "rial", "name", "column"),
    [
        ("807221010", 12_276_660, "پروفیل های فلزی پروفیل C شکل 49x27x1.5mm 2 متری", "right"),
        ("807323035", 31_805_070, "جعبه کلکتور همراه با پایه و بست 35*45", "left"),
        ("861662009", 46_000_000, "ترموستات اتاقی لمسی تک فصل دیجیتالی SGP سفید", "left"),
        # Same row, other table; mixed inch fraction; heading split over two spans.
        ("807221015", 10_230_550, "پروفیل های فلزی پروفیل C شکل 35x25x1.5mm 2 متری", "right"),
        ("807241504", 247_390, "بست کلکتور 1 1/4", "left"),
        ("891771277", 5_729_130, "چسب فشار قوی PVC 250 گرمی", "left"),
        ("807261301", 152_240, "درپوش پایه بلند پلاستیکی طرح جدید 1/2 آبی", "right"),
        ("807261401", 233_640, "درپوش پایه بلند پلاستیکی 1/2 آبی", "right"),
    ],
)
def test_accessories_prices_and_names(result, code, rial, name, column) -> None:
    item = _item(result, code)
    assert item.price == Decimal(rial)  # printed Rial incl. VAT, never × box/carton
    assert item.supplier_name == NP + name
    assert item.raw_values["column"] == column


def test_accessories_list_is_complete_and_vat_inclusive(result) -> None:
    assert result.supplier_key == "newpipe"
    assert len(result.items) == 92 and not result.warnings
    assert len({item.supplier_name for item in result.items}) == 92
    assert result.source_metadata["pricing_rule"] == "direct_replacement_vat_inclusive"
    processor = NewPipeProcessor()
    assert all(processor.calculate_final_sale_price(i) == i.price for i in result.items)


@pytest.mark.parametrize(
    ("code", "rial", "name", "column"),
    [
        ("807323035", 31_805_070, "جعبه کلکتور فلزی همراه با پایه و بست 35*45", "left"),
        ("807261101", 79_860, "درپوش پایه کوتاه پلاستیکی 1/2", "right"),
        ("807211101", 38_720, "بست لوله 16", "right"),
        ("891771277", 7_068_380, "چسب فشار قوی PVC 250 گرمی", "left"),
        ("353410050", 6_519_480, "تفلون مایع 50 میلی لیتر", "left"),
        # Size cell repeats the heading; «200cc» sits in the box column.
        ("891771288", 4_962_760, "مایع روان کننده پوشفیت تیوپی 200cc", "left"),
        # «M8*10» in the box column is a thread size, not part of the name.
        ("807221750", 1_349_500, "بست آویز سقفی دو رزوه ای 50", "right"),
    ],
)
def test_1405_09_21_prices_and_names(result_0921, code, rial, name, column) -> None:
    item = _item(result_0921, code)
    assert item.price == Decimal(rial)
    assert item.supplier_name == NP + name
    assert item.raw_values["column"] == column


def test_1405_09_21_list_is_complete(result_0921) -> None:
    assert result_0921.supplier_key == "newpipe"
    assert len(result_0921.items) == 92 and not result_0921.warnings
    assert len({item.supplier_name for item in result_0921.items}) == 92
    assert result_0921.source_metadata["pricing_rule"] == "direct_replacement_vat_inclusive"


@pytest.mark.parametrize("fixture", [NEWPIPE_ACCESSORIES_PDF, NEWPIPE_ACCESSORIES_0921_PDF])
def test_accessories_identify_as_newpipe_by_document_signature(fixture) -> None:
    pdf = _require_pdf(fixture)
    registry = get_default_registry()
    detected = SupplierDetector(registry).detect(pdf)
    assert (detected.detected_supplier_id, detected.confidence) == ("newpipe", Confidence.HIGH)
    assert detected.requires_confirmation
    registry.validate_pdf_for_supplier(pdf, "newpipe")
    with pytest.raises(SupplierPdfError):
        registry.validate_pdf_for_supplier(pdf, "dina_polymer")


def test_gitikala_lists_are_not_newpipe_accessories() -> None:
    rules = NewPipeProcessor().detection_rules()
    # Gitikala/SGP branding or the title alone is not NewPipe.
    generic = "Gitikala SGP گیتی کالا لیست قیمت ملزومات سیستم لوله کشی تاسیسات پلیمری"
    assert matching_strong_markers(generic, rules) == []
    # Title + table header + codes, with spacing changed: still identified.
    codes = " ".join(f"8072210{n:02d}" for n in range(12))
    spaced = "لیست قیمت ملزومات  سیستم لوله\nکشی تاسیسات پلیمری قیمت (ریال) تعداد در  جعبه تعداد در کارتن تصویر "
    assert matching_strong_markers(spaced + codes, rules)
    # Same template with mostly other product families (an Azin-style list).
    others = " ".join(f"8551210{n:02d}" for n in range(30))
    assert matching_strong_markers(spaced + codes + " " + others, rules) == []
    with pytest.raises(SupplierPdfError):
        get_default_registry().validate_pdf_for_supplier(_require_pdf(AZIN_PDF), "newpipe")


def test_accessories_reuse_saved_newpipe_mappings(result) -> None:
    processor = get_default_registry().get("newpipe")
    item = _item(result, "807221010")
    normalized = processor.normalize_supplier_name(item.supplier_name)
    saved = SavedNameMapping(
        supplier_name_normalized=normalized,
        pioneers_name_raw="پروفیل C شکل 49x27",
        pioneers_name_normalized="پروفیل c شکل 49x27",
        pioneers_code="9001",
        identity_key=supplier_product_identity(normalized_name=normalized, supplier_code="807221010"),
        supplier_code="807221010",
    )
    products = [PioneersProduct(row_number=2, code="9001", name="پروفیل C شکل 49x27",
                                sale_price=Decimal("1000"))]
    matched = match_supplier_items([item], products, processor=processor, saved_mappings=[saved])
    assert [(c.status, c.pioneers_code) for c in matched.candidates] == [(MatchStatus.MATCHED, "9001")]


def test_reworded_descriptions_keep_saved_decisions(result, result_0921) -> None:
    """Old-list mappings and ignores apply to the same code after rewording."""
    processor = get_default_registry().get("newpipe")

    def key(item):
        return supplier_product_identity(
            normalized_name=processor.normalize_supplier_name(item.supplier_name),
            supplier_code=item.supplier_code,
        )

    old_box, new_box = _item(result, "807323035"), _item(result_0921, "807323035")
    assert old_box.supplier_name != new_box.supplier_name
    saved = SavedNameMapping(
        supplier_name_normalized=processor.normalize_supplier_name(old_box.supplier_name),
        pioneers_name_raw="جعبه کلکتور 35",
        pioneers_name_normalized="جعبه کلکتور 35",
        pioneers_code="9100",
        identity_key=key(old_box),
        supplier_code="807323035",
    )
    ignored = key(_item(result, "807322035"))  # «… پلیمری نیوباکس 35*45»
    # 30x18mm → 30x20mm under the same code is a changed size: confirm again.
    nut = key(_item(result, "807221032"))
    linked = link_renamed_decisions(result_0921.items, processor, [saved.identity_key, ignored, nut])
    products = [PioneersProduct(row_number=2, code="9100", name="جعبه کلکتور 35",
                                sale_price=Decimal("1000"))]
    picked = [i for i in linked if i.supplier_code in {"807323035", "807322035", "807221032"}]
    matched = match_supplier_items(picked, products, processor=processor,
                                   saved_mappings=[saved], ignored_identities=[ignored])
    status = {c.supplier_code: (c.status, c.pioneers_code) for c in matched.candidates}
    assert status["807323035"] == (MatchStatus.MATCHED, "9100")
    assert status["807322035"][0] == MatchStatus.IGNORED
    assert status["807221032"][0] != MatchStatus.MATCHED
    # Same wording rules never carry a decision to a different colour.
    blue, red = _item(result_0921, "807261401"), _item(result_0921, "807261501")
    assert not processor.accepts_renamed_variant(processor.normalize_supplier_name(blue.supplier_name), red)
