"""Patient registration, private detail, and registry search contracts."""

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StrictBool,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Place = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Mobile = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[6-9][0-9]{9}$")]
Pin = Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]
Gender = Literal["MALE", "FEMALE", "OTHER", "UNDISCLOSED"]
AgeUnit = Literal["YEARS", "MONTHS", "DAYS"]
Channel = Literal["SMS", "WHATSAPP", "EMAIL"]
Membership = Literal["General (0%)", "Senior Citizen (10%)", "Staff (25%)", "Corporate", "Ayushman Bharat / PM-JAY"]
MEMBERSHIP_DISCOUNTS = {
    "General (0%)": Decimal(0), "Senior Citizen (10%)": Decimal(10), "Staff (25%)": Decimal(25),
    "Corporate": Decimal(0), "Ayushman Bharat / PM-JAY": Decimal(0),
}
PRIVACY_NOTICE_VERSION = "patient-registration-v1"
IST = timezone(timedelta(hours=5, minutes=30))


def registration_date() -> date:
    return datetime.now(IST).date()


def months_before(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def age_at(dob: date, today: date, unit: AgeUnit) -> int:
    if unit == "DAYS":
        return (today - dob).days
    months = (today.year - dob.year) * 12 + today.month - dob.month
    if dob.day > today.day:
        # The medical age rolls over on the last day of a shorter target month.
        months -= today.day != monthrange(today.year, today.month)[1]
    return months // 12 if unit == "YEARS" else months


class Address(BaseModel):
    address_line1: Text | None = None
    address_line2: Text | None = None
    city: Place | None = None
    district: Place | None = None
    state: Place | None = None
    pincode: Pin | None = None
    country: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None


class Guarantor(BaseModel):
    name: Text
    relationship: Place | None = None
    phone: Mobile | None = None
    address: Text | None = None
    employer: Text | None = None


class Insurance(BaseModel):
    insurer_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    tpa_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    policy_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    member_id: Text | None = None
    valid_until: date | None = None
    sum_insured: Decimal | None = Field(None, ge=0, max_digits=10, decimal_places=2)
    preauth_cap: Decimal | None = Field(None, ge=0, max_digits=10, decimal_places=2)


class EmergencyDetails(BaseModel):
    relationship: Place | None = None
    alternate_phone: Mobile | None = None
    address: Text | None = None


class AdditionalDemographics(BaseModel):
    ethnicity: Place | None = None
    race: Place | None = None


class PatientBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, hide_input_in_errors=True)

    first_name: Text | None = None
    last_name: Text | None = None
    date_of_birth: date | None = None
    date_of_birth_estimated: bool | None = None
    age: int | None = Field(None, ge=0, le=47500)
    age_unit: AgeUnit = "YEARS"
    gender: Gender | None = None
    phone: Mobile | None = None
    email: EmailStr | None = None
    address_line1: Text | None = None
    address_line2: Text | None = None
    city: Place | None = None
    state: Place | None = None
    district: Place | None = None
    pincode: Pin | None = None
    blood_group: str | None = Field(None, pattern=r"^(A|B|AB|O)[+-]$")
    emergency_contact_name: Text | None = None
    emergency_contact_phone: Mobile | None = None
    allergies: list[str] | None = None
    salutation: Literal["Mr", "Ms", "Mrs", "Dr"] | None = None
    middle_name: Text | None = None
    landline_number: str | None = Field(None, pattern=r"^[0-9]{6,13}$")
    secondary_number: Mobile | None = None
    country: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    membership_scheme: Membership | None = None
    staff_discount_code: str | None = Field(None, min_length=1, max_length=64)
    approve_staff_discount: StrictBool = False
    marital_status: Literal["Married", "Unmarried"] | None = None
    notifications_enabled: StrictBool | None = None
    notification_channels: list[Channel] | None = Field(None, max_length=3)
    employer_info: Text | None = None
    previous_last_name: Text | None = None
    occupation: Text | None = None
    pan_number: str | None = Field(None, pattern=r"^[A-Z]{5}[0-9]{4}[A-Z]$")
    is_dialysis_patient: bool | None = None
    permanent_address: Address | None = None
    guarantor_info: Guarantor | None = None
    insurance_info: Insurance | None = None
    emergency_details: EmergencyDetails | None = None
    additional_demographics: AdditionalDemographics | None = None
    abha_id: str | None = Field(None, pattern=r"^[0-9]{14}$")
    abha_address: str | None = Field(None, max_length=255, pattern=r"^[a-z0-9._-]+@[a-z0-9._-]+$")

    @field_validator("pan_number", "abha_id", "abha_address", "email", mode="before")
    @classmethod
    def clean_identifiers(cls, value, info):
        if not isinstance(value, str):
            return value
        value = value.strip()
        if info.field_name == "pan_number":
            value = value.upper()
        if info.field_name == "abha_id":
            value = value.replace("-", "")
        if info.field_name == "abha_address":
            value = value.lower()
        return value or None

    @model_validator(mode="after")
    def validate_age(self) -> Self:
        current = registration_date()
        if self.age is not None:
            limit = {"YEARS": 130, "MONTHS": 1560, "DAYS": 47500}[self.age_unit]
            if self.age > limit:
                raise ValueError("Age exceeds 130 years")
            if self.date_of_birth is None:
                if self.age_unit == "DAYS":
                    self.date_of_birth = current - timedelta(days=self.age)
                else:
                    self.date_of_birth = months_before(current, self.age * (12 if self.age_unit == "YEARS" else 1))
                self.date_of_birth_estimated = True
        if self.date_of_birth is not None:
            if self.date_of_birth > current or self.date_of_birth < months_before(current, 12*130):
                raise ValueError("Date of birth must be within the last 130 years")
            if self.age is not None and self.age != age_at(self.date_of_birth, current, self.age_unit):
                raise ValueError("Age and date of birth do not match")
        return self


