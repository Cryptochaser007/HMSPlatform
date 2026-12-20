"""FHIR R4 resource generators conforming to ABDM national health data profiles."""

import uuid
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any
from xml.etree.ElementTree import Element, SubElement, tostring


def _identifier_type(code: str, display: str) -> dict[str, Any]:
    return {"coding": [{
        "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
        "code": code,
        "display": display,
    }]}


def build_patient_resource(
    patient_id: str,
    name: str,
    gender: str,
    dob: str | None,
    phone: str | None = None,
    abha_id: str | None = None,
    *,
    uhid: str | None = None,
    hospital_id: str | None = None,
) -> dict[str, Any]:
    """Build FHIR R4 Patient resource under ABDM Patient profile."""
    resource: dict[str, Any] = {
        "resourceType": "Patient",
        "id": patient_id,
        "meta": {
            "versionId": "1",
            "lastUpdated": datetime.now(UTC).isoformat(),
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/Patient"],
        },
        "identifier": [],
        "name": [
            {
                "text": name,
            }
        ],
        "gender": gender.lower() if gender in ("MALE", "FEMALE", "OTHER") else "unknown",
    }
    if dob:
        resource["birthDate"] = dob

    if uhid and hospital_id:
        resource["identifier"].append({
            "type": _identifier_type("MR", "Medical record number"),
            "system": f"https://hms.local/hospitals/{hospital_id}/identifiers/uhid",
            "value": uhid,
        })

    if abha_id:
        resource["identifier"].append({
            "type": {
                "coding": [
                    {
                        "system": "https://nrces.in/ndhm/fhir/r4/CodeSystem/ndhm-identifier-type-code",
                        "code": "ABHA",
                        "display": "Ayushman Bharat Health Account",
                    }
                ]
            },
            "system": "https://healthid.ndhm.gov.in",
            "value": abha_id,
        })

    if phone:
        resource["telecom"] = [
            {"system": "phone", "value": phone, "use": "mobile"}
        ]

    return resource


def build_encounter_resource(
    encounter_id: str,
    patient_id: str,
    doctor_id: str,
    status: str,
    encounter_type: str,
    start_time: str,
    end_time: str | None = None,
) -> dict[str, Any]:
    """Build FHIR R4 Encounter resource."""
    return {
        "resourceType": "Encounter",
        "id": encounter_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/Encounter"]
        },
        "status": "finished" if status == "COMPLETED" else "in-progress",
        "class": {
            "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
            "code": "AMB" if encounter_type == "OPD" else "IMP",
            "display": "ambulatory" if encounter_type == "OPD" else "inpatient encounter",
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "participant": [
            {
                "individual": {"reference": f"Practitioner/{doctor_id}"}
            }
        ],
        "period": {
            "start": start_time,
            "end": end_time or start_time,
        },
    }


def build_condition_resource(
    condition_id: str,
    patient_id: str,
    encounter_id: str,
    icd_code: str,
    display_name: str,
) -> dict[str, Any]:
    """Build FHIR R4 Condition resource for diagnosis with ICD-10."""
    return {
        "resourceType": "Condition",
        "id": condition_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/Condition"]
        },
        "clinicalStatus": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                    "code": "active",
                    "display": "Active",
                }
            ]
        },
        "code": {
            "coding": [
                {
                    "system": "http://hl7.org/fhir/sid/icd-10",
                    "code": icd_code,
                    "display": display_name,
                }
            ],
            "text": display_name,
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "encounter": {"reference": f"Encounter/{encounter_id}"},
        "recordedDate": datetime.now(UTC).isoformat(),
    }


def build_observation_resource(
    observation_id: str,
    patient_id: str,
    encounter_id: str,
    code: str,
    display: str,
    value: float,
    unit: str,
) -> dict[str, Any]:
    """Build FHIR R4 Observation resource (e.g. LOINC coded vitals)."""
    return {
        "resourceType": "Observation",
        "id": observation_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/Observation"]
        },
        "status": "final",
        "category": [
            {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                        "code": "vital-signs",
                        "display": "Vital Signs",
                    }
                ]
            }
        ],
        "code": {
            "coding": [
                {
                    "system": "http://loinc.org",
                    "code": code,
                    "display": display,
                }
            ],
            "text": display,
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "encounter": {"reference": f"Encounter/{encounter_id}"},
        "effectiveDateTime": datetime.now(UTC).isoformat(),
        "valueQuantity": {
            "value": value,
            "unit": unit,
            "system": "http://unitsofmeasure.org",
            "code": unit,
        },
    }


