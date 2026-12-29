import { isAxiosError } from 'axios';
import api, { clinicalApi as existingClinicalApi } from './services/api';
import type { AllergyReview, ClinicalNote, Encounter, Prescription, PrescriptionItem, RecordedVitals } from './types';
import type { Patient } from './types';

export type RegistrationValues = Record<string, unknown>;
export type RegisteredPatient = Patient & RegistrationValues & {
  uhid: string;
  middle_name?: string | null;
  membership_scheme: string;
  membership_discount_percent: string;
  membership_review_required?: boolean;
  is_dialysis_patient: boolean;
  date_of_birth_estimated: boolean;
};
export type RegistryResult = { items: RegisteredPatient[]; total: number; page: number; page_size: number };
export type RegistrationShare = { id: string; patient_name: string; token_number: string };

export function patientError(error: unknown) {
  const detail: unknown = isAxiosError(error) ? error.response?.data?.detail : undefined;
  if (typeof detail === 'string' && detail.length < 300) return detail;
  if (Array.isArray(detail)) {
    const message = detail.find(item => typeof item?.msg === 'string')?.msg;
    if (typeof message === 'string' && message.length < 180) return message.replace(/^Value error, /, '');
  }
  return 'Could not complete the request. Please try again.';
}

export const registrationApi = {
  async search(query: string, page: number, signal?: AbortSignal): Promise<RegistryResult> {
    return (await api.post<RegistryResult>('/patients/search', { query }, {
      params: { page, page_size: 20 }, signal,
    })).data;
  },
  async save(data: RegistrationValues, id?: string): Promise<RegisteredPatient> {
    return id ? (await api.put<RegisteredPatient>('/patients/' + id, data)).data
      : (await api.post<RegisteredPatient>('/patients/', data)).data;
  },
  async detail(id: string, signal?: AbortSignal): Promise<RegisteredPatient> {
    return (await api.get<RegisteredPatient>('/patients/' + id + '/registration', { signal })).data;
  },
  async uploadPhoto(id: string, file: File): Promise<void> {
    const body = new FormData();
    body.append('file', file);
    await api.post('/patients/' + id + '/photo', body, { headers: { 'Content-Type': undefined } });
  },
  async photo(id: string): Promise<string> {
    return (await api.get<{ url: string }>('/patients/' + id + '/photo')).data.url;
  },
  async shares(): Promise<RegistrationShare[]> {
    return (await api.get<RegistrationShare[]>('/patients/registration-shares')).data;
  },
  async autofill(selection: { share_id: string } | { abha_address: string }) {
    return (await api.post<{ share_profile_id: string; fields: Record<string, string | null> }>(
      '/patients/registration-shares/lookup', selection,
    )).data;
  },
};

export const ipdApi = {
  async statement(id:string) {
    const response=await api.get<Blob>('/ipd/bills/'+encodeURIComponent(id)+'/statement/pdf',{responseType:'blob'});
    if (await response.data.slice(0,5).text()!=='%PDF-') throw new Error('Invalid statement');
    const link=document.createElement('a');
    const url=URL.createObjectURL(response.data);
    link.href=url;
    link.download='ipd-statement.pdf';
    link.click();
    window.setTimeout(()=>URL.revokeObjectURL(url),30000);
  },
  async advanceReceipt(path: string, number: string, resource='advances') {
    const response = await api.get<Blob>('/ipd'+path+'/'+resource+'/'+encodeURIComponent(number)+'/pdf',{responseType:'blob'});
    const href = URL.createObjectURL(response.data);
    const link = document.createElement('a');
    link.href = href;
    link.download = number+'.pdf';
    link.click();
    window.setTimeout(()=>URL.revokeObjectURL(href),30000);
  },
  async read<T>(path: string, params?: object): Promise<T> {
    return (await api.get<T>('/ipd' + path, { params })).data;
  },
  async write<T = { id: string }>(method: 'post' | 'put', path: string, data?: object): Promise<T> {
    return (await api.request<T>({ method, url: '/ipd' + path, data })).data;
  },
};


export const billingApi = {
  async exportCsv(params:object){
    return (await api.get<Blob>('/billing/export/csv',{params,responseType:'blob'})).data;
  },
  async read<T>(path: string, params?: object, signal?: AbortSignal): Promise<T> {
    return (await api.get<T>('/billing' + path, { params, signal })).data;
  },
  async write<T>(method: 'post' | 'put', path: string, data: object, idempotencyKey?: string): Promise<T> {
    return (await api.request<T>({ method, url: '/billing' + path, data,
      headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined })).data;
  },
  async upiQr(billId: string, signal: AbortSignal) {
    const { data } = await api.get<string>(`/billing/bills/${billId}/upi-qr`, { responseType: 'text', signal });
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(data);
  },
  async pdf(billId: string, params?: { receipt_id: string } | { credit_id: string }): Promise<Blob> {
    return (await api.get<Blob>('/billing/bills/' + billId + '/pdf', {
      responseType: 'blob', params,
    })).data;
  },
};

