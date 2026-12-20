import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, ClipboardList, HeartPulse, Pencil, Phone, UserRound } from 'lucide-react';
import { registrationApi, type RegisteredPatient } from '../../api';
import { patientsApi } from '../../services/api';
import type { PatientSummary } from '../../types';
import { Skeleton, StatusPill } from '../ui/ClinicalUI';
import { PatientRegistration } from './PatientRegistration';

type View = 'summary' | 'edit';
type RecordState =
  | { kind: 'loading' | 'error' }
  | { kind: 'summary'; patient: PatientSummary }
  | { kind: 'edit'; patient: RegisteredPatient };

const date = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata' });
const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;

function Field({ label, value }: { label: string; value?: string | null }) {
  return <div className="min-w-0">
    <dt className="text-sm text-slate-600">{label}</dt>
    <dd className="mt-1 break-words font-semibold tabular-nums text-slate-900 [overflow-wrap:anywhere]">
      {value?.trim() || <span className="font-normal text-slate-500">Not recorded</span>}
    </dd>
  </div>;
}

function Summary({ patient, abdmEnabled }: { patient: PatientSummary; abdmEnabled: boolean }) {
  const allergies = patient.allergies?.filter(item => item.trim()) ?? [];
  return <div className="grid gap-4 lg:grid-cols-2">
    <section className="clinical-surface p-5">
      <h2 className="flex items-center gap-2 border-b border-slate-200 pb-3 font-semibold"><ClipboardList size={19} aria-hidden/>Registration</h2>
      <dl className="mt-4 grid gap-5 sm:grid-cols-2">
        <Field label="Date of birth" value={date.format(new Date(patient.date_of_birth+'T00:00:00Z'))+(patient.date_of_birth_estimated?' (estimated)':'')} />
        <Field label="Gender" value={patient.gender.charAt(0)+patient.gender.slice(1).toLowerCase()} />
        <Field label="Membership / scheme" value={patient.membership_review_required ? 'General (0%) — previous discount needs review' : patient.membership_scheme} />
        <Field label="Registered on" value={date.format(new Date(patient.created_at))} />
        {abdmEnabled && patient.abha_id && <Field label="ABHA number" value={'•••• '+patient.abha_id.slice(-4)} />}
      </dl>
    </section>
    <section className="clinical-surface p-5">
      <h2 className="flex items-center gap-2 border-b border-slate-200 pb-3 font-semibold"><Phone size={18} aria-hidden/>Contact</h2>
      <dl className="mt-4 grid gap-5 sm:grid-cols-2">
        <Field label="Mobile" value={patient.phone} />
        <Field label="Email" value={patient.email} />
        <Field label="City" value={patient.city} />
        <Field label="State" value={patient.state} />
      </dl>
    </section>
    <section className="clinical-surface p-5 lg:col-span-2">
      <h2 className="flex items-center gap-2 border-b border-slate-200 pb-3 font-semibold"><HeartPulse size={19} aria-hidden/>Clinical information</h2>
      <dl className="mt-4 grid gap-5 sm:grid-cols-3">
        <Field label="Blood group" value={patient.blood_group} />
        <div><dt className="text-sm text-slate-600">Allergies</dt>
          <dd className="mt-1 flex flex-wrap gap-2 [overflow-wrap:anywhere]">
            {allergies.length ? allergies.map((item,i)=><StatusPill key={i} tone="warning">{item}</StatusPill>) : 'No allergy information recorded'}
          </dd>
        </div>
        <Field label="Dialysis" value={patient.is_dialysis_patient ? 'Flagged' : 'No flag recorded'} />
      </dl>
    </section>
  </div>;
}

export function PatientDetails({ id, canEdit, abdmEnabled }: { id: string; canEdit: boolean; abdmEnabled: boolean }) {
  const [request, setRequest] = useState<{view: View; saved?: boolean}>({ view: 'summary' });
  const [state, setState] = useState<RecordState>({ kind: 'loading' });
  const heading = useRef<HTMLHeadingElement>(null);
  const [busy, setBusy] = useState(false);
  function open(view: View, saved = false) {
    setState({ kind: 'loading' });
    setRequest({ view, saved });
  }

  // The parent keys this component by hospital, session and patient. Drop late responses on navigation.
  useEffect(() => {
    if (!uuid.test(id) || (request.view === 'edit' && !canEdit)) {
      setState({ kind: 'error' });
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      const next = request.view === 'edit'
        ? { kind: 'edit' as const, patient: await registrationApi.detail(id, signal) }
        : { kind: 'summary' as const, patient: await patientsApi.get(id, signal) };
      if (signal.aborted) return;
      if (next.patient?.id !== id || !next.patient.registration_number) throw new Error('Patient mismatch');
      setState(next);
    }
    void load().catch(() => { if (!signal.aborted) setState({ kind: 'error' }); });
    return () => controller.abort();
  }, [id, canEdit, request]);

  useEffect(() => {
    if (state.kind !== 'loading') heading.current?.focus();
  }, [state.kind]);

  const patient = 'patient' in state ? state.patient : null;
  return <section className="space-y-4" aria-labelledby="patient-title">
    {state.kind !== 'edit' && <Link to="/patients" replace className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold text-sky-800 hover:underline">
      <ArrowLeft size={17} aria-hidden/> Back to results
    </Link>}
    {request.saved && <div role="status" className="flex items-center gap-2 rounded-xl bg-emerald-50 p-3 text-sm text-emerald-900">
      <CheckCircle2 size={18} aria-hidden/> Changes saved
    </div>}
    <header className="clinical-hero flex flex-wrap items-center justify-between gap-4">
      <div className="min-w-0 [overflow-wrap:anywhere]">
        <p className="flex items-center gap-2 text-sm font-semibold text-sky-800">
          <UserRound size={16} aria-hidden/>{state.kind === 'edit' ? 'Edit patient' : 'Patient details'}
        </p>
        <h1 id="patient-title" tabIndex={-1} ref={heading} className="mt-1 scroll-mt-24 text-2xl font-bold text-slate-950">
          {patient ? [patient.first_name,patient.middle_name,patient.last_name].filter(Boolean).join(' ') : 'Patient record'}
        </h1>
        {patient && <p className="mt-1 font-mono text-sm font-medium text-slate-700">{patient.registration_number}</p>}
      </div>
      {canEdit && state.kind === 'summary' &&
        <button type="button" className="clinical-primary" onClick={()=>open('edit')}><Pencil size={16} aria-hidden/>Edit</button>}
    </header>
    {state.kind === 'loading' && <Skeleton label="Loading patient record" />}
    {state.kind === 'error' && <div role="alert" className="clinical-surface space-y-3 p-5">
      <p>Unable to open this patient record. Check your access or return to search.</p>
      <button type="button" className="clinical-button" onClick={()=>open('summary')}>Retry details</button>
    </div>}
    {state.kind === 'summary' && <Summary patient={state.patient} abdmEnabled={abdmEnabled}/>}
    {state.kind === 'edit' && canEdit && <PatientRegistration patient={state.patient} abdmEnabled={abdmEnabled}
      canIssueToken={false} onWorking={setBusy} onCancel={()=>{if(!busy)open('summary');}}
      onDone={()=>open('summary',true)} />}
  </section>;
}