def build_medication_request(
    med_id: str,
    patient_id: str,
    doctor_id: str,
    encounter_id: str,
    medication_name: str,
    dosage: str,
    frequency: str,
    duration_days: int,
    snomed_ct_code: str | None = None,
    additional_instructions: list[str] | None = None,
    authored_on: str | None = None,
    quantity: int | None = None,
    route: str | None = None,
    substitutable: bool | None = None,
) -> dict[str, Any]:
    """Build FHIR R4 MedicationRequest resource."""
    return {
        "resourceType": "MedicationRequest",
        "id": med_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/MedicationRequest"]
        },
        "status": "active",
        "intent": "order",
        "medicationCodeableConcept": {
            "text": medication_name,
            **({"coding": [{"system": "http://snomed.info/sct", "code": snomed_ct_code,
                           "display": medication_name}]} if snomed_ct_code else {}),
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "encounter": {"reference": f"Encounter/{encounter_id}"},
        "authoredOn": authored_on or datetime.now(UTC).isoformat(),
        "requester": {"reference": f"Practitioner/{doctor_id}"},
        **({"dispenseRequest": {"quantity": {"value": quantity}}} if quantity is not None else {}),
        **({"substitution": {"allowedBoolean": substitutable}} if substitutable is not None else {}),
        "dosageInstruction": [
            {
                "text": f"{dosage} {frequency} for {duration_days} days",
                "timing": {"code": {"text": frequency}},
                **({"route": {"text": route}} if route else {}),
                **({"additionalInstruction": [{"text": value} for value in additional_instructions]}
                   if additional_instructions else {}),
            }
        ],
    }


def build_composition(
    composition_id: str,
    patient_id: str,
    encounter_id: str,
    doctor_id: str,
    title: str,
    section_entries: list[dict[str, str]],
) -> dict[str, Any]:
    """Build FHIR R4 Composition resource organizing clinical document sections."""
    return {
        "resourceType": "Composition",
        "id": composition_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/OPConsultRecord"]
        },
        "status": "final",
        "type": {
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "371530004",
                    "display": "Clinical consultation report",
                }
            ],
            "text": title,
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "encounter": {"reference": f"Encounter/{encounter_id}"},
        "date": datetime.now(UTC).isoformat(),
        "author": [{"reference": f"Practitioner/{doctor_id}"}],
        "title": title,
        "section": [
            {
                "title": entry["title"],
                "entry": [{"reference": entry["reference"]}],
            }
            for entry in section_entries
        ],
    }


def build_bundle(resources: list[dict[str, Any]], bundle_type: str = "document") -> dict[str, Any]:
    """Assemble a standard FHIR R4 Bundle containing given resources."""
    bundle_id = str(uuid.uuid4())
    return {
        "resourceType": "Bundle",
        "id": bundle_id,
        "meta": {
            "versionId": "1",
            "lastUpdated": datetime.now(UTC).isoformat(),
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/DocumentBundle"],
        },
        "identifier": {
            "system": "https://hms.local/bundle",
            "value": bundle_id,
        },
        "type": bundle_type,
        "timestamp": datetime.now(UTC).isoformat(),
        "entry": [
            {
                "fullUrl": f"urn:uuid:{r.get('id', str(uuid.uuid4()))}",
                "resource": r,
            }
            for r in resources
        ],
    }


def build_practitioner_resource(
    practitioner_id: str,
    name: str,
    registration_number: str | None = None,
) -> dict[str, Any]:
    """Build NRCeS FHIR R4 Practitioner resource."""
    resource: dict[str, Any] = {
        "resourceType": "Practitioner",
        "id": practitioner_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/Practitioner"]
        },
        "name": [{"text": name}],
    }
    if registration_number:
        resource["identifier"] = [
            {
                "type": _identifier_type("MD", "Medical License number"),
                "system": "https://doctor.ndhm.gov.in",
                "value": registration_number,
            }
        ]
    return resource


def build_organization_resource(
    org_id: str,
    name: str,
    hfr_id: str | None = None,
) -> dict[str, Any]:
    """Build NRCeS FHIR R4 Organization resource."""
    return {
        "resourceType": "Organization",
        "id": org_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/Organization"]
        },
        "identifier": [
            {
                **({"type": _identifier_type("PRN", "Provider number")} if hfr_id else {}),
                "system": "https://facility.ndhm.gov.in",
                "value": hfr_id or org_id,
            }
        ],
        "name": name,
    }


