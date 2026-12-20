import { useEffect, useState } from 'react';
import { Search, UserRound } from 'lucide-react';
import { patientError, registrationApi, type RegisteredPatient } from '../../api';
import { fromAge, fromDob, ShareStrip } from '../patients/PatientRegistration';

export type PatientDraft = Record<string, string>;
export const blankPatient: PatientDraft = { country: 'India', age_unit: 'YEARS' };
const fields = [
  ['first_name', 'First name', 'text', true], ['middle_name', 'Middle name', 'text', false],
  ['last_name', 'Last name', 'text', true], ['phone', 'Mobile number', 'tel', true],
  ['secondary_number', 'Secondary mobile', 'tel', false], ['email', 'Email', 'email', false],
  ['country', 'Country', 'text', true], ['state', 'State', 'text', true],
  ['district', 'District / city', 'text', true], ['address_line1', 'Address line', 'text', true],
  ['emergency_contact_name', 'Care of person', 'text', false],
  ['emergency_contact_phone', 'Care of person contact', 'tel', false],
  ['relationship', 'Relation with patient', 'text', false],
] as const;

export function PatientLookup({ onSelect, abdmEnabled }: { onSelect: (patient: RegisteredPatient) => void; abdmEnabled: boolean }) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<RegisteredPatient[]>([]);
  const [message, setMessage] = useState('');
  useEffect(() => {
    setResults([]);
    setMessage('');
    if (query.trim().length < 2) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setMessage('Searching…');
      try {
        const result = await registrationApi.search(query.trim(), 1, controller.signal);
        if (!controller.signal.aborted) {
          setResults(result.items);
          setMessage(result.items.length ? '' : 'No patients found in this hospital.');
        }
      } catch (error) {
        if (!controller.signal.aborted) setMessage(patientError(error));
      }
    }, 220);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query]);
  return <div className="space-y-2">
    <label className="block text-sm font-semibold"><Search className="mr-1 inline h-4 w-4" aria-hidden /> Find a patient
      <input className="clinical-field mt-1 w-full" value={query} maxLength={150} autoComplete="off"
        onChange={e => setQuery(e.target.value)} placeholder={abdmEnabled ? 'UHID, name, phone or ABHA address' : 'UHID, name or phone'} />
    </label>
    {message && <p className="text-sm text-slate-600" role="status">{message}</p>}
    {!!results.length && <ul className="max-h-52 overflow-auto rounded-lg border border-slate-200">
      {results.map(patient => <li key={patient.id} className="border-b border-slate-100 last:border-0">
        <button type="button" className="flex min-h-11 w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left hover:bg-sky-50"
          onClick={() => { onSelect(patient); setQuery(''); }}>
          <span className="font-semibold text-slate-900">{patient.first_name} {patient.last_name}</span>
          <span className="text-sm tabular-nums text-slate-600">{patient.uhid}</span>
        </button>
      </li>)}
    </ul>}
  </div>;
}

