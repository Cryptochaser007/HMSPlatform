from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.services.billing_pdf import render_invoice
from reportlab import rl_config


@pytest.mark.parametrize("status", ["CANCELLED", "PAID", "PENDING", "PARTIAL"])
def test_invoice_watermark_and_visit(monkeypatch, status):
    monkeypatch.setattr(rl_config, "pageCompression", 0)
    item = SimpleNamespace(
        description="Synthetic charge", rcm_department="OPD", is_package_included=False,
        ipd_unpriced=False, total=Decimal(5), hsn_sac_code="123", quantity=1,
        unit_price=Decimal(5), tax_percent=Decimal(0),
    )
    bill = SimpleNamespace(
        payment_status=status, bill_number="TEST", created_at=datetime(2026, 12, 18, tzinfo=UTC),
        patient_name="Synthetic", uhid="UHID-TEST", visit_at=datetime(2026, 12, 25, 4, 45, tzinfo=UTC),
        visit_doctor="Test doctor", visit_department="Test department", items=[item] * 100,
        has_unpriced_items=False, subtotal=500, discount_amount=0, tax_amount=0,
        total_amount=500, paid_amount=0, balance_due=0,
    )
    pdf = render_invoice({"bill": bill, "payments": [], "refunds": []},
                         {"hospital": "Test", "abha": None, "tax_breakdown": []})
    pages = pdf.count(b"/Type /Page\n")
    assert pages > 1 and b"25 Dec 2026 10:15 AM IST" in pdf
    assert pdf.count(b"(CANCELLED)") == (pages if status == "CANCELLED" else 0)
    assert (b"No payment due" in pdf) == (status == "CANCELLED")
