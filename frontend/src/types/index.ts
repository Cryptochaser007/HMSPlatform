export type UserRole =
  | 'SUPER_ADMIN'
  | 'HOSPITAL_ADMIN'
  | 'DOCTOR'
  | 'NURSE'
  | 'PHARMACIST'
  | 'LAB_TECHNICIAN'
  | 'RADIOLOGIST'
  | 'BILLING_CLERK'
  | 'FRONT_DESK';

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  hospital_id?: string;
  department?: string;
  registration_number?: string;
  phone?: string;
  is_active: boolean;
  is_verified: boolean;
  has_inhouse_pharmacy?: boolean;
}

export interface AuthTokens {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export interface Patient {
  id: string;
  registration_number: string; // UHID (e.g. UHID-YYYYMMDD-XXXXX)
  first_name: string;
  last_name: string;
  date_of_birth: string;
  gender: 'MALE' | 'FEMALE' | 'OTHER' | 'UNDISCLOSED';
  phone: string | null;
  email?: string;
  address_line1?: string;
  city?: string;
  state?: string;
  pincode?: string;
  blood_group?: string;
  abha_id?: string;
  emergency_contact_name?: string;
  emergency_contact_phone?: string;
  created_at: string;
}

export interface PatientSummary extends Patient {
  middle_name?: string | null;
  date_of_birth_estimated: boolean;
  allergies?: string[] | null;
  is_dialysis_patient: boolean;
  membership_scheme: string;
  membership_review_required?: boolean;
}

export type EncounterStatus =
  | 'SCHEDULED'
  | 'CHECKED_IN'
  | 'IN_PROGRESS'
  | 'COMPLETED'
  | 'CANCELLED'
  | 'ADMITTED'
  | 'DISCHARGED';

export interface Encounter {
  patient_name?: string | null;
  uhid?: string | null;
  id: string;
  patient_id: string;
  doctor_id: string;
  doctor_name?: string | null;
  encounter_type: 'OPD' | 'IPD' | 'EMERGENCY';
  status: EncounterStatus;
  token_number?: number;
  department: string;
  room_number?: string;
  chief_complaint?: string;
  follow_up_date?: string;
  check_in_time?: string | null;
  appointment_time?: string | null;
  start_time?: string | null;
  opd_wait_minutes?: number | null;
  opd_tat_breached?: boolean;
  priority: 'NORMAL' | 'URGENT' | 'EMERGENCY';
  created_at: string;
  patient?: Patient;
  doctor?: User;
}

export interface Vitals {
  temperature?: number;      // in °F
  systolic?: number;         // mmHg
  diastolic?: number;        // mmHg
  pulse?: number;            // bpm
  spo2?: number;             // %
  respiratory_rate?: number; // breaths/min
  weight?: number;           // kg
  height?: number;           // cm
  bmi?: number;
}

export interface ClinicalNote {
  id?: string;
  encounter_id: string;
  note_type: 'SOAP' | 'PROGRESS' | 'DISCHARGE_SUMMARY';
  subjective?: string;
  objective?: string;
  assessment?: string;
  plan?: string;
  vitals?: RecordedVitals;
  created_at?: string;
}

export type RecordedVitals = Omit<Vitals, 'systolic' | 'diastolic'> & { bp_systolic?: number; bp_diastolic?: number };
export type MealTiming = 'Before Food' | 'After Food' | 'With Water';
export type AllergyReview = {
  overlaps?: { first_id: string; second_id: string; first_name: string; second_name: string; ingredient: string; strength: string }[];
  warnings: { drug_id?: string | null; drug_name: string; recorded_allergy: string }[];
  allergy_review: string | null;
};

export interface PrescriptionItem {
  drug_name: string;
  drug_id?: string;
  snomed_ct_code?: string | null;
  dosage: string;
  frequency: string;
  route?: string;
  duration_days: number;
  quantity?: number;
  instructions?: string;
  meal_timing?: MealTiming[];
  is_substitutable?: boolean;
}

export interface Prescription {
  id?: string;
  encounter_id: string;
  status?: string;
  patient_id: string;
  items: PrescriptionItem[];
  notes?: string;
  overlaps?: AllergyReview['overlaps'];
  warnings?: AllergyReview['warnings'];
  allergy_review?: string | null;
  signed_at?: string | null;
  clinical_context?: { diagnosis?: string; icd10_codes: string[]; vitals?: RecordedVitals; follow_up_date?: string };
}

export interface AbhaProfile {
  health_id: string;
  health_id_number: string;
  name: string;
  first_name?: string;
  middle_name?: string;
  last_name?: string;
  gender: string;
  year_of_birth?: number;
  month_of_birth?: number;
  day_of_birth?: number;
  mobile?: string;
  email?: string;
  address?: string;
  district?: string;
  state?: string;
  pincode?: string;
  kycVerified?: boolean;
  profile_photo?: string;
}

export interface SignupData {
  email: string;
  password: string;
  full_name: string;
  role: UserRole;
  department?: string;
  registration_number?: string;
  phone?: string;
}

export interface LabResultItem {
  id: string;
  parameter_name: string;
  value: string;
  unit: string;
  reference_interval: string;
  flag: 'NORMAL' | 'HIGH' | 'LOW';
  category: string;
}

export type WardType =
  | 'GENERAL' | 'SEMI_PRIVATE' | 'PRIVATE' | 'ICU'
  | 'NICU' | 'PICU' | 'ISOLATION' | 'EMERGENCY';

export const wardLabels: Record<WardType, string> = {
  GENERAL: 'General',
  SEMI_PRIVATE: 'Semi-private',
  PRIVATE: 'Private',
  ICU: 'ICU',
  NICU: 'NICU',
  PICU: 'PICU',
  ISOLATION: 'Isolation',
  EMERGENCY: 'Emergency',
};

export interface WardSetupWard {
  name: string;
  ward_type: WardType;
  floor: number;
  total_beds: number;
}

export interface WardSetupStatus {
  status: 'pending' | 'skipped' | 'configured';
}

export interface BedItem {
  id: string;
  bed_number: string;
  status: 'AVAILABLE' | 'OCCUPIED' | 'MAINTENANCE' | 'RESERVED';
}

export interface WardInventory {
  id: string;
  name: string;
  ward_type: WardType;
  floor: number;
  beds: BedItem[];
}

export interface WardOccupancyStats {
  total_beds: number;
  occupied: number;
  available: number;
  maintenance: number;
  reserved: number;
  occupancy_rate: number;
  wards: WardInventory[];
}

export interface AbdmStatus {
  integration_enabled: boolean;
  abdm_env: 'MOCK' | 'SANDBOX' | 'PRODUCTION';
  gateway_url: string;
  abha_url: string;
  x_cm_id: string;
  hfr_facility_id: string;
  bridge_id_configured: boolean;
  credentials_configured: boolean;
  access_status: string;
}

export interface AbdmShareProfile {
  id: string;
  request_id: string;
  hip_id: string;
  counter_id?: string;
  token_number: string;
  abha_number?: string;
  abha_address: string;
  patient_name: string;
  gender: string;
  year_of_birth?: number;
  mobile_masked?: string;
  patient_id?: string;
  status: string;
  expires_at?: string;
  created_at?: string;
}

export interface AbdmConsentArtefact {
  request_id: string;
  consent_id: string | null;
  status: 'PENDING' | 'REQUESTED' | 'GRANTED' | 'DENIED' | 'REVOKED' | 'EXPIRED' | 'FAILED';
  transfer: 'READY' | 'REQUESTED' | 'RECEIVING' | 'RECEIVED' | 'INCOMPLETE';
  hip_id: string | null;
  purpose_text: string;
  hi_types: string[];
  date_range: {from: string; to: string};
  erase_at: string;
}

export interface LongitudinalTimelineRecord {
  notes: string[];
  consent_id: string;
  erase_at: string;
  hip_id: string;
  bundle_id: string;
  document_type: string;
  date: string;
  facility_name: string;
  practitioner_name: string;
  care_context_reference?: string;
  decryption_cipher?: string;
  diagnoses: string[];
  medications: { name: string; dosage: string }[];
  observations: { name: string; value: number | string | null; unit: string }[];
  diagnostic_reports: { title: string; conclusion: string }[];
}




