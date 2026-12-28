import { useEffect, useLayoutEffect, useId, useState, type KeyboardEvent } from 'react';
import { Search, Star } from 'lucide-react';
import { clinicalApi, patientError, pharmacyApi, type DiagnosisSuggestion, type MedicineMatch } from '../../api';
import { StatusPill } from '../ui/ClinicalUI';

export const ICD10_PATTERN = /^[A-Z][0-9]{2}(?:\.[A-Z0-9]{1,5})?$/i;

export function MedicineStock({ medicine }: { medicine: MedicineMatch }) {
  if (medicine.stock_status === 'IN_STOCK') return <StatusPill tone="positive">In stock · {medicine.available_qty}</StatusPill>;
  if (medicine.stock_status === 'LOW_STOCK') return <StatusPill tone="warning">Low stock · {medicine.available_qty}</StatusPill>;
  return <StatusPill>External Rx</StatusPill>;
}

export function MedicineCatalog({ added = [], value, selected, onChange, onPick, inhouse = false, favorites = false, allowStockFilter = true }: {
  added?: { drug_id?: string | null }[]; value: string; selected?: string; onChange: (value: string) => void; onPick: (medicine: MedicineMatch) => void;
  inhouse?: boolean; favorites?: boolean; allowStockFilter?: boolean;
}) {
  const id = useId();
  const [focused, setFocused] = useState(false);
  const [inStock, setInStock] = useState(false);
  const [response, setResponse] = useState<{key: string; items: MedicineMatch[]}>();
  const [picked, setPicked] = useState<MedicineMatch>();
  const [index, setIndex] = useState(-1);
  const [status, setStatus] = useState('');
  const [favoriteError, setFavoriteError] = useState('');
  const [savingFavorite, setSavingFavorite] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [serverMode, setServerMode] = useState<boolean>();
  const showStock = serverMode ?? inhouse;
  const filterStock = showStock && allowStockFilter && inStock;
  const query = value.trim();
  const [full, setFull] = useState(false);
  const quick = !full && !filterStock && /^[a-z]{2,}(?:\s+\d.*)?$/i.test(query);
  const resultKey = JSON.stringify([query, filterStock, reload, quick]);
  const duplicate = (item: MedicineMatch) => added.some(entry => entry.drug_id === item.id);
  const results = response?.key === resultKey ? response.items : [];
  const open = focused && !selected && query.length >= 2;
  const [placement, setPlacement] = useState({ above: false, height: 280 });
  useLayoutEffect(() => {
    const box = document.getElementById(id)?.parentElement;
    if (!open || !box) return;
    const viewport = window.visualViewport;
    function measure() {
      const rect = box!.getBoundingClientRect();
      const top = viewport?.offsetTop ?? 0;
      const bottom = top + (viewport?.height ?? window.innerHeight);
      const footer = document.querySelector('[data-consultation-footer]')?.getBoundingClientRect().top;
      const below = Math.min(footer ?? bottom, bottom) - rect.bottom;
      const aboveSpace = rect.top - Math.max(top, document.querySelector('header')?.getBoundingClientRect().bottom ?? 0);
      const above = below < 300 && aboveSpace > below;
      const height = Math.max(0, Math.min(340, (above ? aboveSpace : below) - 10));
      setPlacement(old => old.above === above && old.height === height ? old : { above, height });
    }
    function outside(event: PointerEvent) {
      if (!box?.contains(event.target as Node)) setFocused(false);
    }
    const boundary = document.querySelector('[data-consultation-footer]')?.getBoundingClientRect().top;
    if (boundary !== undefined && box.getBoundingClientRect().bottom > boundary - 8) {
      box.scrollIntoView({ block: 'center', behavior: 'instant' });
    }
    measure();
    window.addEventListener('scroll', measure, true);
    window.addEventListener('resize', measure);
    viewport?.addEventListener('resize', measure);
    document.addEventListener('pointerdown', outside);
    return () => {
      window.removeEventListener('scroll', measure, true);
      window.removeEventListener('resize', measure);
      viewport?.removeEventListener('resize', measure);
      document.removeEventListener('pointerdown', outside);
    };
  }, [open, id, status]);
  useLayoutEffect(() => {
    if (open && index >= 0) document.getElementById(id + '-' + index)?.scrollIntoView({ block: 'nearest' });
  }, [id, open, index]);
  useEffect(() => {
    setResponse(undefined); setIndex(-1); setStatus('');
    if (!open) return;
    const abort = new AbortController();
    const timer = window.setTimeout(async () => {
      setStatus('Searching medicines…');
      try {
        const found = await pharmacyApi.searchDrugs(query, filterStock, abort.signal, quick);
        if (!abort.signal.aborted) {
          setServerMode(found.has_inhouse_pharmacy);
          setResponse({key: resultKey, items: found.items});
          setStatus(found.items.length ? '' : filterStock
            ? 'No matching stock. Clear In-stock only to search the full catalogue.'
            : 'No match. Check the medicine name, strength and units.');
        }
      } catch (failure) {
        if (!abort.signal.aborted) setStatus(patientError(failure));
      }
    }, 140);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [query, filterStock, open, resultKey, quick]);

  async function toggleFavorite(medicine: MedicineMatch) {
    setSavingFavorite(medicine.id);
    setFavoriteError('');
    try {
      await pharmacyApi.setFavorite(medicine.id, !medicine.is_doctor_favorite);
      document.getElementById(id)?.focus();
      setReload(current => current + 1);
    } catch (failure) { setFavoriteError(patientError(failure)); }
    finally { setSavingFavorite(null); }
  }

  function select(medicine: MedicineMatch) {
    if (duplicate(medicine)) return;
    setPicked(medicine);
    onPick(medicine);
    setFocused(false);
  }
  function keyboard(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') {
      setFocused(false);
      return;
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setFocused(true);
      const step = event.key === 'ArrowDown' ? 1 : -1;
      let next = index < 0 && step < 0 ? results.length - 1 : index + step;
      while (results[next] && duplicate(results[next])) next += step;
      if (results[next]) setIndex(next);
    }
    if (event.key === 'Enter' && open && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (index >= 0 && results[index]) select(results[index]);
    }
  }

  return <div className="relative space-y-2" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false);
  }}>
    <div className="flex flex-wrap justify-between gap-2 text-sm font-semibold">
      <label htmlFor={id}><Search className="mr-1 inline h-4 w-4 text-sky-700" aria-hidden /> Medicine</label>
      {showStock && allowStockFilter && <label className="flex items-center gap-2">
        <input checked={inStock} type="checkbox" onChange={event => {
          setInStock(event.target.checked); setFocused(true);
          document.getElementById(id)?.focus();
        }} /> In-stock only
      </label>}
    </div>
    <input id={id} className="clinical-field w-full" role="combobox" aria-autocomplete="list"
      aria-expanded={open} aria-controls={id + '-results'}
      aria-activedescendant={open && index >= 0 ? id + '-' + index : undefined}
      required maxLength={255} value={value} autoComplete="off" placeholder="Name, ingredient, strength or SNOMED CT code"
      onClick={() => setFocused(true)} onFocus={() => setFocused(true)} onKeyDown={keyboard}
      onChange={event => { setFull(false); setFocused(true); onChange(event.target.value); }} />
    {selected && picked?.id === selected && <p role="status" className="text-sm text-sky-900">
      <strong>{picked.strength || 'Strength unavailable'}</strong> · {picked.dose_form || picked.drug_type}
    </p>}
    {open && <div style={{ maxHeight: placement.height, marginTop: 0 }}
      className={`absolute inset-x-0 z-30 flex flex-col overflow-auto rounded-xl border border-slate-300 bg-white shadow-xl ${placement.above ? 'bottom-full' : 'top-full'}`}>
      {status && <p role="status" className="px-3 py-2 text-sm text-slate-700">{status}</p>}
      {favoriteError && <p role="alert" className="px-3 py-2 text-sm text-rose-800">{favoriteError}</p>}
      <ul id={id + '-results'} role="listbox" aria-label="Medicines" className="max-h-72 overflow-auto">
        {results.map((medicine, i) => <li key={medicine.id} role="presentation"
          className={`flex items-start border-b border-slate-100 last:border-0 ${i === index ? 'bg-sky-100' : 'hover:bg-sky-50'}`}>
          <div id={id + '-' + i} role="option" aria-disabled={duplicate(medicine)} aria-selected={i === index} className="min-w-0 flex-1 cursor-pointer px-3 py-2"
            onMouseEnter={() => !duplicate(medicine) && setIndex(i)} onMouseDown={event => event.preventDefault()} onClick={() => select(medicine)}>
          <p className="text-sm font-semibold text-slate-900">{medicine.name} {duplicate(medicine) && <StatusPill>Already added</StatusPill>}</p>
          <p className="text-xs text-slate-700">{[medicine.generic_name !== medicine.name && medicine.generic_name, medicine.substance_name].filter(Boolean).join(' · ')}</p>
          <p className="text-xs text-slate-600">{[medicine.dose_form || medicine.drug_type, medicine.route_of_administration].filter(Boolean).join(' · ')}</p>
          <div className="mt-1 flex flex-wrap gap-2">
            <StatusPill tone="info">{medicine.strength || 'Strength unavailable'}</StatusPill>
            {showStock && <MedicineStock medicine={medicine} />}
            {medicine.snomed_ct_code && <StatusPill>SNOMED CT {medicine.snomed_ct_code}</StatusPill>}
          </div></div>
          {favorites && <button type="button" className="clinical-button m-2" disabled={savingFavorite !== null}
            aria-label={`Favorite ${medicine.name}`} aria-pressed={medicine.is_doctor_favorite}
            onMouseDown={event => event.preventDefault()} onClick={() => void toggleFavorite(medicine)}>
            <Star aria-hidden className={`h-4 w-4 ${medicine.is_doctor_favorite ? 'fill-amber-400 text-amber-700' : 'text-slate-600'}`} />
          </button>}
        </li>)}
      </ul>
      {quick && results.length > 0 && <button type="button" className="shrink-0 border-t p-2 text-sm font-semibold text-sky-800"
        onMouseDown={event => event.preventDefault()} onClick={() => {
          document.getElementById(id)?.focus();
          setFull(true);
        }}>Search full catalogue</button>}
    </div>}
  </div>;
}

