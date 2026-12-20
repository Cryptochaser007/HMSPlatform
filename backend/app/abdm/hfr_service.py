"""Health facility verification. Only an exact registry match can be active."""
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from app.abdm.m4_registry import Code, Evidence, Name, binding, one


class HFRProfile(Evidence):
    facility_id: Code
    name: Name
    facility_type: Code
    address: Name
    ownership: Code
    specialities: list[Name] = Field(default_factory=list)
    services: list[Name] = Field(default_factory=list)
    status: Literal["ACTIVE", "INACTIVE", "SUSPENDED", "DRAFT", "SUBMITTED"]
    verified: bool

    @property
    def is_active(self) -> bool:
        return self.status == "ACTIVE" and self.verified


class HFRService:
    async def get_facility_profile(self, facility_id: str) -> HFRProfile:
        connector = binding()
        if facility_id != connector.facility:
            raise HTTPException(403, "Facility is outside this hospital")
        result = await connector.call("facility.search", facilityId=facility_id, page=1, size=10)
        profile = one(HFRProfile, result)
        if profile.facility_id != connector.facility:
            raise HTTPException(409, "Facility identity mismatch")
        return profile


hfr_service = HFRService()