export function BookingPatient({ draft, setDraft, today, consent, setConsent, abdmEnabled }: {
  draft: PatientDraft; setDraft: (data: PatientDraft) => void; today: string;
  consent: boolean; setConsent: (consent: boolean) => void; abdmEnabled: boolean;
}) {
  const [hasDob, setHasDob] = useState(false);
  const [notice, setNotice] = useState('');
  const change = (key: string, value: string) => setDraft({ ...draft, [key]: value });
  const unit = draft.age_unit || 'YEARS';
  const ageInput = draft.age || '';
  return <div className="space-y-4">
    {abdmEnabled && <ShareStrip apply={({ fields: shared, share_profile_id }) => {
      const values = Object.fromEntries(Object.entries(shared).filter((entry): entry is [string, string] => !!entry[1]));
      if ((consent || Object.keys(draft).some(key => draft[key] && draft[key] !== blankPatient[key]))
          && !window.confirm('Replace this draft with the shared profile? This clears unsaved details and consent.')) return;
      setHasDob(Boolean(values.date_of_birth));
      setConsent(false);
      setDraft({ ...blankPatient, ...values, share_profile_id,
        age: values.date_of_birth ? fromDob(values.date_of_birth, 'YEARS', today) : '' });
      setNotice('Shared details loaded. Confirm them with the patient.');
    }} />}
    {notice && <p className="text-sm font-medium text-sky-800" role="status">{notice}</p>}
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="text-sm font-medium">Salutation
        <select className="clinical-field mt-1 w-full" value={draft.salutation || ''} onChange={e => change('salutation', e.target.value)}>
          <option value="">Select</option>{['Mr', 'Ms', 'Mrs', 'Dr'].map(value => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="text-sm font-medium">Gender *
        <select required className="clinical-field mt-1 w-full" value={draft.gender || ''} onChange={e => change('gender', e.target.value)}>
          <option value="">Select</option>{['MALE','FEMALE','OTHER','UNDISCLOSED'].map(value =>
            <option key={value} value={value}>{value.charAt(0) + value.slice(1).toLowerCase()}</option>)}
        </select>
      </label>
      <div className="space-y-2">
        <label className="flex items-center gap-2 text-sm font-medium">
          <input type="checkbox" checked={hasDob} onChange={e => setHasDob(e.target.checked)} /> Have exact date of birth
        </label>
        <label className="block text-sm font-medium">Date of birth
          <input type="date" className="clinical-field mt-1 w-full" required={hasDob} disabled={!hasDob} max={today}
            value={draft.date_of_birth || ''} onChange={e => setDraft({ ...draft, date_of_birth: e.target.value,
              age: e.target.value ? fromDob(e.target.value, unit, today) : '' })} />
        </label>
      </div>
      <div className="grid grid-cols-2 content-end gap-2">
        <label className="text-sm font-medium">Age *
          <input type="number" min="0" max={unit === 'YEARS' ? 130 : unit === 'MONTHS' ? 1560 : 47500} step="1" required
            className="clinical-field mt-1 w-full tabular-nums" value={ageInput} onChange={e => {
              const age = e.target.value;
              setHasDob(false);
              setDraft({ ...draft, age, date_of_birth: age && e.target.validity.valid ? fromAge(Number(age), unit, today) : '' });
            }} />
        </label>
        <label className="text-sm font-medium">Unit
          <select className="clinical-field mt-1 w-full" value={unit} onChange={e => setDraft({
            ...draft, age_unit: e.target.value,
            age: draft.date_of_birth ? fromDob(draft.date_of_birth, e.target.value, today) : ageInput,
          })}>
            <option value="YEARS">Years</option><option value="MONTHS">Months</option><option value="DAYS">Days</option>
          </select>
        </label>
      </div>
      {fields.map(([key, label, type, required]) => <label className={'text-sm font-medium ' + (key === 'address_line1' ? 'sm:col-span-2' : '')} key={key}>
        {label}{required ? ' *' : ''}
        <input type={type} required={required} pattern={type === 'tel' ? '[0-9]{10}' : undefined}
          maxLength={type === 'tel' ? 10 : 160} className="clinical-field mt-1 w-full" value={draft[key] || ''}
          onChange={e => change(key, e.target.value)} autoComplete="off" />
      </label>)}
      <label className="text-sm font-medium">Marital status
        <select className="clinical-field mt-1 w-full" value={draft.marital_status || ''} onChange={e => change('marital_status', e.target.value)}>
          <option value="">Select</option><option>Married</option><option>Unmarried</option>
        </select>
      </label>
    </div>
    <label className="flex items-start gap-2 rounded-lg border border-sky-200 bg-sky-50 p-3 text-sm text-slate-800">
      <input type="checkbox" className="mt-1" required checked={consent} onChange={e => setConsent(e.target.checked)} />
      <span>I shared the privacy notice with the patient and confirmed consent to collect the information needed for registration, care and billing.</span>
    </label>
    <input type="hidden" name="exact_dob" value={hasDob ? 'true' : 'false'} />
  </div>;
}

export function SelectedPatient({ name, uhid }: { name: string; uhid: string }) {
  return <div className="flex items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 p-3">
    <UserRound className="h-5 w-5 shrink-0 text-sky-700" aria-hidden />
    <div><p className="font-semibold text-slate-900">{name}</p><p className="text-sm text-slate-700 tabular-nums">{uhid}</p></div>
  </div>;
}
