NABH_CHECKLIST.md
Multi-Hospital SaaS HMS – NABH Compliance + ABDM Integration

Project: Full Hospital Management System with NABH Compliance Engine
Document: Consolidated Project Discussion and Architecture Summary
Version: 1.0
Date: 20 December 2026
Status: Architecture baseline prepared; engineering specifications pending detailed implementation reviews.

1. Project Vision

Develop a comprehensive, multi-hospital, multi-tenant SaaS Hospital Management System (HMS) incorporating:

Complete Hospital Management System.
NABH Entry-Level Certification compliance.
NABH Full Hospital Accreditation compliance.
ABDM M1, M2, M3 and M4 integration.
Integrated NABH compliance and evidence management engine.
Clinical decision support system (CDSS).
Hospital quality management, patient safety and operational analytics.

The product should support multiple hospitals under a common SaaS platform while maintaining strict tenant-level and hospital-level data isolation.

The objective is to make NABH compliance an integrated part of daily hospital operations rather than a separate documentation exercise.

2. Scope of the HMS
2.1 Core Hospital Management Modules
Module	Functional scope
Tenant Management	Multi-tenant and multi-hospital administration
Hospital Administration	Hospital, branch, department and facility configuration
User Management	Users, roles, permissions and authentication
Patient Registration	UHID, demographics, identity and patient history
Appointment	Scheduling, cancellation and rescheduling
OPD	Consultation, diagnosis, prescriptions and follow-up
IPD	Admission, transfer, bed management and discharge
Emergency	Emergency registration and treatment workflows
EMR	Longitudinal electronic medical records
Nursing	Assessment, care plans, vitals and medication administration
Pharmacy	Generic and branded medicine catalogue, dispensing and inventory
Laboratory	Orders, specimens, results and reports
Radiology	Imaging orders and reporting
OT	Operation theatre scheduling and documentation
ICU	ICU flowsheets and monitoring
Billing	Estimates, invoices, receipts and refunds
Insurance	Payer and claim workflows
CDSS	Drug interaction, allergy, dosage and clinical alerts
HRM	Staff records, qualifications and competency
FMS	Equipment, maintenance and facility safety
Quality	Incidents, audits, RCA and CAPA
Reporting	Clinical, operational and compliance dashboards
3. NABH Compliance Framework

The HMS must support two separate NABH programmes.

3.1 NABH Entry-Level Certification

Support:

Framework and standard management.
Objective-element mapping.
Applicability assessment.
Department-wise compliance tracking.
Document and evidence management.
Internal audits.
Findings and corrective actions.
Compliance dashboards.
Assessment readiness reporting.
3.2 NABH Full Hospital Accreditation

Support the applicable Full Hospital Accreditation framework, initially targeting the 6th Edition.

The compliance engine should cover all applicable chapters, standards and objective elements.

Chapter reference groups include:

Code	Chapter
AAC	Access, Assessment and Continuity of Care
COP	Care of Patients
MOM	Management of Medication
PRE	Patient Rights and Education
HIC	Hospital Infection Control
PSQ	Patient Safety and Quality Improvement
ROM	Responsibilities of Management
FMS	Facility Management and Safety
HRM	Human Resource Management
IMS	Information Management System

The exact framework master must be validated against the applicable official NABH edition and licensed standards before implementation.

3.3 NABH Compliance Engine

Required functionality:

Version-controlled NABH framework master.
Chapter, standard and objective-element database.
Hospital-specific applicability.
Department-wise assignment.
Compliance status.
Evidence repository.
Evidence approval and review.
Document expiry alerts.
Internal audit management.
Non-conformity management.
Root Cause Analysis (RCA).
Corrective and Preventive Action (CAPA).
Effectiveness verification.
Quality indicator management.
Management review.
Compliance dashboards.
Assessment readiness reports.

Suggested compliance statuses:

Not Started
Not Applicable
In Progress
Partially Compliant
Compliant
Evidence Pending
Under Review
Non-Compliant
Corrective Action Required

The platform must distinguish internal readiness from actual NABH accreditation decisions.

4. ABDM M1–M4 Integration

ABDM is a dedicated implementation workstream integrated with the clinical HMS.

M1 – ABHA Creation and Verification

Required functionality:

