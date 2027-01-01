import { useEffect, useState, type FormEvent } from 'react';
import { isAxiosError } from 'axios';
import { Pill, Plus, Printer, Trash2 } from 'lucide-react';
import { clinicalApi, patientError, type DiagnosisSuggestion, type MedicineMatch } from '../../api';
import type { AllergyReview, MealTiming, Prescription, PrescriptionItem, RecordedVitals } from '../../types';
import { DigitalRxModal } from '../common/DigitalRxModal';
import { useAuth } from '../../context/AuthContext';
import { FocusCard, cardFocusState } from '../ui/FocusCard';
import { ICD10_PATTERN, MedicineCatalog, SuggestedRegimen } from './MedicineCatalog';

const emptyDraft: PrescriptionItem = { drug_name: '', dosage: '', frequency: '', duration_days: 0, route: '' };
const emptyReview: AllergyReview = { warnings: [], allergy_review: null };
const frequencyChoices = ['1-0-0', '1-0-1', '1-1-1', '0-0-1', 'SOS', 'STAT'];
const timingChoices: MealTiming[] = ['Before Food', 'After Food', 'With Water'];
const durationChoices = [3, 5, 7, 14, 30];

function QuickChoices<T extends string | number>({ label, choices, selected, onPick, format = String }: {
  label: string; choices: T[]; selected: T[]; onPick: (choice: T) => void; format?: (choice: T) => string;
}) {
  return <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={label}>
    <span className="mr-1 min-w-16 text-xs font-semibold text-slate-700">{label}</span>
    {choices.map(choice => <button key={choice} type="button" aria-pressed={selected.includes(choice)}
      className="rounded-full border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-800
        hover:bg-slate-100 aria-pressed:border-sky-500 aria-pressed:bg-sky-100 aria-pressed:text-sky-900 disabled:opacity-70"
      onClick={() => onPick(choice)}>{format(choice)}</button>)}
  </div>;
}

function hasRegimen(item: PrescriptionItem) {
  return !!(item.dosage.trim() && item.frequency.trim() && item.route?.trim() &&
    Number.isInteger(item.duration_days) && item.duration_days > 0 && item.duration_days <= 365);
}

function medicineItem(item: DiagnosisSuggestion): PrescriptionItem {
  return {
    drug_id: item.id, drug_name: item.name, snomed_ct_code: item.snomed_ct_code,
    dosage: item.default_dosage, frequency: item.default_frequency, route: item.route,
    duration_days: item.default_duration_days, instructions: item.instructions ?? undefined,
  };
}

export type ConsultationRxDraft = { items: PrescriptionItem[]; acknowledged: string | null; reason?: string; blocker?: string; ready: boolean };