def build_diagnostic_report_resource(
    report_id: str,
    patient_id: str,
    encounter_id: str,
    title: str,
    conclusion: str,
    observation_ids: list[str],
    issued: str | None = None,
) -> dict[str, Any]:
    """Build NRCeS FHIR R4 DiagnosticReportLab resource."""
    return {
        "resourceType": "DiagnosticReport",
        "id": report_id,
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/DiagnosticReportLab"]
        },
        "status": "final",
        "category": [
            {
                "coding": [
                    {
                        "system": "http://snomed.info/sct",
                        "code": "4241000179101",
                        "display": "Laboratory report",
                    }
                ]
            }
        ],
        "code": {"text": title},
        "subject": {"reference": f"Patient/{patient_id}"},
        "encounter": {"reference": f"Encounter/{encounter_id}"},
        "issued": issued or datetime.now(UTC).isoformat(),
        "result": [{"reference": f"Observation/{oid}"} for oid in observation_ids],
        "conclusion": conclusion,
    }


def build_op_consult_bundle(
    *,
    patient: dict[str, Any],
    practitioner: dict[str, Any],
    organization: dict[str, Any],
    encounter: dict[str, Any],
    conditions: list[dict[str, Any]] | None = None,
    observations: list[dict[str, Any]] | None = None,
    medications: list[dict[str, Any]] | None = None,
    chief_complaint: str | None = None,
    additional_practitioners: list[dict[str, Any]] | None = None,
    authored_on: str | None = None,
    soap: list[tuple[str, str | None]] | None = None,
) -> dict[str, Any]:
    """Assemble an NRCeS-compliant FHIR R4 OPConsultRecord Document Bundle."""
    conditions = conditions or []
    observations = observations or []
    medications = medications or []

    sections: list[dict[str, Any]] = []
    if conditions:
        sections.append(
            {
                "title": "Chief complaints and Diagnosis",
                "code": {
                    "coding": [
                        {
                            "system": "http://snomed.info/sct",
                            "code": "422843007",
                            "display": "Chief complaint section",
                        }
                    ]
                },
                "entry": [{"reference": f"Condition/{c['id']}"} for c in conditions],
            }
        )
    if observations:
        sections.append(
            {
                "title": "Physical Examination & Vitals",
                "code": {
                    "coding": [
                        {
                            "system": "http://snomed.info/sct",
                            "code": "425044008",
                            "display": "Physical exam section",
                        }
                    ]
                },
                "entry": [{"reference": f"Observation/{o['id']}"} for o in observations],
            }
        )
    if medications:
        sections.append(
            {
                "title": "Medications",
                "code": {
                    "coding": [
                        {
                            "system": "http://snomed.info/sct",
                            "code": "721912009",
                            "display": "Medication summary document",
                        }
                    ]
                },
                "entry": [{"reference": f"MedicationRequest/{m['id']}"} for m in medications],
            }
        )

    composition: dict[str, Any] = {
        "resourceType": "Composition",
        "id": str(uuid.uuid4()),
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/OPConsultRecord"]
        },
        "status": "final",
        "type": {
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "371530004",
                    "display": "Clinical consultation report",
                }
            ],
            "text": chief_complaint or "OP Consultation Record",
        },
        "subject": {"reference": f"Patient/{patient['id']}"},
        "encounter": {"reference": f"Encounter/{encounter['id']}"},
        "date": datetime.now(UTC).isoformat(),
        "author": [{"reference": f"Practitioner/{practitioner['id']}"}],
        "custodian": {"reference": f"Organization/{organization['id']}"},
        "title": "OP Consultation Record",
        "section": sections,
    }

    resources = [
        composition,
        patient,
        practitioner,
        *(additional_practitioners or []),
        organization,
        encounter,
        *conditions,
        *observations,
        *medications,
    ]
    if authored_on:
        composition["date"] = authored_on
    if soap:
        composition["section"].append({"title": "Consultation note",
                                       "text": _generated_narrative("SOAP", soap)})
    bundle = build_bundle(deepcopy(resources), bundle_type="document")
    _bind_document_references(bundle)
    _add_document_narratives(bundle, soap)
    return bundle