ABHA creation through supported workflows.
ABHA number verification.
ABHA Address management.
Patient ABHA linking.
Patient identity mapping.
ABHA profile workflows.
Authentication and OTP workflows where applicable.
Duplicate patient detection.
Link and unlink workflows where supported.

HMS integration points:

Patient registration.
Patient profile.
UHID management.
Patient identity management.
M2 – Health Information Provider (HIP)

Required functionality:

HIP integration.
Care-context creation.
Care-context discovery.
Care-context linking.
Patient notifications.
FHIR document generation.
Health-information sharing.
Consent validation.
Secure data transfer.
Callback processing.

HMS integration points:

OPD.
IPD.
EMR.
Laboratory.
Pharmacy.
Discharge summary.
M3 – Health Information User (HIU)

Required functionality:

Consent request creation.
Consent artefact processing.
Consent status tracking.
Grant, denial, expiry and revocation handling.
External record retrieval.
FHIR bundle processing.
Data decryption.
External clinical history viewer.
Record provenance.

HMS integration points:

Doctor consultation.
Patient medical history.
Clinical decision support.
External records viewer.
M4 – HPR and HFR

Required functionality:

Healthcare Professional Registry workflows.
Healthcare Facility Registry workflows.
Professional registration and verification.
Facility registration and verification.
Registry lookup.
Facility-professional association.
Registry identifier management.
Verification status synchronisation.

HMS integration points:

Doctor master.
Staff management.
Hospital registration.
Facility management.
ABDM Implementation Principle

M1–M4 must be implemented as independently testable modules.

ABDM API calls must be isolated behind a versioned integration adapter.

Sandbox success must not be represented as production certification or approval.

5. Unified NABH and ABDM Traceability

A single HMS activity should be capable of supporting multiple compliance requirements.

HMS activity	NABH mapping	ABDM
Patient registration	AAC, IMS	M1
Patient identification	AAC	M1
OPD consultation	AAC, COP	M2
Prescription	MOM, COP	M2
Laboratory results	COP, IMS	M2
Discharge summary	AAC, COP	M2
External medical records	AAC, COP	M3
Consent management	PRE, IMS	M2, M3
Doctor credentials	HRM	M4
Hospital registration	ROM, FMS	M4
Audit logs	IMS, PSQ	All milestones
Information security	IMS	All milestones

Create a cross-reference mechanism connecting:

HMS module.
HMS feature.
NABH framework.
NABH chapter.
NABH standard.
NABH objective element.
ABDM milestone.
Evidence source.
Acceptance test.
6. Frozen Technology Architecture

The initial architecture decisions are:

Component	Technology
Frontend	React + TypeScript + Vite
Backend	Python FastAPI
Database	PostgreSQL
Architecture	Modular monolith
Multi-tenancy	Shared database with tenant isolation and RLS
File storage	Private encrypted object storage
Background processing	Asynchronous job queue
Interoperability	ABDM-compatible FHIR R4 profiles
Authentication	Secure identity and role-based access
Audit	Append-only audit infrastructure
Deployment	Containerised environments
Architectural principles
Strict tenant isolation.
Hospital-level data segregation.
Role-Based Access Control (RBAC).
Least-privilege access.
Encryption in transit and at rest.
Audit logging.
Version-controlled database migrations.
Secure external API integration.
Clinical record provenance.
Backup and disaster recovery.
7. Backend Module Structure

Proposed application architecture:

text
app/
├── core/
│   ├── config/
│   ├── security/
│   ├── tenancy/
│   ├── database/
│   ├── permissions/
│   └── audit/
│
├── modules/
│   ├── tenant/
│   ├── hospital/
│   ├── patient/
│   ├── appointment/
│   ├── encounter/
│   ├── emr/
│   ├── nursing/
│   ├── pharmacy/
│   ├── laboratory/
│   ├── radiology/
│   ├── billing/
│   ├── ot/
│   ├── icu/
│   ├── cdss/
│   ├── quality/
│   ├── nabh/
│   ├── abdm/
│   ├── hrm/
│   └── fms/
│
├── integrations/
│   ├── abdm/
│   └── fhir/
│
├── workers/
├── reports/
├── tests/
└── main.py


Clinical modules must not call ABDM APIs directly.

8. Database Architecture – ERD Baseline

The database should be organised into functional domains.

