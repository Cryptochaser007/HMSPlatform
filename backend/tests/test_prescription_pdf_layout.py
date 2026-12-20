import re
from types import SimpleNamespace

import pytest
from app.services.prescription_pdf import _render
from reportlab import rl_config


@pytest.mark.parametrize("page_size", ["A4", "A5"])
@pytest.mark.parametrize(("registration", "printed"), [
    ("UHID-20261216-00001", "UHID-20261216-00001"),
    ("uhid-00002", "uhid-00002"),
    ("00003", "UHID 00003"),
])
def test_uhid_prints_once_in_patient_block_and_each_footer(page_size, registration, printed, monkeypatch):
    monkeypatch.setattr(rl_config, "pageCompression", 0)
    item = SimpleNamespace(
        drug_name="Synthetic medicine", dosage="Test dose", route="Oral", frequency="1-0-1",
        meal_timing=["After Food"], duration_days=3, quantity=6, instructions="Synthetic only",
    )
    pdf = _render(
        page_size, "Example Hospital", "Synthetic Doctor", None, None,
        "Synthetic Patient", registration, None, "16 Dec 2026", {}, [item] * 30, None,
    )
    pages = len(re.findall(rb"/Type\s*/Page\b", pdf))
    assert pages > 1
    assert pdf.count(f"({printed})".encode()) == pages + 1
    assert b"UHID UHID" not in pdf.upper()


@pytest.mark.parametrize("page_size", ["A4", "A5"])
def test_printed_prescription_contains_saved_quantity_and_meal_timing(page_size, monkeypatch):
    monkeypatch.setattr(rl_config, "pageCompression", 0)
    item = SimpleNamespace(
        drug_name="Synthetic Test Medicine", dosage="Test dose", route="Oral", frequency="1-0-1",
        meal_timing=["After Food"], duration_days=3, quantity=6, instructions="Synthetic test only.",
    )
    pdf = _render(
        page_size, "Example Hospital", "Synthetic Doctor", None, None,
        "Synthetic Patient", "TEST-UHID", None, "04 Dec 2026", {}, [item], None,
    )
    for content in [b"(Duration)", b"(Qty)", b"3 days", b"Qty 6", b"After Food"]:
        assert content in pdf


def test_a5_prescription_paginates_long_medicine_instructions():
    items = [
        SimpleNamespace(
            drug_name=f"Example medicine {number} with an extended formulation name",
            dosage="1 synthetic unit",
            route="Oral",
            frequency="1-0-1",
            meal_timing=["After Food", "With Water"],
            duration_days=5,
            quantity=10,
            instructions=("A long synthetic instruction with punctuation & angle brackets <test>. " * 16)[:1000],
        )
        for number in range(10)
    ]

    pdf = _render(
        "A5", "Example Hospital", "Synthetic Doctor", "TEST-REG", None,
        "Synthetic Patient", "TEST-UHID", None, "04 Dec 2026",
        {"diagnosis": "Synthetic layout check", "follow_up_date": "2026-12-18"},
        items, "Synthetic first line.\nSynthetic second line.",
    )

    assert pdf.startswith(b"%PDF-")
    assert len(re.findall(rb"/Type\s*/Page\b", pdf)) > 1