export function PrescriptionEditor({ encounterId, patientId, assessment, doctorName, department, canPrescribe, focused, onFocus,
  inhouse, allowFavorites, vitals, defaultFollowUp, onConsultationDraft, signedPrescription, updatedReview,
  consultationCode, consultationDiagnosis, onDiagnosisChange, onConsultationCode, onConsultationDiagnosis }: {
  encounterId: string; patientId: string; assessment: string; doctorName?: string; department: string;
  canPrescribe: boolean; focused: string | null; onFocus: (panel: string) => void;
  inhouse: boolean; allowFavorites: boolean; vitals: RecordedVitals; defaultFollowUp?: string;
  onConsultationDraft?: (draft: ConsultationRxDraft) => void;
  signedPrescription?: Prescription;
  updatedReview?: AllergyReview;
  consultationCode?: string;
  consultationDiagnosis?: string;
  onDiagnosisChange?: (value: string) => void;
  onConsultationCode?: (code: string) => void;
  onConsultationDiagnosis?: (name: string) => void;
}) {
  const { sessionIssue } = useAuth();
  const [items, setItems] = useState<PrescriptionItem[]>([]);
  const [draft, setDraft] = useState(emptyDraft);
  const [manualCode, setManualCode] = useState<string | null>(null);
  const [manualDiagnosis, setManualDiagnosis] = useState('');
  const diagnosis = consultationDiagnosis ?? manualDiagnosis;
  const setDiagnosis = onDiagnosisChange ?? setManualDiagnosis;
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [draftId, setDraftId] = useState<string | null>(null);
  const [signed, setSigned] = useState(false);
  const [followUp, setFollowUp] = useState(defaultFollowUp ?? '');
  const [review, setReview] = useState<AllergyReview>(emptyReview);
  const [acknowledged, setAcknowledged] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [retry, setRetry] = useState(0);
  const [checkedKey, setCheckedKey] = useState('');
  const [allergyStatus, setAllergyStatus] = useState('');
  const [pdfSize, setPdfSize] = useState<'A4' | 'A5'>('A4');
  const medicineKey = JSON.stringify([...items, ...(draft.drug_name.trim() ? [draft] : [])]
    .filter(item => item.drug_name.trim()).slice(0, 50)
    .map(item => ({ ...item, drug_name: item.drug_name.trim() })));
  const identities = JSON.stringify([...items, ...(draft.drug_name.trim() ? [draft] : [])]
    .map(item => item.drug_id || item.drug_name.trim()));
  useEffect(() => { setReason(''); setReview(emptyReview); }, [identities]);
  useEffect(() => {
    if (!canPrescribe || draftId || signed) return;
    setCheckedKey('');
    setAcknowledged(null);
    setAllergyStatus('');
    const selected: Pick<PrescriptionItem, 'drug_id' | 'drug_name'>[] = JSON.parse(medicineKey);
    if (!selected.length) { setReview(emptyReview); return; }
    const abort = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const result = await clinicalApi.checkAllergies(encounterId, selected, abort.signal);
        if (!abort.signal.aborted) { setReview(result); setCheckedKey(medicineKey); }
      } catch {
        if (!abort.signal.aborted) setAllergyStatus('Medication review unavailable. Retry before signing.');
      }
    }, 300);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [retry, medicineKey, encounterId, canPrescribe, draftId, signed]);
  const inferredCode = ICD10_PATTERN.test(assessment.trim()) ? assessment.trim()
    : assessment.match(/\bICD-10\s*:\s*([A-Z][0-9]{2}(?:\.[A-Z0-9]{1,5})?)\b/i)?.[1] ?? '';
  const code = consultationCode ?? manualCode ?? inferredCode;
  const blocked = !canPrescribe || busy || !!draftId;
  const regimenReady = items.length > 0 && items.every(hasRegimen);
  const readyToSign = regimenReady && items.every(item =>
    item.quantity && item.quantity > 0 && item.quantity <= 10000 && Number.isInteger(item.quantity));

  const checked = !!draftId || checkedKey === medicineKey;
  const blocker = draft.drug_name.trim() ? 'Add or clear the selected medicine'
    : !items.length ? ''
    : !readyToSign ? 'Complete dosage, frequency, route, days and quantity'
    : !checked ? (allergyStatus || 'Checking medicines…')
    : review.allergy_review && review.allergy_review !== acknowledged ? 'Review medication warnings' : '';
  const rationale = review.overlaps?.length ? reason.trim() || undefined : undefined;
  const flagged = new Set(review.overlaps?.flatMap(pair => [pair.first_id, pair.second_id]));
  useEffect(() => {
    onConsultationDraft?.({ items, acknowledged, reason: rationale, blocker, ready: !blocker });
  }, [onConsultationDraft, items, acknowledged, blocker, rationale]);

  useEffect(() => {
    if (!updatedReview) return;
    setReview(updatedReview);
    setAcknowledged(null);
  }, [updatedReview]);

  useEffect(() => {
    if (!signedPrescription?.id) return;
    setItems(signedPrescription.items);
    setDraftId(signedPrescription.id);
    setSigned(true);
  }, [signedPrescription]);

  function addCatalog(medicine: MedicineMatch) {
    const route = medicine.route_of_administration;
    setDraft({ ...emptyDraft, drug_name: medicine.name, drug_id: medicine.id, snomed_ct_code: medicine.snomed_ct_code,
      route: route && route.length <= 50 && !route.includes(' / ') ? route : '' });
    setError('');
  }
  function addEntry(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (blocked || !draft.drug_name.trim() || items.length >= 50) return;
    if (items.some(item => draft.drug_id ? item.drug_id === draft.drug_id : item.drug_name.trim() === draft.drug_name.trim())) {
      setError('This medicine is already in the prescription. Edit its existing row.');
      return;
    }
    setItems(current => [...current, { ...draft, drug_name: draft.drug_name.trim() }]);
    setDraft(emptyDraft);
    setError('');
  }
  function addSuggestions(values: DiagnosisSuggestion[]) {
    setItems(current => [...current, ...values.filter(value => !current.some(item => item.drug_id === value.id)).map(medicineItem)].slice(0, 50));
    setNotice('Regimen copied to the draft. Review the dose, route, duration and quantity for this patient.');
    setError('');
  }
  function change(index: number, fields: Partial<PrescriptionItem>) {
    setItems(current => current.map((item, i) => i === index ? { ...item, ...fields } : item));
  }

  async function saveTemplate() {
    if (blocked || !regimenReady || !ICD10_PATTERN.test(code.trim()) || !diagnosis.trim() || items.some(item => !item.drug_id)) {
      setError('Enter the ICD-10 code and diagnosis name, and complete a regimen using catalog medicines.');
      return;
    }
    setBusy(true); setError(''); setNotice('');
    try {
      await clinicalApi.saveDiagnosisTemplate({
        icd10_code: code.trim(), diagnosis_name: diagnosis.trim(),
        items: items.map(item => ({
          drug_id: item.drug_id!, default_dosage: item.dosage.trim(), default_frequency: item.frequency.trim(),
          default_duration_days: item.duration_days, route: item.route!.trim(), instructions: item.instructions,
        })),
      });
      setNotice('Saved to My Templates.');
    } catch (failure) { setError(patientError(failure)); }
    finally { setBusy(false); }
  }

  async function sign() {
    if (!canPrescribe || busy || signed || !readyToSign) return;
    setBusy(true); setError(''); setNotice('');
    try {
      let identifier = draftId;
      if (!identifier) {
        const saved = await clinicalApi.createPrescription({ encounter_id: encounterId, patient_id: patientId,
          items: items.map(({ snomed_ct_code: _code, ...item }) => item),
          clinical_context: {
            diagnosis: assessment.trim() || diagnosis.trim() || undefined,
            icd10_codes: ICD10_PATTERN.test(code.trim()) ? [code.trim().toUpperCase()] : [],
            vitals, follow_up_date: followUp || undefined,
          } });
        if (!saved.id) throw new Error('Draft identifier missing');
        identifier = saved.id;
        setDraftId(identifier);
        setItems(saved.items);
        setReview({ overlaps: saved.overlaps, warnings: saved.warnings ?? [], allergy_review: saved.allergy_review ?? null });
        if (saved.allergy_review && saved.allergy_review !== acknowledged) return;
      }
      const result = await clinicalApi.signPrescription(identifier, acknowledged, rationale);
      setItems(result.items);
      setSigned(true);
      setNotice(inhouse ? 'Prescription signed and available to pharmacy.' : 'Prescription signed.');
    } catch (failure) {
      const detail = isAxiosError(failure) && failure.response?.status === 409 ? failure.response.data?.detail : null;
      if (detail && Array.isArray(detail.warnings) && typeof detail.allergy_review === 'string') {
        setReview(detail); setAcknowledged(null);
      } else setError(patientError(failure));
    }
    finally { setBusy(false); }
  }

  async function repeatPrescription() {
    setBusy(true); setError(''); setNotice('');
    try {
      const previous = await clinicalApi.lastPrescription(patientId);
      const existing = new Set(items.map(item => item.drug_id || item.drug_name.toLowerCase()));
      const copied: PrescriptionItem[] = [];
      for (const item of previous.items) {
        const key = item.drug_id || item.drug_name.toLowerCase();
        if (existing.has(key) || copied.length + items.length >= 50) continue;
        existing.add(key);
        copied.push({
          drug_id: item.drug_id ?? undefined, drug_name: item.drug_name, snomed_ct_code: item.snomed_ct_code,
          dosage: item.dosage, frequency: item.frequency, route: item.route, duration_days: item.duration_days,
          quantity: item.quantity, instructions: item.instructions, meal_timing: item.meal_timing,
          is_substitutable: item.is_substitutable,
        });
      }
      setItems(current => [...current, ...copied]);
      setNotice(copied.length ? 'Previous medicines copied. Review the regimen for this visit before signing.' : 'No additional medicines were added.');
    } catch (failure) {
      setError(isAxiosError(failure) && failure.response?.status === 404 ? 'No signed prescription is available for this patient.' : patientError(failure));
    } finally { setBusy(false); }
  }

  async function printPdf() {
    if (!draftId || !signed) return;
    const tab = window.open('', '_blank');
    if (tab) tab.opener = null;
    setBusy(true); setError('');
    try {
      const url = URL.createObjectURL(await clinicalApi.prescriptionPdf(draftId, pdfSize));
      if (tab) tab.location.replace(url);
      else {
        const link = document.createElement('a');
        link.href = url;
        link.download = 'prescription.pdf';
        link.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (failure) {
      tab?.close();
      setError(patientError(failure));
    } finally { setBusy(false); }
  }

  return <section id="digital-prescription" {...cardFocusState(focused,'rx')} className="clinical-surface focus-surface space-y-4 p-4 sm:p-5">
    <h3><FocusCard itemId="rx" selectedId={focused} visual="trigger" onSelect={onFocus}
      className="flex w-full items-center gap-2 rounded-lg border-b border-slate-200 px-2 font-semibold">
      <Pill className="h-4 w-4 text-sky-800" aria-hidden /> Digital prescription
    </FocusCard></h3>
    {canPrescribe && <SuggestedRegimen shared={consultationCode !== undefined} code={code} diagnosis={diagnosis} setCode={onConsultationCode ?? setManualCode} setDiagnosis={setDiagnosis}
      inhouse={inhouse} disabled={blocked} onAdd={addSuggestions} onUseDiagnosis={onConsultationDiagnosis} />}
    {canPrescribe && <button type="button" className="clinical-button" disabled={blocked || items.length >= 50}
      onClick={() => void repeatPrescription()}>Repeat Last Rx</button>}
    {canPrescribe && !onConsultationDraft && <label className="block text-sm font-semibold">Follow-up date
      <input type="date" className="clinical-field ml-2" value={followUp} disabled={blocked} onChange={event => setFollowUp(event.target.value)} />
    </label>}
    {(!!review.warnings?.length || !!review.overlaps?.length) && <aside className="space-y-2 rounded-xl border border-amber-400 bg-amber-50 p-3 text-amber-950">
      {review.overlaps?.map(pair => <div role="alert" key={JSON.stringify(pair)}>
        <strong>Possible duplicate medication · {pair.ingredient} · {pair.strength}</strong>
        {[pair.first_id, pair.second_id].map((id, i) => <div key={id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
          {i ? pair.second_name : pair.first_name}
          {!blocked && <button type="button" className="p-2 font-semibold underline"
            aria-label={`Remove duplicate ${i ? pair.second_name : pair.first_name}`}
            onClick={() => setItems(current => current.filter(entry => entry.drug_id !== id))}>Remove</button>}
        </div>)}
      </div>)}
      {!!review.warnings?.length && <p role="alert" className="font-semibold">Recorded allergy match</p>}
      <ul className="list-inside list-disc text-sm">
        {review.warnings.map(warning => <li key={JSON.stringify(warning)}>{warning.drug_name} matches {warning.recorded_allergy}</li>)}
      </ul>
      {!signed && !!review.overlaps?.length && <label className="block text-sm">Clinical justification (optional)
        <input className="clinical-field mt-1 w-full" maxLength={500} disabled={busy} value={reason}
          onChange={event => { setReason(event.target.value); setAcknowledged(null); }} />
      </label>}
      {!signed && <label className="flex items-center gap-2 text-sm font-semibold">
        <input type="checkbox" checked={!!review.allergy_review && acknowledged === review.allergy_review} disabled={busy || !checked || !readyToSign || !!draft.drug_name.trim()}
          onChange={event => setAcknowledged(event.target.checked ? review.allergy_review : null)} />
        I reviewed all medication warnings and confirm this regimen is intentional.
      </label>}
    </aside>}
    {allergyStatus && !signed && <p role="status" className="text-sm text-amber-800">{allergyStatus} <button type="button" className="underline" onClick={() => setRetry(n => n + 1)}>Retry</button></p>}
    {!!items.length && <ul className="space-y-2">
      {items.map((item, index) => <li key={item.drug_id || item.drug_name} className={`space-y-1 rounded-xl border p-3 ${item.drug_id && flagged.has(item.drug_id) ? 'border-amber-500 bg-amber-50' : 'border-slate-200 bg-white'}`}>
        <div className="flex justify-between gap-2">
          <div className="flex flex-wrap items-baseline gap-2"><p className="font-semibold text-slate-900">{item.drug_name}</p>
          {item.snomed_ct_code && <p className="text-xs tabular-nums text-slate-600">SNOMED CT {item.snomed_ct_code}</p>}</div>
          {!blocked && <button type="button" aria-label={`Remove ${item.drug_name}`} className="clinical-button" onClick={() => setItems(current => current.filter((_, i) => i !== index))}>
            <Trash2 className="h-4 w-4" aria-hidden />
          </button>}
        </div>
        <fieldset className="grid gap-2 sm:grid-cols-3 xl:grid-cols-5" disabled={blocked}>
          {(['dosage', 'frequency', 'route'] as const).map(field => <label key={field} className="text-xs font-semibold capitalize">
            {field}<input className="clinical-field mt-1 w-full" value={item[field] ?? ''} maxLength={field === 'route' ? 50 : 100}
              onChange={event => change(index, { [field]: event.target.value })} />
          </label>)}
          <label className="text-xs font-semibold">Days<input type="number" min="1" max="365" className="clinical-field mt-1 w-full"
            value={item.duration_days || ''} onChange={event => change(index, {duration_days: Number(event.target.value)})} /></label>
          <label className="text-xs font-semibold">Quantity<input type="number" min="1" max="10000" className="clinical-field mt-1 w-full"
            value={item.quantity || ''} onChange={event => change(index, {quantity: Number(event.target.value)})} /></label>
          <label className="text-xs font-semibold sm:col-span-3 xl:col-span-5">Instructions<input className="clinical-field mt-1 w-full"
            value={item.instructions ?? ''} maxLength={1000} onChange={event => change(index, {instructions: event.target.value})} /></label>
        </fieldset>
        {!blocked && <div className="flex flex-wrap gap-x-5 gap-y-1">
          <QuickChoices label="Frequency" choices={frequencyChoices} selected={[item.frequency]} onPick={frequency => change(index, { frequency })} />
          <QuickChoices label="Timing" choices={timingChoices} selected={item.meal_timing ?? []} onPick={timing => {
            const selected = item.meal_timing ?? [];
            const meal_timing = selected.includes(timing) ? selected.filter(value => value !== timing)
              : [...selected.filter(value => value === 'With Water' || timing === 'With Water'), timing];
            change(index, { meal_timing });
          }} />
          <QuickChoices label="Duration" choices={durationChoices} selected={[item.duration_days]}
            format={day => day + 'd'} onPick={duration_days => change(index, { duration_days })} />
        </div>}
        {blocked && !!item.meal_timing?.length && <p className="text-sm text-slate-700">{item.meal_timing.join(' · ')}</p>}
      </li>)}
    </ul>}
    {!blocked && <form onSubmit={addEntry} className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
      <MedicineCatalog added={items} value={draft.drug_name} selected={draft.drug_id} onPick={addCatalog} inhouse={inhouse} favorites={allowFavorites}
        onChange={value => setDraft(current => ({ ...current, drug_name: value, drug_id: undefined, snomed_ct_code: undefined,
          route: current.drug_id ? '' : current.route }))} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-slate-600">{draft.drug_id ? 'Catalog medicine selected.' : 'Choose a catalog result or add the medicine as free text.'}</p>
        <button type="submit" className="clinical-button" disabled={!draft.drug_name.trim() || items.length >= 50}>
          <Plus className="h-4 w-4" aria-hidden /> Add medicine
        </button>
      </div>
    </form>}
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
    {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
    <div className="flex flex-wrap gap-2">
      <button className="clinical-button" type="button" disabled={!items.length} onClick={() => setPreview(true)}>
        <Printer className="h-4 w-4" aria-hidden /> Preview prescription
      </button>
      {canPrescribe && <button className="clinical-button" type="button" disabled={blocked || !items.length} onClick={() => void saveTemplate()}>Save as My Template</button>}
      {signed && <div className="flex items-center gap-2">
        <select aria-label="Prescription paper size" className="clinical-field" value={pdfSize}
          onChange={event => setPdfSize(event.target.value === 'A5' ? 'A5' : 'A4')}><option>A4</option><option>A5</option></select>
        <button className="clinical-button" type="button" disabled={busy} onClick={() => void printPdf()}><Printer className="h-4 w-4" aria-hidden /> Print Rx PDF</button>
      </div>}
      {canPrescribe && !onConsultationDraft && <button className="clinical-primary" type="button"
        disabled={busy || signed || !readyToSign || !!blocker}
        onClick={() => void sign()}>
        {signed ? 'Signed' : draftId ? 'Retry signing' : 'Save and sign prescription'}
      </button>}
    </div>
    {preview && !sessionIssue && <DigitalRxModal onClose={() => setPreview(false)} patientId={patientId} doctorName={doctorName} department={department}
      diagnosis={assessment} prescriptions={items} signed={signed}
      issuedAt={signedPrescription?.signed_at}
      vitals={signed && signedPrescription ? signedPrescription.clinical_context?.vitals : vitals} />}
  </section>;
}