Platform
tenants
tenant_settings
hospitals
departments
locations
users
roles
permissions
user_role_assignments
Patient and Clinical
patients
patient_identifiers
patient_contacts
patient_representatives
appointments
encounters
admissions
bed_assignments
clinical_notes
diagnoses
observations
care_plans
procedures
consents
clinical_documents
Medication
medicines
ingredients
brands
formulations
drug_rules
prescriptions
prescription_items
dispensing
medication_administrations
medication_reconciliation
adr_events
NABH
nabh_frameworks
nabh_framework_versions
nabh_chapters
nabh_standards
nabh_objective_elements
nabh_applicability_rules
hospital_nabh_enrolments
nabh_assessments
nabh_compliance_records
evidence
evidence_links
evidence_reviews
internal_audits
audit_findings
capa_actions
quality_indicators
indicator_observations
ABDM
abdm_tenant_config
abdm_hospital_bridge
abdm_patient_identity
abdm_auth_sessions
abdm_transactions
abdm_care_contexts
abdm_context_links
abdm_consent_requests
abdm_consent_artifacts
abdm_hip_requests
abdm_hiu_requests
abdm_health_info_metadata
abdm_callbacks
abdm_registry_facilities
abdm_registry_professionals
Governance and Facility
policies
policy_versions
committees
committee_members
meetings
meeting_actions
staff
credentials
privileges
training
competency_assessments
assets
maintenance_events
calibration_records
safety_drills
Platform Controls
audit_events
security_events
outbox_events
idempotency_keys
integration_jobs
notification_events
file_objects
retention_holds
Database design rules
UUID primary keys.
tenant_id on all tenant-owned records.
hospital_id on hospital-scoped records.
Foreign-key integrity.
PostgreSQL Row-Level Security.
Tenant-aware uniqueness constraints.
Clinical amendment history.
Audit history for sensitive transactions.
Encrypted external health information.
Alembic database migrations.

The ERD prepared so far is a domain-level baseline. Complete column-level schema and SQL migrations remain a development deliverable.

9. API Contract Baseline

All internal APIs should use:

text
/api/v1/


Representative endpoints:

Patient
text
POST /api/v1/patients
GET  /api/v1/patients/{id}
POST /api/v1/patients/{id}/merge

Encounter
text
POST /api/v1/encounters
GET  /api/v1/encounters/{id}
POST /api/v1/encounters/{id}/admissions
POST /api/v1/encounters/{id}/discharge

NABH
text
GET   /api/v1/nabh/frameworks
POST  /api/v1/nabh/enrolments
GET   /api/v1/nabh/requirements
PATCH /api/v1/nabh/compliance/{id}
POST  /api/v1/nabh/evidence

ABDM M1
text
POST /api/v1/abdm/m1/abha/create
POST /api/v1/abdm/m1/abha/verify
POST /api/v1/abdm/m1/abha/link

ABDM M2
text
POST /api/v1/abdm/m2/care-contexts/discover
POST /api/v1/abdm/m2/care-contexts/link
POST /api/v1/abdm/m2/health-information

ABDM M3
text
POST /api/v1/abdm/m3/consent-requests
GET  /api/v1/abdm/m3/consents/{id}
POST /api/v1/abdm/m3/health-information-requests

ABDM M4
text
POST /api/v1/abdm/m4/hfr/lookup
POST /api/v1/abdm/m4/hpr/lookup
POST /api/v1/abdm/m4/facility-links


These are proposed internal HMS resource contracts, not assertions that the paths are official ABDM API endpoints. Exact external operations and payloads must come from the pinned official ABDM specifications.

10. FHIR R4 Mapping

The platform should support applicable ABDM FHIR R4 profiles.

HMS source	FHIR resource
Patient	Patient
Doctor	Practitioner
Hospital	Organization
Encounter	Encounter
Diagnosis	Condition
Prescription	MedicationRequest
Dispensing	MedicationDispense
Vitals	Observation
Laboratory report	DiagnosticReport
Procedure	Procedure
Discharge summary	Composition
Allergy	AllergyIntolerance
Clinical document	Composition

The FHIR transformation engine must support:

Mapping.
Profile validation.
Identifier management.
Bundle generation.
Provenance.
Encryption.
Decryption.
Error handling.

