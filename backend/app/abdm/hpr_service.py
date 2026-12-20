"""Professional readback uses verified registration and council, never a generated identity."""
from typing import Literal

from fastapi import HTTPException

from app.abdm.m4_registry import Code, Evidence, Name, binding, one, parse


class HPRProfile(Evidence):
    hpr_id: Code
    name: Name
    registration_number: Code
    council: Code
    qualification: Name
    speciality: Name | None = None
    status: Literal["VERIFIED", "PENDING", "REJECTED", "SUSPENDED", "INACTIVE"]
    verified: bool

    @property
    def is_verified(self) -> bool:
        return self.status == "VERIFIED" and self.verified


class HPRService:
    async def verify_doctor(self, registration_number: str, council: str) -> HPRProfile:
        result = await binding().call("professional.lookup", registrationNumber=registration_number, council=council)
        profile = one(HPRProfile, result)
        if profile.registration_number != registration_number or profile.council != council:
            raise HTTPException(409, "Professional registration mismatch")
        return profile

    async def search_professional(self, query: str) -> list[HPRProfile]:
        result = await binding().call("professional.search", query=query, page=1, size=10)
        items = result.get("items")
        if not isinstance(items, list) or len(items) > 10:
            raise HTTPException(502, "Invalid professional search response")
        return [parse(HPRProfile, item) for item in items]


hpr_service = HPRService()

