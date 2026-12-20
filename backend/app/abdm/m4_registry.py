"""Internal M4 adapter contract. No registry credentials or network transport ship in this stage."""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from app.core.tenant_context import current_hospital

Code = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100, pattern=r"^\S+$")]
Name = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=255)]


class Evidence(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


@dataclass(frozen=True)
class Binding:
    hospital: str
    mode: str
    facility: str
    bridge: str
    hip: str | None
    hiu: str | None
    exchange: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]

    async def call(self, operation: str, **fields: Any) -> dict:
        request_id = str(uuid4())
        try:
            result = await self.exchange(operation, {"requestId": request_id, **fields})
        except (OSError, httpx.HTTPError, ValueError):
            raise HTTPException(503, "Registry unavailable. No confirmation received.") from None
        if (not isinstance(result, dict) or result.get("requestId") != request_id
                or result.get("success") is not True or result.get("error") or result.get("errors")
                or result.get("simulated") or result.get("mode") != self.mode
                or result.get("bridgeId") != self.bridge or result.get("hospitalId") != self.hospital):
            raise HTTPException(502, "Unconfirmed registry response")
        return result


def connector_for(hospital: str, mode: str) -> Binding | None:
    """Only tests inject a normalized connector. Live trust and wire mapping await validation."""
    return None


def binding() -> Binding:
    hospital = current_hospital.get() or {}
    hid, mode = str(hospital.get("hospital_id") or ""), hospital.get("abdm_env")
    if not hid or mode not in ("SANDBOX", "PRODUCTION"):
        raise HTTPException(403, "Registry verification unavailable for this hospital")
    adapter = connector_for(hid, mode)
    if adapter is None:
        raise HTTPException(503, "Registry connection is unavailable")
    if (adapter.hospital != hid or adapter.mode != mode or not adapter.bridge.strip()
            or not adapter.facility.strip() or hospital.get("hfr_facility_id") != adapter.facility
            or hospital.get("hip_id") != adapter.hip or hospital.get("hiu_id") != adapter.hiu):
        raise HTTPException(403, "Registry ownership mismatch")
    return adapter


def parse[T: BaseModel](model: type[T], raw: Any) -> T:
    try:
        return model.model_validate(raw)
    except ValidationError:
        raise HTTPException(502, "Incomplete or unknown registry evidence") from None


def one[T: BaseModel](model: type[T], result: dict) -> T:
    items = result.get("items")
    if not isinstance(items, list):
        raise HTTPException(502, "Invalid registry list")
    if not items:
        raise HTTPException(404, "No matching registry record")
    if len(items) != 1 or result.get("total") != 1 or type(result["total"]) is not int:
        raise HTTPException(409, "Ambiguous registry match")
    return parse(model, items[0])
