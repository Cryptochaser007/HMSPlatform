from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.models.billing import BillType, PaymentStatus
from app.services.billing_service import BillingService


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize(
    "status", [PaymentStatus.CANCELLED, PaymentStatus.PENDING, PaymentStatus.PARTIAL]
)
async def test_opd_ledger_payer_obligations(monkeypatch, status, split):
    service = BillingService()
    bill = SimpleNamespace(
        id=uuid4(),
        patient_id=uuid4(),
        total_amount=Decimal(500),
        bill_type=BillType.OPD,
        payment_status=status,
        payments=[],
    )
    paid = Decimal(100 if status == PaymentStatus.PARTIAL else 0)
    shares = [("SELF_PAY", 6000), ("INSURANCE_TPA", 4000)] if split else [("SELF_PAY", 10000)]
    rows = [
        {
            "payer": name,
            "share_bps": bps,
            "paid": paid if name == "SELF_PAY" else Decimal(0),
            "credit": Decimal(0),
        }
        for name, bps in shares
    ]
    db = AsyncMock()
    db.scalar.return_value = None
    db.execute.side_effect = [Mock(mappings=list), Mock(mappings=lambda: rows)]
    monkeypatch.setattr(service, "present_bills", AsyncMock(return_value=[{}]))
    ledger = await service.detail(db, bill)
    payers = ledger["payers"]
    assert [p["allocated"] for p in payers] == ([300, 200] if split else [500])
    assert sum(p["paid"] for p in payers) == paid
    for p in payers:
        expected = 0 if status == PaymentStatus.CANCELLED else p["allocated"] - p["paid"]
        assert p["balance_due"] == expected