def build_prescription_bundle(
    *,
    patient: dict[str, Any],
    practitioner: dict[str, Any],
    organization: dict[str, Any],
    encounter: dict[str, Any],
    medications: list[dict[str, Any]],
    encounter_practitioner: dict[str, Any] | None = None,
    authored_on: str | None = None,
) -> dict[str, Any]:
    """Assemble an NRCeS-compliant FHIR R4 PrescriptionRecord Document Bundle."""
    composition = {
        "resourceType": "Composition",
        "id": str(uuid.uuid4()),
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/PrescriptionRecord"]
        },
        "status": "final",
        "type": {
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "440545006",
                    "display": "Prescription record",
                }
            ],
            "text": "Prescription Record",
        },
        "subject": {"reference": f"Patient/{patient['id']}"},
        "encounter": {"reference": f"Encounter/{encounter['id']}"},
        "date": authored_on or datetime.now(UTC).isoformat(),
        "author": [{"reference": f"Practitioner/{practitioner['id']}"}],
        "custodian": {"reference": f"Organization/{organization['id']}"},
        "title": "Prescription Record",
        "section": [
            {
                "title": "Prescription",
                "entry": [{"reference": f"MedicationRequest/{m['id']}"} for m in medications],
            }
        ],
    }
    resources = [composition, patient, practitioner, organization, encounter, *medications]
    if encounter_practitioner and encounter_practitioner["id"] != practitioner["id"]:
        resources.append(encounter_practitioner)
    bundle = build_bundle(deepcopy(resources), bundle_type="document")
    _bind_document_references(bundle)
    _add_document_narratives(bundle)
    return bundle


def _generated_narrative(
    heading: str, fields: list[tuple[str, str | None]], items: list[str] | None = None,
) -> dict[str, str]:
    div = Element("div", {"xmlns": "http://www.w3.org/1999/xhtml"})
    SubElement(div, "p").text = heading
    for label, value in fields:
        if value:
            SubElement(div, "p").text = f"{label}: {value}"
    if items:
        listing = SubElement(div, "ul")
        for item in items:
            SubElement(listing, "li").text = item
    return {"status": "generated", "div": tostring(div, encoding="unicode")}


def _narrative_identifier(resource: dict[str, Any], type_code: str) -> str | None:
    return next((identifier["value"] for identifier in resource.get("identifier", [])
                 if any(coding.get("code") == type_code for coding in identifier.get("type", {}).get("coding", []))), None)


def _add_document_narratives(bundle: dict[str, Any], fields: list[tuple[str, str | None]] | None = None) -> None:
    """Summarize the data already present in the prescription document."""
    entries = {entry["fullUrl"]: entry["resource"] for entry in bundle["entry"]}
    composition = bundle["entry"][0]["resource"]
    patient = entries[composition["subject"]["reference"]]
    prescriber = entries[composition["author"][0]["reference"]]
    hospital = entries[composition["custodian"]["reference"]]
    encounter = entries[composition["encounter"]["reference"]]
    patient_name = patient["name"][0]["text"]
    prescriber_name = prescriber["name"][0]["text"]
    uhid = _narrative_identifier(patient, "MR")
    hospital_name = hospital.get("name")

    patient.setdefault("text", _generated_narrative("Patient", [
        ("Name", patient_name), ("UHID", uhid), ("Date of birth", patient.get("birthDate")),
    ]))
    hospital.setdefault("text", _generated_narrative("Facility", [
        ("Name", hospital_name), ("HFR facility ID", _narrative_identifier(hospital, "PRN")),
    ]))
    for resource in entries.values():
        if resource["resourceType"] == "Practitioner":
            resource.setdefault("text", _generated_narrative("Practitioner", [
                ("Name", resource["name"][0]["text"]),
                ("Medical registration number", _narrative_identifier(resource, "MD")),
            ]))

    attending = entries[encounter["participant"][0]["individual"]["reference"]]
    period = encounter.get("period", {})
    encounter.setdefault("text", _generated_narrative("Encounter", [
        ("Patient", patient_name), ("Type", encounter.get("class", {}).get("display")),
        ("Attending practitioner", attending["name"][0]["text"]),
        ("Start", period.get("start")), ("End", period.get("end")),
    ]))

    prescribed = []
    for medication in entries.values():
        kind = medication["resourceType"]
        if kind in ("Observation", "Condition"):
            amount = medication.get("valueQuantity")
            quantity = f"{amount['value']} {amount['unit']}" if amount else None
            medication["text"] = _generated_narrative(kind, [("Finding", medication["code"].get("text")),
                                                           ("Value", quantity)])
        if kind != "MedicationRequest":
            continue
        product = medication["medicationCodeableConcept"]
        medicine = product.get("text") or next((code.get("display") for code in product.get("coding", [])), None)
        directions = []
        for dosage in medication.get("dosageInstruction", []):
            direction = dosage.get("text") or dosage.get("timing", {}).get("code", {}).get("text")
            if direction:
                directions.append(direction)
            if dosage.get("route", {}).get("text"):
                directions.append("Route: " + dosage["route"]["text"])
            directions.extend(extra["text"] for extra in dosage.get("additionalInstruction", []) if extra.get("text"))
        if "dispenseRequest" in medication:
            directions.append("Quantity: " + str(medication["dispenseRequest"]["quantity"]["value"]))
        if "substitution" in medication:
            directions.append("Substitution allowed" if medication["substitution"]["allowedBoolean"]
                              else "Substitution prohibited")
        requester = entries[medication["requester"]["reference"]]
        medication.setdefault("text", _generated_narrative("Medication request", [
            ("Medicine", medicine), ("Patient", patient_name),
            ("Prescribing practitioner", requester["name"][0]["text"]),
        ], directions))
        prescribed.append(". ".join(part for part in [medicine, *directions] if part))

    composition["text"] = _generated_narrative(composition["title"], [
        ("Patient", patient_name), ("UHID", uhid), ("Prescribing practitioner", prescriber_name),
        ("Facility", hospital_name), ("Prescription date" if composition["title"].startswith("Prescription") else "Record date", composition["date"]),
        *(fields or []),
    ], prescribed)


