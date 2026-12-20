"""Fail closed on documents that cannot be attributed to the authorized patient and HIP."""
import hashlib
import json
from datetime import datetime
from html.parser import HTMLParser
from typing import Any

from cryptography.exceptions import InvalidTag
from pydantic import BaseModel, ConfigDict

from app.abdm.client import ABDMError
from app.abdm.fidelius import FideliusKeyPair, decrypt_fhir_bundle
from app.abdm.m2_delivery import validate_keys
from app.utils.fhir import parse_fhir_bundle_to_timeline

PROFILES = {"PrescriptionRecord": "Prescription", "OPConsultRecord": "OPConsultation",
            "DischargeSummaryRecord": "DischargeSummary", "DiagnosticReportRecord": "DiagnosticReport"}
ROOT = "https://nrces.in/ndhm/fhir/r4/StructureDefinition/"


class Narrative(HTMLParser):
    """Extract inert text from the supported section markup. Never send XHTML to React."""
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in {"div", "p", "ul", "li", "br", "b", "strong", "em", "span", "ol"}:
            raise ValueError

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


class Projection(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    bundle_id: str
    date: str
    document_type: str
    facility_name: str
    practitioner_name: str
    diagnoses: list[str]
    medications: list[dict[str, str]]
    diagnostic_reports: list[dict[str, str]]
    observations: list[dict[str, str | float | None]]
    notes: list[str]


def _one(resources: list[dict], kind: str) -> dict:
    item, = [r for r in resources if r["resourceType"] == kind]
    return item


def _identifier(resource: dict, system: str) -> str:
    value, = [i["value"] for i in resource["identifier"] if i.get("system") == system]
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _project(bundle: dict, identity: dict, detail: dict, context: str) -> dict[str, Any]:
    if (bundle["resourceType"] != "Bundle" or bundle["type"] != "document"
            or not isinstance(bundle["id"], str) or not bundle["id"].strip()
            or ROOT + "DocumentBundle" not in bundle["meta"]["profile"]):
        raise ValueError
    resources = [entry["resource"] for entry in bundle["entry"]]
    by_url = {item["fullUrl"]: item["resource"] for item in bundle["entry"]}
    comp = _one(resources, "Composition")
    patient = _one(resources, "Patient")
    org = _one(resources, "Organization")
    encounter = _one(resources, "Encounter")
    patient_refs = {c["patientReference"] for c in detail["careContexts"] if c["careContextReference"] == context}
    if (comp is not resources[0] or comp["status"] != "final" or len(by_url) != len(resources)
            or by_url[comp["subject"]["reference"]] is not patient
            or by_url[comp["encounter"]["reference"]] is not encounter
            or patient_refs != {patient["id"]} or context != encounter["id"]
            or by_url[comp["custodian"]["reference"]] is not org
            or _identifier(org, "https://facility.ndhm.gov.in") != detail["hip"]["id"]
            or _identifier(patient, "https://healthid.ndhm.gov.in") != identity["number"]):
        raise ValueError
    for r in resources:
        if "subject" in r and by_url[r["subject"]["reference"]] is not patient:
            raise ValueError
    profile, = comp["meta"]["profile"]
    record_type = PROFILES[profile.removeprefix(ROOT)]
    dates = detail["permission"]["dateRange"]
    if (not profile.startswith(ROOT) or record_type not in detail["hiTypes"]
            or (record_type == "Prescription" and not any(r["resourceType"] == "MedicationRequest" for r in resources))
            or (record_type == "DiagnosticReport" and not any(r["resourceType"] == "DiagnosticReport" for r in resources))
            or not datetime.fromisoformat(dates["from"]) <= datetime.fromisoformat(comp["date"])
            <= datetime.fromisoformat(dates["to"])):
        raise ValueError
    # Only expose resources reachable from this Composition. Never render supplied XHTML.
    visited: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            if "reference" in value:
                target = value["reference"]
                if target not in visited:
                    visited.add(target)
                    visit(by_url[target])
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(comp)
    if set(by_url) - visited - {bundle["entry"][0]["fullUrl"]}:
        raise ValueError
    author = by_url[comp["author"][0]["reference"]]
    if author["resourceType"] != "Practitioner":
        raise ValueError
    result = parse_fhir_bundle_to_timeline(bundle)
    notes = []
    for section in comp["section"]:
        if "text" in section:
            narrative = Narrative()
            narrative.feed(section["text"]["div"])
            narrative.close()
            notes.extend(narrative.parts)
    result.update(document_type=record_type, practitioner_name=author["name"][0]["text"], notes=notes)
    return Projection.model_validate(result).model_dump()


def receive_page(body: dict, pair: FideliusKeyPair, identity: dict, detail: dict) -> dict:
    try:
        entry, = body["entries"]
        context = entry["careContextReference"]
        if (entry["media"] != "application/fhir+json" or not isinstance(entry["content"], str)
                or not 0 < len(entry["content"]) <= 4_000_000
                or context not in {c["careContextReference"] for c in detail["careContexts"]}):
            raise ValueError
        validate_keys(body["keyMaterial"])
        plaintext = decrypt_fhir_bundle(entry["content"], body["keyMaterial"], pair)
        # MD5 is only the legacy transfer checksum. Authentication relies on peer proof and GCM.
        if hashlib.md5(plaintext.encode(), usedforsecurity=False).hexdigest() != entry["checksum"]:
            raise ValueError
        result = _project(json.loads(plaintext), identity, detail, context)
        result.update(care_context_reference=context, hip_id=detail["hip"]["id"])
        json.dumps(result, allow_nan=False)
        return result
    except (KeyError, AttributeError, ValueError, TypeError, InvalidTag, IndexError, RecursionError, OverflowError):
        raise ABDMError("Unverified or out-of-scope HIU document", http_status=422) from None
