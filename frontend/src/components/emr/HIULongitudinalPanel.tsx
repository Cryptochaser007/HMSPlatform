import { ClearSelection } from '../ui/ClinicalUI';
import { cardFocusState, FocusCard, useFocusGroup } from '../ui/FocusCard';
import { useState, useEffect, useRef, useCallback } from 'react';
import { abdmApi } from '../../services/api';
import { AbdmConsentArtefact, LongitudinalTimelineRecord } from '../../types';
import { Building2, Stethoscope, Pill, FileText, Activity } from 'lucide-react';

const types = ['OPConsultation', 'Prescription', 'DiagnosticReport', 'DischargeSummary'];
const day = 86_400_000;
const localInput = (value: number) => new Date(value - new Date(value).getTimezoneOffset() * 60000).toISOString().slice(0, 16);
const format = (value: string) => new Date(value).toLocaleString('en-IN', {dateStyle:'medium', timeStyle:'short'});

export function HIULongitudinalPanel({ encounterId }: { encounterId: string }) {
  const [from, setFrom] = useState(() => localInput(Date.now() - 30 * day));
  const [to, setTo] = useState(() => localInput(Date.now()));
  const [expiry, setExpiry] = useState(() => localInput(Date.now() + day));
  const [selected, setSelected] = useState(['Prescription']);
  const [consents, setConsents] = useState<AbdmConsentArtefact[]>([]);
  const [timeline, setTimeline] = useState<LongitudinalTimelineRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [available, setAvailable] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const generation = useRef(0);
  const staleTimer = useRef<number>();
  const documentFocus = useFocusGroup();

  const refresh = useCallback(async () => {
    const version = ++generation.current;
    if (document.hidden) {
      setTimeline([]);
      setConsents([]);
      setAvailable(false);
      return;
    }
    try {
      const {items} = await abdmApi.listHiuConsents(encounterId);
      if (version !== generation.current) return;
      const allowed = new Set(items.filter(c => c.status === 'GRANTED' && c.transfer === 'RECEIVED'
        && Date.parse(c.erase_at) > Date.now()).map(c => c.consent_id));
      setConsents(items);
      setTimeline(old => old.filter(r => allowed.has(r.consent_id)));
      const records = allowed.size ? (await abdmApi.getLongitudinalRecords(encounterId)).items : [];
      if (version !== generation.current) return;
      setTimeline(records.filter(r => allowed.has(r.consent_id) && Date.parse(r.erase_at) > Date.now()));
      setAvailable(true);
      // A stalled network must not keep a previously authorized history visible indefinitely.
      window.clearTimeout(staleTimer.current);
      staleTimer.current = window.setTimeout(() => {
        generation.current++;
        setTimeline([]);
        setConsents([]);
        setAvailable(false);
      }, 30000);
    } catch {
      if (version !== generation.current) return;
      setTimeline([]);
      setConsents([]);
      setAvailable(false);
    }
  }, [encounterId]);

  useEffect(() => {
    const update = () => { void refresh(); };
    update();
    const poll = window.setInterval(update, 15000);
    document.addEventListener('visibilitychange', update);
    return () => {
      generation.current++;
      window.clearTimeout(staleTimer.current);
      window.clearInterval(poll);
      document.removeEventListener('visibilitychange', update);
    };
  }, [refresh]);

  useEffect(() => {
    if (!timeline.length) return;
    const next = Math.min(...timeline.map(r => Date.parse(r.erase_at)));
    const timer = window.setTimeout(() => {
      setTimeline(old => old.filter(r => Date.parse(r.erase_at) > Date.now()));
    }, Math.min(2147483647, Math.max(0, next - Date.now())));
    return () => window.clearTimeout(timer);
  }, [timeline]);

  async function submit(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setMessage('');
    setError('');
    try {
      await action();
      setMessage(success);
    } catch {
      setError('The request could not be confirmed. Refresh its status before trying again.');
    } finally {
      await refresh();
      setBusy(false);
    }
  }

  return (<div className="space-y-4">
    <div className="grid gap-4 xl:grid-cols-2">
      <form className="clinical-surface p-5 space-y-4 text-sm" onSubmit={event => {
        event.preventDefault();
        if (!(from < to && to <= localInput(Date.now()) && expiry > localInput(Date.now())
            && expiry <= localInput(Date.now() + 30 * day))) {
          setError('Select a past record period and a future expiry within 30 days.');
          return;
        }
        void submit(() => abdmApi.requestHiuConsent({
          encounter_id: encounterId, purpose_code: 'CAREMGT', hi_types: selected,
          date_from: new Date(from).toISOString(), date_to: new Date(to).toISOString(),
          data_erase_at: new Date(expiry).toISOString(),
        }), 'Request sent. Awaiting confirmation and patient consent.');
      }}>
        <h3 className="font-semibold text-base">Request history for this consultation</h3>
        <p className="text-slate-600">Care management · View only. Request only records needed for this visit. The patient can deny or revoke access.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <label>Records from<input required type="datetime-local" className="clinical-field block w-full" value={from} onChange={e => setFrom(e.target.value)} /></label>
          <label>Records through<input required type="datetime-local" className="clinical-field block w-full" value={to} onChange={e => setTo(e.target.value)} /></label>
          <label className="sm:col-span-2">Erase records by (local time)<input required type="datetime-local" className="clinical-field block w-full" value={expiry} onChange={e => setExpiry(e.target.value)} /></label>
        </div>
        <fieldset className="flex flex-wrap gap-2"><legend className="mb-2">Record types</legend>
          {types.map(t => <button type="button" key={t} aria-pressed={selected.includes(t)}
            className="rounded-lg border px-3 py-2 aria-pressed:bg-brand-600 aria-pressed:text-white"
            onClick={() => setSelected(old => old.includes(t) ? old.filter(v => v !== t) : [...old, t])}>{t}</button>)}
        </fieldset>
        <button className="clinical-button" disabled={!available || busy || !selected.length}>Request consent</button>
        {!available && <p role="status">History unavailable. Check the verified doctor, linked ABHA and hospital connection.</p>}
        {message && <p role="status">{message}</p>}
        {error && <p role="alert" className="text-rose-700">{error}</p>}
      </form>
      <section className="clinical-surface p-5 text-sm space-y-3">
        <div className="flex justify-between items-center"><h3 className="font-semibold text-base">Requests and provider grants</h3>
          <button className="clinical-button" onClick={() => void refresh()}>Refresh</button>
        </div>
        {!consents.length && <p>No requests available for this visit.</p>}
        {consents.map(c => <article key={c.consent_id || c.request_id} className="rounded-xl border p-3 space-y-2">
          <div className="flex flex-wrap justify-between gap-2"><strong>{c.hip_id || c.purpose_text}</strong>
            <span className="status-pill">{c.status}{c.status === 'GRANTED' && ' · ' + c.transfer}</span></div>
          <p>{c.hi_types.join(', ')}</p>
          <p className="text-xs text-slate-600">{format(c.date_range.from)} – {format(c.date_range.to)} · Expires {format(c.erase_at)}</p>
          {c.status === 'REQUESTED' && <button disabled={busy} className="clinical-button"
            onClick={() => void submit(() => abdmApi.refreshHiuConsent(c.request_id), 'Status update requested.')}>Check with consent manager</button>}
          {c.status === 'GRANTED' && c.consent_id && c.transfer === 'READY' && <button disabled={busy}
            className="clinical-button" onClick={() => void submit(() => abdmApi.fetchHiuHealthInfo(encounterId, c.consent_id!), 'Waiting for encrypted records.')}>Fetch records</button>}
        </article>)}
      </section>
    </div>
    {/* Decrypted Longitudinal Health Record Timeline */}
      <div className="clinical-surface space-y-5 p-4 sm:p-6">
        <div className="flex items-center justify-between border-b border-slate-200 pb-3">
          <div>
            <h4 className="text-base font-bold text-slate-900">
              External health record timeline
            </h4>
            <p className="text-xs text-slate-500">
              Only current grants are displayed. Access is rechecked every 15 seconds.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="status-pill">{timeline.length} records</span>
            {documentFocus.selected && <ClearSelection onClick={documentFocus.clear} />}
          </div>
        </div>

        {timeline.length === 0 ? (
          <div className="p-8 text-center bg-slate-50 rounded-xl border border-dashed border-slate-300 text-xs text-slate-500">
            Records appear here once all pages for a provider have been verified.
          </div>
        ) : (
          <div className="space-y-3 border-l-2 border-sky-200 pl-3 sm:pl-5">
            {timeline.map((rec) => (
              <div
                key={rec.consent_id + ':' + rec.bundle_id} {...cardFocusState(documentFocus.selected,rec.consent_id + ':' + rec.bundle_id)}
                className="focus-surface rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <FocusCard itemId={rec.consent_id + ':' + rec.bundle_id} selectedId={documentFocus.selected} visual="trigger" onSelect={documentFocus.toggle}
                        className="rounded-lg px-2 text-sm font-semibold text-slate-900">{rec.document_type}</FocusCard>
                      <span className="text-[10px] font-mono bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded-full">
                        {rec.hip_id}
                      </span>
                    </div>
                    <div className="text-xs text-slate-600 flex flex-wrap items-center gap-3 mt-1">
                      <span className="flex items-center gap-1">
                        <Building2 className="w-3.5 h-3.5 text-brand-600" /> {rec.facility_name}
                      </span>
                      <span className="flex items-center gap-1">
                        <Stethoscope className="w-3.5 h-3.5 text-slate-500" /> {rec.practitioner_name}
                      </span>
                    </div>
                  </div>
                  <div className="text-xs font-mono text-slate-500">
                    {new Date(rec.date).toLocaleDateString('en-IN', {
                      day: 'numeric',
                      month: 'short',
                      year: 'numeric',
                    })}
                  </div>
                </div>

                {rec.notes.map((line, index) => <p className="text-sm whitespace-pre-wrap" key={index}>{line}</p>)}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                  {rec.diagnoses.length > 0 && (
                    <div className="bg-white p-3 rounded-lg border border-slate-200">
                      <div className="font-bold text-slate-700 flex items-center gap-1 mb-1">
                        <FileText className="w-3.5 h-3.5 text-brand-600" /> Diagnoses
                      </div>
                      <ul className="list-disc list-inside text-slate-600 space-y-0.5">
                        {rec.diagnoses.map((d, idx) => (
                          <li key={idx}>{d}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {rec.medications.length > 0 && (
                    <div className="bg-white p-3 rounded-lg border border-slate-200">
                      <div className="font-bold text-slate-700 flex items-center gap-1 mb-1">
                        <Pill className="w-3.5 h-3.5 text-emerald-600" /> Prescribed Medications
                      </div>
                      <ul className="space-y-1 text-slate-600">
                        {rec.medications.map((m, idx) => (
                          <li key={idx}>
                            <span className="font-semibold text-slate-800">{m.name}</span>
                            {m.dosage ? ` — ${m.dosage}` : ''}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {(rec.observations.length > 0 || rec.diagnostic_reports.length > 0) && (
                    <div className="bg-white p-3 rounded-lg border border-slate-200">
                      <div className="font-bold text-slate-700 flex items-center gap-1 mb-1">
                        <Activity className="w-3.5 h-3.5 text-rose-500" /> Observations &amp; Reports
                      </div>
                      <ul className="space-y-1 text-slate-600">
                        {rec.observations.map((o, idx) => (
                          <li key={idx}>
                            {o.name}: <strong className="font-mono">{o.value ?? '—'} {o.unit}</strong>
                          </li>
                        ))}
                        {rec.diagnostic_reports.map((r, idx) => (
                          <li key={`r-${idx}`} className="text-[11px] text-slate-700">
                            <strong>{r.title}:</strong> {r.conclusion}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