def _bind_document_references(bundle: dict[str, Any]) -> None:
    """Bind a reference to its entry URI and target resource type."""
    full_urls = {}
    for entry in bundle["entry"]:
        resource = entry["resource"]
        identity = f"{resource['resourceType']}/{resource['id']}"
        try:
            resolved_id = uuid.UUID(resource["id"])
        except ValueError:
            resolved_id = uuid.uuid5(uuid.UUID(bundle["id"]), identity)
        entry["fullUrl"] = full_urls[identity] = f"urn:uuid:{resolved_id}"

    def bind(value: Any) -> None:
        if isinstance(value, dict):
            reference = value.get("reference")
            if isinstance(reference, str):
                if reference not in full_urls:
                    raise ValueError("FHIR document is missing a referenced resource")
                value["reference"] = full_urls[reference]
                value["type"] = reference.split("/", 1)[0]
            for child in value.values():
                bind(child)
        elif isinstance(value, list):
            for child in value:
                bind(child)

    for entry in bundle["entry"]:
        bind(entry["resource"])


def build_diagnostic_report_bundle(
    *,
    patient: dict[str, Any],
    practitioner: dict[str, Any],
    organization: dict[str, Any],
    encounter: dict[str, Any],
    report: dict[str, Any],
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble an NRCeS-compliant FHIR R4 DiagnosticReportRecord Document Bundle."""
    composition = {
        "resourceType": "Composition",
        "id": str(uuid.uuid4()),
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/DiagnosticReportRecord"]
        },
        "status": "final",
        "type": {
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "721981007",
                    "display": "Diagnostic studies report",
                }
            ],
            "text": "Diagnostic Report",
        },
        "subject": {"reference": f"Patient/{patient['id']}"},
        "encounter": {"reference": f"Encounter/{encounter['id']}"},
        "date": datetime.now(UTC).isoformat(),
        "author": [{"reference": f"Practitioner/{practitioner['id']}"}],
        "custodian": {"reference": f"Organization/{organization['id']}"},
        "title": "Diagnostic Report",
        "section": [
            {
                "title": "Diagnostic Reports",
                "entry": [{"reference": f"DiagnosticReport/{report['id']}"}],
            }
        ],
    }
    return build_bundle(
        [composition, patient, practitioner, organization, encounter, report, *observations],
        bundle_type="document",
    )


def build_discharge_summary_bundle(
    *,
    patient: dict[str, Any],
    practitioner: dict[str, Any],
    organization: dict[str, Any],
    encounter: dict[str, Any],
    conditions: list[dict[str, Any]] | None = None,
    medications: list[dict[str, Any]] | None = None,
    summary_text: str = "Patient discharged in stable condition.",
) -> dict[str, Any]:
    """Assemble an NRCeS-compliant FHIR R4 DischargeSummaryRecord Document Bundle."""
    conditions = conditions or []
    medications = medications or []

    composition: dict[str, Any] = {
        "resourceType": "Composition",
        "id": str(uuid.uuid4()),
        "meta": {
            "profile": ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/DischargeSummaryRecord"]
        },
        "status": "final",
        "type": {
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "373942005",
                    "display": "Discharge summary",
                }
            ],
            "text": "Discharge Summary",
        },
        "subject": {"reference": f"Patient/{patient['id']}"},
        "encounter": {"reference": f"Encounter/{encounter['id']}"},
        "date": datetime.now(UTC).isoformat(),
        "author": [{"reference": f"Practitioner/{practitioner['id']}"}],
        "custodian": {"reference": f"Organization/{organization['id']}"},
        "title": "Discharge Summary",
        "section": [
            {
                "title": "Hospital Course & Summary",
                "text": {"status": "generated", "div": f"<div>{summary_text}</div>"},
                "entry": [{"reference": f"Condition/{c['id']}"} for c in conditions],
            },
            {
                "title": "Discharge Medications",
                "entry": [{"reference": f"MedicationRequest/{m['id']}"} for m in medications],
            },
        ],
    }
    composition["section"][0]["text"]["div"] = f'<div xmlns="http://www.w3.org/1999/xhtml">{summary_text}</div>'
    if not conditions:
        del composition["section"][0]["entry"]
    if not medications:
        composition["section"].pop()
    composition["date"] = encounter.get("period", {}).get("end") or composition["date"]
    bundle = build_bundle(deepcopy(
        [composition, patient, practitioner, organization, encounter, *conditions, *medications]
    ), bundle_type="document")
    _bind_document_references(bundle)
    _add_document_narratives(bundle)
    return bundle


def parse_fhir_bundle_to_timeline(bundle: dict[str, Any]) -> dict[str, Any]:
    """Extract a structured clinical timeline entry from a decrypted FHIR R4 Document Bundle."""
    entries = bundle.get("entry") or []
    resources = [e.get("resource", {}) for e in entries if isinstance(e, dict)]

    comp: dict[str, Any] = next((r for r in resources if r.get("resourceType") == "Composition"), {})
    org: dict[str, Any] = next((r for r in resources if r.get("resourceType") == "Organization"), {})
    prac: dict[str, Any] = next((r for r in resources if r.get("resourceType") == "Practitioner"), {})
    conditions = [r for r in resources if r.get("resourceType") == "Condition"]
    observations = [r for r in resources if r.get("resourceType") == "Observation"]
    meds = [r for r in resources if r.get("resourceType") == "MedicationRequest"]
    reports = [r for r in resources if r.get("resourceType") == "DiagnosticReport"]

    practitioner_name = "Consulting Physician"
    if prac.get("name") and isinstance(prac["name"], list):
        practitioner_name = prac["name"][0].get("text") or practitioner_name

    return {
        "bundle_id": bundle.get("id", str(uuid.uuid4())),
        "document_type": comp.get("title") or comp.get("type", {}).get("text") or "Clinical Document",
        "date": comp.get("date") or bundle.get("timestamp") or datetime.now(UTC).isoformat(),
        "facility_name": org.get("name") or "External ABDM Facility",
        "practitioner_name": practitioner_name,
        "diagnoses": [
            c.get("code", {}).get("text")
            or (c.get("code", {}).get("coding", [{}])[0].get("display") if c.get("code", {}).get("coding") else "Condition")
            for c in conditions
        ],
        "medications": [
            {
                "name": m.get("medicationCodeableConcept", {}).get("text", "Medication"),
                "dosage": (
                    m.get("dosageInstruction", [{}])[0].get("text", "")
                    if m.get("dosageInstruction")
                    else ""
                ),
            }
            for m in meds
        ],
        "observations": [
            {
                "name": o.get("code", {}).get("text", "Observation"),
                "value": o.get("valueQuantity", {}).get("value"),
                "unit": o.get("valueQuantity", {}).get("unit", ""),
            }
            for o in observations
        ],
        "diagnostic_reports": [
            {
                "title": r.get("code", {}).get("text", "Diagnostic Report"),
                "conclusion": r.get("conclusion", ""),
            }
            for r in reports
        ],
    }


