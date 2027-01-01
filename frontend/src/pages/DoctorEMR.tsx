import { OpdCardPrint } from '../components/common/OpdCardPrint';
import { isEarlierWait, visitDay, useOpdDay, opdDay } from '../opdDay';
import { vitalFields, VitalsHistory } from './NursingVitals';
import { useEffect, useState } from 'react';
import { isAxiosError } from 'axios';
import { Link, useSearchParams } from 'react-router-dom';
import { Stethoscope } from 'lucide-react';
import { clinicalApi, patientError, type ConsultationContext, type ConsultationLabOrder, type ConsultationRadiologyOrder } from '../api';
import { encountersApi } from '../services/api';
import { ClinicalStatus, EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { FocusCard, useFocusGroup } from '../components/ui/FocusCard';
import { ConsultationOrders, ConsultationResults } from '../components/emr/ConsultationDiagnostics';
import { IcdPicker } from '../components/emr/IcdPicker';
import { PrescriptionEditor, type ConsultationRxDraft } from '../components/emr/PrescriptionEditor';
import { HIULongitudinalPanel } from '../components/emr/HIULongitudinalPanel';
import { useAbdmEnabled } from '../context/AbdmAvailability';
import { useAuth } from '../context/AuthContext';
import type { AllergyReview, Encounter, Prescription, RecordedVitals } from '../types';

const emptySoap = { subjective: '', objective: '', assessment: '', plan: '' };
const emptyDraft = { items: [], acknowledged: null, ready: true };
const soapLabels = { subjective: 'Subjective', objective: 'Objective', assessment: 'Assessment', plan: 'Plan' };
const orderTabs = ['Prescription', 'Lab Orders', 'Radiology Orders', 'History and Results'] as const;

function ageInYears(dob: string) {
  const now = new Date();
  const [year, month, day] = dob.split('-').map(Number);
  const birthdayPending = now.getMonth() + 1 < month || (now.getMonth() + 1 === month && now.getDate() < day);
  return now.getFullYear() - year - Number(birthdayPending);
}

export function DoctorEMR() {
  const [params, setParams] = useSearchParams();
  const { user } = useAuth();
  const [encounters, setEncounters] = useState<Encounter[]>();
  const [error, setError] = useState('');
  const requested = params.get('encounter_id');
  // Keep the open patient stable if the IST date changes during documentation.
  const [selectionDay] = useState(() => opdDay());
  useEffect(() => {
    let cancelled = false;
    encountersApi.list({ doctor_id: user?.role === 'DOCTOR' ? user.id : undefined }).then(result => {
      if (!cancelled) setEncounters(result.items.filter(visit => ['CHECKED_IN', 'IN_PROGRESS', 'COMPLETED'].includes(visit.status)));
    }).catch((failure: unknown) => { if (!cancelled) setError(patientError(failure)); });
    return () => { cancelled = true; };
  }, [user?.id, user?.role]);
  const today = useOpdDay();
  const selected = requested ?? encounters?.find(visit => visit.status === 'IN_PROGRESS' ||
    (visit.status === 'CHECKED_IN' && (visit.encounter_type !== 'OPD' || visitDay(visit) === selectionDay)))?.id ?? '';
  const chosen = encounters?.find(v => v.id === selected);
  return <div className="space-y-5">
    <header className="clinical-pagebar">
      <div><Link className="text-sm font-semibold text-brand-700" to="/queue">Back to OPD Queue</Link>
        <h2 className="flex items-center gap-2 text-2xl font-semibold"><Stethoscope className="h-6 w-6 text-brand-600" /> Doctor Consultation</h2>
      </div>
      <label className="text-sm font-semibold">Consulting patient
        <select className="clinical-field block max-w-full" value={selected} disabled={!encounters}
          onChange={event => setParams(event.target.value ? { encounter_id: event.target.value } : {})}>
          <option value="">Select a visit</option>
          {selected && !encounters?.some(visit => visit.id === selected) && <option value={selected}>Selected visit</option>}
          {encounters?.map(visit => <option key={visit.id} value={visit.id}>
            {['Token ' + (visit.token_number ?? '—'), visit.department, visitDay(visit), isEarlierWait(visit, today) ? 'Earlier check-in' : visit.status].join(' · ')}
          </option>)}
        </select>
      </label>
    </header>
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
    {chosen && isEarlierWait(chosen, today) && <p role="status" className="rounded-lg bg-amber-50 p-3 text-amber-900">
      Earlier OPD check-in · {visitDay(chosen)} IST. Confirm the patient and visit date before starting.
    </p>}
    {selected ? <ConsultationWorkspace key={selected} id={selected} /> : encounters
      ? <EmptyState title="No consultation selected">Open a visit from the OPD queue.</EmptyState>
      : !error && <Skeleton label="Loading consultation queue" />}
  </div>;
}

function ConsultationWorkspace({ id }: { id: string }) {
  const { user, verifySession } = useAuth();
  const abdmEnabled = useAbdmEnabled();
  const focus = useFocusGroup();
  const [context, setContext] = useState<ConsultationContext>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [soap, setSoap] = useState(emptySoap);
  const [vitals, setVitals] = useState<RecordedVitals>({});
  const [icdCode, setIcdCode] = useState('');
  const [diagnosis, setDiagnosis] = useState('');
  const assessment = [diagnosis.trim(), soap.assessment.trim()]
    .filter((value, index, all) => value && all.indexOf(value) === index).join('\n');
  const [followUp, setFollowUp] = useState('');
  const [rxDraft, setRxDraft] = useState<ConsultationRxDraft>(emptyDraft);
  const [labs, setLabs] = useState<ConsultationLabOrder[]>([]);
  const [scans, setScans] = useState<ConsultationRadiologyOrder[]>([]);
  const [signedRx, setSignedRx] = useState<Prescription>();
  const [updatedReview, setUpdatedReview] = useState<AllergyReview>();
  const [requestId] = useState(() => crypto.randomUUID());
  const [tab, setTab] = useState<typeof orderTabs[number] | 'ABDM History'>('Prescription');

  useEffect(() => {
    const controller = new AbortController();
    clinicalApi.consultationContext(id, controller.signal).then(record => {
      if (controller.signal.aborted) return;
      setContext(record);
      setVitals(record.latest_note?.vitals ?? record.nursing_handover?.vitals ?? {});
      setFollowUp(record.follow_up_date ?? '');
      setIcdCode(record.latest_note?.icd_codes?.[0] ?? '');
      if (record.status === 'COMPLETED') {
        const note = record.latest_note;
        if (note) setSoap({ subjective: note.subjective ?? '', objective: note.objective ?? '', assessment: note.assessment ?? '', plan: note.plan ?? '' });
        setSignedRx(record.signed_prescriptions[0]);
      }
    }).catch((failure: unknown) => { if (!controller.signal.aborted) setError(patientError(failure)); });
    return () => controller.abort();
  }, [id]);

  if (!context) return error ? <p role="alert" className="text-sm text-rose-700">{error}</p> : <Skeleton label="Loading encounter context" />;
  const { patient, status } = context;
  const assignedDoctor = user?.role === 'DOCTOR' && context.doctor_id === user.id;
  const canEdit = assignedDoctor && status === 'IN_PROGRESS';
  const canAdmit = assignedDoctor && ['CHECKED_IN', 'IN_PROGRESS'].includes(status) && context.encounter_type !== 'IPD';
  const bmi = vitals.height && vitals.weight ? Number((vitals.weight / ((vitals.height / 100) ** 2)).toFixed(1)) : undefined;
  const age = ageInYears(patient.date_of_birth);
  const completed = status === 'COMPLETED';

  async function start() {
    setBusy(true); setError('');
    try {
      if (await verifySession()) {
        const started = await clinicalApi.startConsultation(id);
        setContext(started);
        setVitals(started.latest_note?.vitals ?? started.nursing_handover?.vitals ?? {});
      }
    }
    catch (failure) { setError(patientError(failure)); }
    finally { setBusy(false); }
  }

  async function complete() {
    setError('');
    const code = icdCode.trim().toUpperCase();
    if (assessment.length > 4000) {
      setError('Keep diagnosis and assessment together within 4,000 characters.');
      return;
    }
    if (code && !/^[A-Z][0-9]{2}(\.[A-Z0-9]{1,4})?$/.test(code)) {
      setError('Choose a valid ICD-10 code or clear it.');
      return;
    }
    if (!rxDraft.ready) {
      setTab('Prescription');
      setError('Review the prescription. Add any selected medicine, complete the regimen, and acknowledge any medication warnings.');
      return;
    }
    setBusy(true);
    try {
      if (!await verifySession()) return;
      const signed = await clinicalApi.completeConsultation(id, {
        ...soap, assessment, request_id: requestId, icd_codes: code ? [code] : [], vitals: { ...vitals, bmi }, follow_up_date: followUp || null,
        prescription: rxDraft.items, overlap_reason: rxDraft.reason, allergy_review: rxDraft.acknowledged, labs, radiology: scans,
      });
      setContext(current => current ? { ...current, ...signed.encounter, patient: current.patient, latest_note: signed.note } : current);
      setSoap(current => ({ ...current, assessment: signed.note.assessment ?? '' }));
      setDiagnosis('');
      setSignedRx(signed.prescriptions[0]); setLabs([]); setScans([]); setTab('Prescription');
    } catch (failure) {
      if (isAxiosError(failure) && [401, 403].includes(failure.response?.status ?? 0) && !await verifySession()) return;
      const detail = isAxiosError(failure) && failure.response?.status === 409 ? failure.response.data?.detail : null;
      if (detail && Array.isArray(detail.warnings) && typeof detail.allergy_review === 'string') {
        setUpdatedReview(detail); setTab('Prescription'); setError('Review the medication warnings before signing.');
      } else setError(patientError(failure));
    } finally { setBusy(false); }
  }

  async function openWhatsApp() {
    const tab = window.open('', '_blank');
    if (!tab) { setError('Allow pop-ups to open WhatsApp.'); return; }
    tab.opener = null;
    setBusy(true); setError('');
    try {
      const result = await clinicalApi.consultationWhatsApp(id);
      const url = new URL(result.url);
      if (url.origin !== 'https://wa.me') throw new Error('Unexpected WhatsApp URL');
      tab.location.replace(url.href);
    } catch (failure) { tab.close(); setError(patientError(failure)); }
    finally { setBusy(false); }
  }

  return <div className="space-y-4">
    <section className="clinical-surface flex flex-wrap items-start justify-between gap-3 border-l-4 border-sky-600 p-4">
      <div>
        <h3 className="font-semibold">{patient.first_name} {patient.last_name}</h3>
        <p className="text-sm text-slate-700 tabular-nums">{patient.registration_number} · {age} yr · {patient.gender} · {patient.blood_group || 'Blood group unavailable'}</p>
        {abdmEnabled && patient.abha_masked && <p className="text-sm text-slate-600">ABHA {patient.abha_masked}</p>}
        {patient.allergies.length > 0 && <div className="mt-2"><StatusPill tone="warning">Allergies · {patient.allergies.join(', ')}</StatusPill></div>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <ClinicalStatus value={status} />
        {context.opd_tat_breached && <StatusPill tone="warning">OPD wait target exceeded</StatusPill>}
        {context.encounter_type === 'OPD' && ['CHECKED_IN','IN_PROGRESS','COMPLETED'].includes(status) &&
          <OpdCardPrint id={id} doctorId={context.doctor_id} />}
        {canAdmit && <Link to={'/ipd?encounter=' + id} className="clinical-button">Admit to IPD</Link>}
        {assignedDoctor && status === 'CHECKED_IN' && <button className="clinical-primary" type="button" disabled={busy} onClick={() => void start()}>Start consultation</button>}
      </div>
    </section>

    {error && <p role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}

    <section className="clinical-surface space-y-3 p-4">
      {context.nursing_handover && <div className="rounded-xl bg-teal-50 p-3 text-sm text-teal-950">
        <strong>Nurse handover · {new Date(context.nursing_handover.created_at!).toLocaleString('en-IN')}</strong>
        {context.nursing_handover.objective && <p className="break-words">{context.nursing_handover.objective}</p>}
      </div>}
      {assignedDoctor && <VitalsHistory key={id+status} id={id} />}
      <h3 className="font-semibold">Vitals</h3>
      <fieldset disabled={!canEdit || busy} className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {vitalFields.map(field => {
          const value = vitals[field.id];
          const flagged = age >= 18 && field.adult && value !== undefined && (value < field.adult[0] || value > field.adult[1]);
          return <label key={field.id} className="text-sm">{field.label}
            <input type="number" min={field.min} max={field.max} step={'step' in field ? field.step : 1} value={value ?? ''}
              className={'clinical-field block w-full tabular-nums ' + (flagged ? 'border-amber-500 bg-amber-50' : '')}
              onChange={event => setVitals(current => ({ ...current, [field.id]: event.target.value ? event.target.valueAsNumber : undefined }))} />
            {flagged && <span className="text-xs text-amber-900">Outside resting adult reference</span>}
          </label>;
        })}
        <div className="text-sm">BMI<output className="clinical-field block tabular-nums">{bmi ?? '—'}</output></div>
      </fieldset>
    </section>

    <section className="clinical-surface p-4">
      <h3 className="font-semibold">SOAP and diagnosis <span className="text-sm font-normal text-slate-600">(optional)</span></h3>
      <fieldset disabled={!canEdit || busy} className="mt-2 grid gap-3 md:grid-cols-2">
        {(Object.keys(soapLabels) as (keyof typeof soapLabels)[]).map(field => <label key={field} className="text-sm font-medium">{soapLabels[field]}
          <textarea className="clinical-field block w-full" rows={3} maxLength={4000} value={soap[field]}
            onChange={event => setSoap(current => ({ ...current, [field]: event.target.value }))} />
        </label>)}
        <IcdPicker code={icdCode} disabled={!canEdit || busy}
          select={(code, name) => { setIcdCode(code); setDiagnosis(name); }} />
        {canEdit && <label className="text-sm font-medium">Diagnosis name
          <input className="clinical-field block w-full" value={diagnosis} maxLength={255}
            placeholder="Select a code or enter a diagnosis" onChange={event => setDiagnosis(event.target.value)} />
          <small className="font-normal text-slate-600">Saved with the assessment. Review before signing.</small>
        </label>}
      </fieldset>
    </section>

    <nav className="clinical-tabs" aria-label="Consultation orders and history">
      {[...orderTabs, ...(abdmEnabled ? ['ABDM History' as const] : [])].map(name =>
        <FocusCard key={name} itemId={name} selectedId={focus.selected} onSelect={() => { focus.toggle(name); setTab(name); }}
          style={tab === name ? { color: 'white' } : undefined}
          className={tab === name ? 'clinical-primary' : 'clinical-button'}>{name}</FocusCard>)}
    </nav>
    <div hidden={tab !== 'Prescription'}>
      <PrescriptionEditor encounterId={id} patientId={patient.id}
        assessment={assessment} consultationDiagnosis={diagnosis} onDiagnosisChange={setDiagnosis} doctorName={user?.full_name}
        department={context.department} canPrescribe={canEdit && !busy} allowFavorites={assignedDoctor}
        inhouse={!!user?.has_inhouse_pharmacy} vitals={{ ...vitals, bmi }} focused={focus.selected}
        onFocus={focus.toggle} onConsultationDraft={setRxDraft} signedPrescription={signedRx} updatedReview={updatedReview}
        consultationCode={icdCode} onConsultationCode={setIcdCode}
        onConsultationDiagnosis={name => setSoap(current => ({ ...current, assessment: name }))} />
    </div>
    {tab === 'Lab Orders' && <ConsultationOrders key="lab" kind="lab" labs={labs} scans={scans} setLabs={setLabs} setScans={setScans} editable={canEdit && !busy} />}
    {tab === 'Radiology Orders' && <ConsultationOrders key="radiology" kind="radiology" labs={labs} scans={scans} setLabs={setLabs} setScans={setScans} editable={canEdit && !busy} />}
    {tab === 'History and Results' && <ConsultationResults encounterId={id} />}
    {abdmEnabled && tab === 'ABDM History' && (canEdit
      ? <HIULongitudinalPanel key={id} encounterId={id} />
      : <p>Only the assigned doctor can request history during an active consultation.</p>)}

    <footer data-consultation-footer className={`clinical-surface flex flex-wrap items-center justify-between gap-3 p-4 ${canEdit && tab === 'Prescription' ? '' : 'sticky bottom-0 z-10'}`}>
      <label className="text-sm font-semibold">Follow-up date
        <input type="date" value={followUp} disabled={!canEdit || busy} className="clinical-field ml-2"
          onChange={event => setFollowUp(event.target.value)} />
      </label>
      <div className="flex flex-wrap items-center gap-2">
        {canEdit && !rxDraft.ready && <button type="button" className="text-sm font-semibold text-amber-900 underline"
          onClick={() => {
            setTab('Prescription');
            requestAnimationFrame(() => document.getElementById('digital-prescription')?.scrollIntoView({block:'start'}));
          }}>{rxDraft.blocker}</button>}
        {canEdit && rxDraft.ready && !icdCode && !diagnosis.trim() && Object.values(soap).every(value => !value.trim()) &&
          <p role="status" className="text-sm text-amber-900">No SOAP notes or diagnosis entered. Signing will finalise this visit without them.</p>}
        {canEdit && <span className="text-xs text-slate-600">{rxDraft.items.length} Rx · {labs.length} lab · {scans.length} radiology</span>}
        {canEdit && <button type="button" className="clinical-primary" disabled={busy || !rxDraft.ready} onClick={() => void complete()}>
          {busy ? 'Signing…' : 'Complete & sign consultation'}
        </button>}
        {completed && <StatusPill tone="positive">{context.latest_note?.finalized_at ? 'Signed consultation' : 'Completed visit'}</StatusPill>}
        {completed && signedRx && <button type="button" className="clinical-button" onClick={() => {
          setTab('Prescription');
          window.setTimeout(() => document.getElementById('digital-prescription')?.scrollIntoView({ block: 'start' }), 0);
        }}>Open printable Rx</button>}
        {completed && patient.whatsapp_available && <button type="button" className="clinical-button" disabled={busy} onClick={() => void openWhatsApp()}>Share via WhatsApp</button>}
      </div>
    </footer>
  </div>;
}