class PatientCreate(PatientBase):
    first_name: Text
    last_name: Text
    gender: Gender
    no_mobile: StrictBool = False
    state: Place
    district: Place
    country: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] = "India"
    membership_scheme: Membership = "General (0%)"
    privacy_consent: StrictBool
    share_profile_id: UUID | None = None
    aadhaar_number: str | None = Field(None, pattern=r"^[0-9]{12}$")

    @model_validator(mode="after")
    def require_registration_details(self) -> Self:
        if self.no_mobile == bool(self.phone):
            raise ValueError("Enter a mobile number or confirm no mobile is available")
        if self.no_mobile and set(self.notification_channels or []) & {"SMS", "WHATSAPP"}:
            raise ValueError("Mobile notifications require a mobile number")
        if not self.privacy_consent:
            raise ValueError("Confirm the registration privacy notice before saving")
        if self.date_of_birth is None:
            raise ValueError("Enter a date of birth or age")
        if self.membership_scheme == "Senior Citizen (10%)" and (
            self.date_of_birth_estimated or age_at(self.date_of_birth, registration_date(), "YEARS") < 60
        ):
            raise ValueError("Senior discount requires an exact date of birth and age 60 or older")
        if self.notifications_enabled and not self.notification_channels:
            raise ValueError("Choose a notification channel before opting in")
        if self.notifications_enabled and "EMAIL" in (self.notification_channels or []) and not self.email:
            raise ValueError("An email address is required for email notifications")
        return self


class PatientUpdate(PatientBase):
    @model_validator(mode="after")
    def preserve_required_values(self) -> Self:
        required = {"first_name", "last_name", "date_of_birth", "phone", "gender", "country", "membership_scheme"}
        if any(getattr(self, key) is None for key in self.model_fields_set & required):
            raise ValueError("Required patient fields cannot be cleared")
        return self


class PatientSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    registration_number: str
    abha_id: str | None = None
    abha_address: str | None = None
    abha_kyc_status: str | None = "UNVERIFIED"
    abha_verified_at: datetime | None = None
    first_name: str
    middle_name: str | None = None
    last_name: str
    date_of_birth: date
    date_of_birth_estimated: bool = False
    gender: str
    phone: str | None = None
    email: str | None = None
    city: str | None = None
    state: str | None = None
    blood_group: str | None = None
    allergies: list[str] | None = None
    created_at: datetime
    membership_scheme: str = "General (0%)"
    membership_discount_percent: Decimal = Decimal(0)
    membership_review_required: bool = False
    is_dialysis_patient: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def uhid(self) -> str:
        return self.registration_number


class PatientResponse(PatientSummary):
    salutation: str | None = None
    landline_number: str | None = None
    secondary_number: str | None = None
    country: str = "India"
    district: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    pincode: str | None = None
    marital_status: str | None = None
    notifications_enabled: bool = False
    notification_channels: list[Channel] = Field(default_factory=list)
    employer_info: str | None = None
    previous_last_name: str | None = None
    occupation: str | None = None
    pan_number: str | None = None
    permanent_address: Address | None = None
    guarantor_info: Guarantor | None = None
    insurance_info: Insurance | None = None
    emergency_contact_name: str | None = None
    emergency_contact_phone: str | None = None
    emergency_details: EmergencyDetails | None = None
    additional_demographics: AdditionalDemographics | None = None


class PatientSearchParams(BaseModel):
    query: str | None = Field(None, max_length=150)
    abha_id: str | None = Field(None, max_length=255)
    phone: str | None = Field(None, max_length=18)
    registration_number: str | None = Field(None, max_length=50)


class PatientListResponse(BaseModel):
    items: list[PatientSummary]
    total: int
    page: int
    page_size: int


class PatientPhoto(BaseModel):
    url: str
    expires_in: int


class PatientShareLookup(BaseModel):
    share_id: UUID | None = None
    abha_address: str | None = Field(None, max_length=255, pattern=r"^[A-Za-z0-9._-]+@[A-Za-z0-9._-]+$")

    @model_validator(mode="after")
    def choose_profile(self) -> Self:
        if bool(self.share_id) == bool(self.abha_address):
            raise ValueError("Choose one shared profile or ABHA address")
        return self