export function SuggestedRegimen({ shared, code, diagnosis, setCode, setDiagnosis, onAdd, disabled, inhouse, onUseDiagnosis }: {
  shared?: boolean; code: string; diagnosis: string; setCode: (value: string) => void; setDiagnosis: (value: string) => void;
  onAdd: (items: DiagnosisSuggestion[]) => void; disabled: boolean; inhouse: boolean;
  onUseDiagnosis?: (name: string) => void;
}) {
  const [rows, setRows] = useState<DiagnosisSuggestion[]>([]);
  const [choice, setChoice] = useState('');
  const [status, setStatus] = useState('');
  useEffect(() => {
    setRows([]); setChoice(''); setStatus('');
    const submittedCode = code.trim();
    if (submittedCode && !ICD10_PATTERN.test(submittedCode)) return;
    if (!submittedCode && diagnosis.trim().length < 2) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setStatus('Checking saved regimens…');
      try {
        const result = await clinicalApi.getDiagnosisSuggestions(submittedCode ? { icd10_code: submittedCode }
          : { q: diagnosis.trim() }, controller.signal);
        if (controller.signal.aborted) return;
        setRows(result);
        const codes = new Set(result.map(item => item.icd10_code));
        if (codes.size === 1) setChoice(result[0].icd10_code);
        setStatus(result.length ? '' : 'No saved regimen for this diagnosis.');
      } catch (failure) {
        if (!controller.signal.aborted) setStatus(patientError(failure));
      }
    }, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [code, diagnosis]);
  const diagnoses = [...new Map(rows.map(item => [item.icd10_code, item.diagnosis_name]))];
  const visible = rows.filter(item => item.icd10_code === choice);
  return <section className="space-y-3 rounded-xl border border-sky-200 bg-sky-50 p-3" aria-label="Suggested regimen">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h4 className="font-semibold text-slate-900">Suggested Regimen</h4>
      {visible.length > 0 && <button type="button" className="clinical-button" disabled={disabled}
        onClick={() => { setCode(choice); setDiagnosis(visible[0].diagnosis_name); onAdd(visible); }}>Add all to Rx</button>}
    </div>
    {shared ? <p className="text-sm text-slate-700">
      {[code, diagnosis].filter(Boolean).join(' · ') || 'Select an ICD-10 code or enter a diagnosis above to find saved regimens.'}
    </p> : <div className="grid gap-2 sm:grid-cols-[10rem_1fr]">
      <label className="text-sm font-medium">ICD-10 code
        <input className="clinical-field mt-1 w-full" maxLength={20} value={code}
          onChange={event => setCode(event.target.value.toUpperCase())} />
      </label>
      <label className="text-sm font-medium">Diagnosis name
        <input className="clinical-field mt-1 w-full" maxLength={100} value={diagnosis}
          onChange={event => setDiagnosis(event.target.value)} placeholder="Search saved diagnoses" />
      </label>
    </div>}
    {status && <p role="status" className="text-sm text-slate-700">{status}</p>}
    {diagnoses.length > 1 && <label className="block text-sm font-medium">Matching diagnoses
      <select className="clinical-field mt-1 w-full" value={choice} onChange={event => setChoice(event.target.value)}>
        <option value="">Choose one diagnosis</option>
        {diagnoses.map(([key, name]) => <option key={key} value={key}>{key} · {name}</option>)}
      </select>
    </label>}
    {onUseDiagnosis && !!visible.length && <button type="button" className="clinical-button" disabled={disabled}
      onClick={() => { setCode(choice); setDiagnosis(visible[0].diagnosis_name); onUseDiagnosis(visible[0].diagnosis_name); }}>
      Use {choice} · {visible[0].diagnosis_name} in assessment
    </button>}
    {!!visible.length && <ul className="space-y-2">
      {visible.map(item => <li key={item.template_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white p-2">
        <div><p className="text-sm font-semibold">{item.name}</p>
          <p className="text-xs text-slate-700">{item.default_dosage} · {item.default_frequency} · {item.default_duration_days} days · {item.route}</p>
          <p className="text-xs text-slate-600">{item.source === 'PERSONAL' ? 'My template' : item.source === 'HOSPITAL' ? 'Hospital template' : 'System template'}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">{inhouse && <MedicineStock medicine={item} />}
          <button type="button" className="clinical-button" disabled={disabled}
            onClick={() => {setCode(choice); setDiagnosis(item.diagnosis_name); onAdd([item]);}}>+ Add</button>
        </div>
      </li>)}
    </ul>}
  </section>;
}