export type AppointmentStatus = 'PENDING' | 'BOOKED' | 'CHECKED_IN' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED' | 'NO_SHOW';
export type Appointment = {
  id: string; patient_id: string; patient_name: string; uhid: string; doctor_id: string | null;
  doctor_name: string | null; department_id: string | null; department: string | null;
  encounter_id: string | null; bill_id: string | null; preferred_date: string; slot_start: string | null;
  slot_end: string | null; token_number: number | null; status: AppointmentStatus; visit_type: string;
  balance_due?: number | string | null; followup_eligible: boolean; free_visit: boolean; payment_status: string | null; total_amount: number | string | null;
  cash_change?: number | string; request_note?: string | null;
};
export type AppointmentTariff = { service_name: string; unit_price: number | string; gst_percentage: number | string };
export type AppointmentDoctor = {
  id: string; doctor_name: string; department_id: string; department: string;
};
export type BookableDoctor = AppointmentTariff & AppointmentDoctor;
export type AppointmentSlot = {
  start_time: string; end_time: string; remaining_capacity: number;
  status: 'AVAILABLE' | 'BOOKED' | 'BLOCKED' | 'PAST';
};
export type AppointmentFilters = {
  day?: string; department_id?: string; doctor_id?: string; status?: AppointmentStatus; page?: number; visits_only?: boolean;
};
export type Referrer = { id: string; name: string };

type AppointmentList = { items: Appointment[]; has_more: boolean; counts?: Record<string, number> };

