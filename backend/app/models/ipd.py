"""IPD workflow states shared by the API and service layer."""

from enum import StrEnum


class Payer(StrEnum):
    SELF_PAY = "SELF_PAY"
    INSURANCE_TPA = "INSURANCE_TPA"
    CORPORATE = "CORPORATE"


class DoseType(StrEnum):
    SCHEDULED = "SCHEDULED"
    IV_DRIP = "IV_DRIP"
    STAT = "STAT"


class DoseOutcome(StrEnum):
    GIVEN = "GIVEN"
    MISSED = "MISSED"
    HELD = "HELD"
    REFUSED = "REFUSED"


class HousekeepingState(StrEnum):
    HOUSEKEEPING = "HOUSEKEEPING"
    CLEANING = "CLEANING"
    COMPLETE = "COMPLETE"


class PreauthStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    CLOSED = "CLOSED"


DEFAULT_TEMPLATES = (
    "General Medicine",
    "Cardiology",
    "Orthopedics",
    "Obstetrics & Gynecology",
)