11. Non-Functional Requirements
Security
Authentication and MFA.
RBAC.
Tenant isolation.
Data encryption.
Audit logging.
Secure API authentication.
Secret management.
Controlled data export.
Performance
Efficient patient search.
Fast clinical record retrieval.
Scalable API services.
Asynchronous processing.
Database indexing.
Load testing.
Reliability
Backup and restoration.
Disaster recovery.
Queue retry mechanisms.
Idempotent processing.
Integration monitoring.
Downtime workflows.
Clinical Safety
No autonomous prescribing.
Doctor approval for prescriptions.
Allergy and interaction checks.
Traceable clinical amendments.
Medication administration records.
Clinical governance approval for CDSS rules.
12. Development Roadmap
Phase	Deliverable
1	Platform foundation
2	Multi-tenant and hospital administration
3	Patient registration and UHID
4	Appointment, OPD and IPD
5	EMR and clinical documentation
6	Nursing, ICU and OT
7	Pharmacy and CDSS
8	Laboratory and radiology
9	Billing and insurance
10	ABDM M1
11	ABDM M2
12	ABDM M3
13	ABDM M4
14	NABH Entry-Level compliance engine
15	NABH Full Accreditation engine
16	Quality, HRM and FMS
17	Reporting and analytics
18	Security, integration and production validation

Development phases may overlap where dependencies allow.

FHIR mapping should begin during clinical database design rather than being postponed until the end.

13. Master Documents Prepared

The following three documents were prepared in the preceding conversation:

Document	Filename	Version
Master Software Requirements	HMS_Master_SRS_v1.0.docx	1.0
Entity Relationship Design	HMS_ERD_v1.0.docx	1.0
API Contracts	HMS_API_Contracts_v1.0.docx	1.0

Combined package:

HMS_Architecture_Baseline_v1.0.zip

These are initial architecture baseline documents, not yet a complete executable engineering specification.

14. Outstanding Engineering Deliverables (only if missing)

The following work remains:

Database Engineering
Complete PostgreSQL DDL.
Full table columns and data types.
Foreign-key definitions.
Unique constraints.
Index strategy.
RLS policies.
Alembic migrations.
Seed data.
API Engineering
Complete OpenAPI YAML.
Request and response schemas.
Validation rules.
Authentication specifications.
Permission matrix.
Error catalogue.
API contract tests.
NABH
Full Entry-Level requirement master.
Full Accreditation requirement master.
Official objective-element references.
Requirement-to-HMS mapping.
Requirement-to-evidence mapping.
Department-wise checklists.
Internal audit templates.
CAPA workflows.
Acceptance test matrix.
ABDM
Current official API specifications.
M1–M4 sequence diagrams.
FHIR profile mapping.
Consent lifecycle.
Callback specifications.
Encryption and decryption workflows.
Sandbox test scenarios.
Production readiness and approval checklist.
Development Automation
Google Antigravity master prompt.
Module-specific coding prompts.
Repository setup.
Automated testing.
CI/CD configuration.
Deployment instructions.

15. Recommended Immediate Next Steps (only if missing)

The agreed development sequence is:

Freeze and review Master SRS, ERD and API contracts.
Complete Database Engineering Package.
Generate executable OpenAPI specifications.
Complete NABH traceability workbook.
Complete ABDM M1–M4 technical specifications.
Prepare Google Antigravity development master prompt.
Start implementation module by module.

Critical principle: Do not generate the entire HMS in a single AI coding operation. Freeze the data model, API contracts and module boundaries first. Implement, test and review each module before proceeding.

16. Architecture Baseline Summary

The product is defined as:

A multi-hospital SaaS Hospital Management System with integrated NABH Entry-Level and Full Accreditation compliance engines and ABDM M1, M2, M3 and M4 capabilities.

The architecture is based on:

React + TypeScript.
Python FastAPI.
PostgreSQL.
Modular monolith.
Multi-tenancy with RLS.
FHIR R4 interoperability.
NABH evidence and quality management.
ABDM identity, HIP, HIU and registry integrations.
Integrated security, audit and governance.

Document status: Consolidated summary of the architecture and decisions available in the current conversation. The separately shared conversation transcript was not retrievable during preparation; any additional requirements from that transcript must be incorporated through a subsequent revision.

End of NABH_CHECKLIST.md