export const appointmentApi = {
  async list(params: AppointmentFilters = {}, query = '', signal?: AbortSignal) {
    const response = query.trim() ? await api.post<AppointmentList>(
      '/appointments/search', { query: query.trim() }, { params, signal },
    ) : await api.get<AppointmentList>('/appointments/', { params, signal });
    return response.data;
  },
  async read<T>(path: string, params?: object, signal?: AbortSignal): Promise<T> {
    return (await api.get<T>('/appointments' + path, { params, signal })).data;
  },
  async write<T = Appointment>(method: 'post' | 'put' | 'delete', path: string, data?: object): Promise<T> {
    return (await api.request<T>({ method, url: '/appointments' + path, data })).data;
  },
  async publicRequest(data: { invitation: string; preferred_date: string; remarks?: string }) {
    const base = String(api.defaults.baseURL || '/api/v1').replace(/\/$/, '');
    const response = await fetch(base + '/appointments/online-requests', {
      method: 'POST', credentials: 'omit', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error(response.status === 401
      ? 'This appointment link is invalid or has expired.' : 'The request could not be sent. Check the date and try again.');
  },
};

export type MedicineMatch = {
  id: string;
  name: string;
  generic_name: string;
  brand_name: string | null;
  substance_name: string | null;
  strength: string;
  drug_type: string;
  dose_form: string | null;
  route_of_administration: string | null;
  snomed_ct_code: string | null;
  stock_status: 'IN_STOCK' | 'LOW_STOCK' | 'EXTERNAL_RX';
  is_doctor_favorite: boolean;
  available_qty: number;
  mrp: string | number | null;
};

export type DiagnosisSuggestion = MedicineMatch & {
  template_id: string;
  icd10_code: string;
  diagnosis_name: string;
  source: 'PERSONAL' | 'HOSPITAL' | 'SYSTEM';
  default_dosage: string;
  default_frequency: string;
  default_duration_days: number;
  route: string;
  instructions: string | null;
};

type DiagnosisTemplate = {
  icd10_code: string;
  diagnosis_name: string;
  items: {
    drug_id: string;
    default_dosage: string;
    default_frequency: string;
    default_duration_days: number;
    route: string;
    instructions?: string;
  }[];
};

type PharmacyMode = { has_inhouse_pharmacy: boolean };
export type StockBatch = {
  drug_id: string; batch_number: string; expiry_date: string; quantity_in_stock: number;
  unit_price: string; mrp: string; gst_percentage: string;
};

export const pharmacyApi = {
  async searchDrugs(q: string, inStockOnly = false, signal?: AbortSignal, quick = false) {
    return (await api.get<PharmacyMode & { items: MedicineMatch[] }>('/pharmacy/drugs/search', {
      params: { q, in_stock_only: inStockOnly, include_metadata: true, quick }, signal,
    })).data;
  },
  async setFavorite(id: string, selected: boolean) {
    await api.request({ method: selected ? 'post' : 'delete', url: `/pharmacy/drugs/${id}/favorite` });
  },
  async stockIn(batch: StockBatch) {
    await api.post('/pharmacy/inventory/batch', batch);
  },
  async setMode(enabled: boolean) {
    return (await api.patch<PharmacyMode>('/tenants/settings', { has_inhouse_pharmacy: enabled })).data;
  },
};

export type ConsultationNote = ClinicalNote & {
  finalized_at: string | null; digital_signature: string | null; icd_codes?: string[]; is_amendment: boolean;
};
export type ConsultationContext = Encounter & {
  patient: Pick<Patient, 'id' | 'first_name' | 'last_name' | 'registration_number' | 'gender' | 'date_of_birth'> & {
    blood_group?: string; allergies: string[]; abha_masked?: string; whatsapp_available: boolean;
  };
  latest_note?: ConsultationNote;
  nursing_handover?: ConsultationNote | null;
  last_prescription?: Prescription;
  signed_prescriptions: Prescription[];
  past_visits: Encounter[];
};
export type ConsultationHistory = {
  notes: ConsultationNote[];
  labs: { id: string; name: string; status: string; tat_breached: boolean;
    results: { id: string; parameter_name: string; value: string; unit?: string; reference_range?: string; is_abnormal: boolean; flag?: string }[] }[];
  radiology: { id: string; modality: string; body_part: string; status: string;
    report?: { findings: string; impression: string; recommendation?: string; is_critical: boolean } }[];
};
export type ConsultationLabOrder = { test_id: string; priority: string };
export type ConsultationRadiologyOrder = { modality: string; body_part: string; priority: string };
export type ConsultationCompletion = {
  request_id: string; subjective: string; objective: string; assessment: string; plan: string; icd_codes: string[];
  vitals: RecordedVitals; follow_up_date: string | null; prescription: PrescriptionItem[]; overlap_reason?: string; allergy_review: string | null;
  labs: ConsultationLabOrder[]; radiology: ConsultationRadiologyOrder[];
};

export type TriageVisit = {
  id:string; patient_id:string; name:string; uhid:string; doctor_id:string; doctor:string;
  department:string; token:number|null; arrived:string; priority:string; ready:boolean; handover_at?:string|null; started_at?:string|null;
};
export const triageApi = {
  queue: async (signal?:AbortSignal) => (await api.get<TriageVisit[]>('/clinical/triage',{signal})).data,
  history: async (id:string,signal:AbortSignal) => (await api.get<{at:string;source:string;vitals:RecordedVitals}[]>(
    '/clinical/encounters/'+id+'/vitals-history',{signal})).data,
  send: (visit:TriageVisit,vitals:RecordedVitals,observation:string) => api.post('/clinical/encounters/'+visit.id+'/handover',{
    patient_id:visit.patient_id,doctor_id:visit.doctor_id,vitals,observation,
  }),
};
export const clinicalApi = {
  ...existingClinicalApi,
  async startConsultation(id: string) {
    return (await api.post<ConsultationContext>(`/encounters/${id}/start`)).data;
  },
  async consultationContext(id: string, signal: AbortSignal) {
    return (await api.get<ConsultationContext>(`/clinical/encounters/${id}/context`, { signal })).data;
  },
  async consultationHistory(id: string, signal: AbortSignal) {
    return (await api.get<ConsultationHistory>(`/clinical/encounters/${id}/history`, { signal })).data;
  },
  async completeConsultation(id: string, payload: ConsultationCompletion) {
    return (await api.post<{ encounter: Encounter; note: ConsultationNote; prescriptions: Prescription[];
      prescription_pdf_urls: string[]; lab_order_ids: string[]; radiology_order_ids: string[] }>(
        `/clinical/encounters/${id}/complete`, payload)).data;
  },
  async consultationLabTests(signal: AbortSignal) {
    return (await api.get<{ id: string; name: string; code: string }[]>('/lab/tests', { signal })).data;
  },
  async consultationWhatsApp(id: string) {
    return (await api.get<{ url: string }>(`/clinical/encounters/${id}/whatsapp-link`)).data;
  },
  async getDiagnosisSuggestions(params: { icd10_code?: string; q?: string }, signal?: AbortSignal): Promise<DiagnosisSuggestion[]> {
    return (await api.get<DiagnosisSuggestion[]>('/clinical/diagnosis-suggestions', { params, signal })).data;
  },
  async saveDiagnosisTemplate(payload: DiagnosisTemplate) {
    return (await api.post<{ template_ids: string[] }>('/clinical/diagnosis-suggestions', payload)).data;
  },
  async signPrescription(id: string, allergyReview?: string | null, overlapReason?: string): Promise<Prescription> {
    return (await api.put<Prescription>(`/clinical/prescriptions/${id}/sign`, { allergy_review: allergyReview, overlap_reason: overlapReason })).data;
  },
  async checkAllergies(encounterId: string, items: Pick<PrescriptionItem, 'drug_id' | 'drug_name'>[], signal?: AbortSignal) {
    return (await api.post<AllergyReview>('/clinical/prescriptions/check-allergies', { encounter_id: encounterId, items }, { signal })).data;
  },
  async lastPrescription(patientId: string) {
    return (await api.get<Prescription>(`/clinical/patients/${patientId}/last-prescription`)).data;
  },
  async prescriptionPdf(id: string, pageSize: 'A4' | 'A5') {
    return (await api.get<Blob>(`/clinical/prescriptions/${id}/pdf`, { responseType: 'blob', params: { page_size: pageSize } })).data;
  },
};
