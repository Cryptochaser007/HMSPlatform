import { useEffect, useState } from 'react';
import { clinicalApi, patientError, type ConsultationLabOrder, type ConsultationRadiologyOrder } from '../../api';
import { ClinicalStatus, EmptyState, Skeleton, StatusPill } from '../ui/ClinicalUI';

const modalities = ['XRAY', 'CT', 'MRI', 'ULTRASOUND', 'MAMMOGRAPHY', 'FLUOROSCOPY', 'PET'];
const priorities = ['ROUTINE', 'URGENT', 'STAT'];

export function ConsultationOrders({ kind, labs, scans, setLabs, setScans, editable }: {
  kind: 'lab' | 'radiology'; labs: ConsultationLabOrder[]; scans: ConsultationRadiologyOrder[];
  setLabs: (items: ConsultationLabOrder[]) => void; setScans: (items: ConsultationRadiologyOrder[]) => void;
  editable: boolean;
}) {
  const [catalog, setCatalog] = useState<{ id: string; name: string; code: string }[]>([]);
  const [search, setSearch] = useState('');
  const [test, setTest] = useState('');
  const [modality, setModality] = useState('XRAY');
  const [bodyPart, setBodyPart] = useState('');
  const [priority, setPriority] = useState('ROUTINE');
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    if (kind !== 'lab') return;
    const controller = new AbortController();
    clinicalApi.consultationLabTests(controller.signal).then(setCatalog)
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(patientError(failure)); })
      .finally(() => { if (!controller.signal.aborted) setCatalogLoading(false); });
    return () => controller.abort();
  }, [kind]);
  const matching = catalog.filter(item => (item.name + ' ' + item.code).toLowerCase().includes(search.trim().toLowerCase()));
  const isLab = kind === 'lab';
  const ordered = isLab ? labs : scans;
  return <section className="clinical-surface space-y-3 p-4">
    <h3 className="font-semibold">{isLab ? 'Lab orders' : 'Radiology orders'}</h3>
    {editable && <form className="flex flex-wrap items-end gap-3" onSubmit={event => {
      event.preventDefault();
      if (isLab && test && !labs.some(line => line.test_id === test) && labs.length < 25) {
        setLabs([...labs, { test_id: test, priority }]); setTest('');
      } else if (!isLab && bodyPart.trim() && scans.length < 25) {
        setScans([...scans, { modality, body_part: bodyPart.trim(), priority }]); setBodyPart('');
      }
    }}>
      {isLab ? <>
        <label className="text-sm">Search lab tests
          <input className="clinical-field block" value={search} onChange={event => { setSearch(event.target.value); setTest(''); }} />
        </label>
        <label className="text-sm">Test
          <select disabled={catalogLoading} className="clinical-field block max-w-full" required value={test} onChange={event => setTest(event.target.value)}>
            <option value="">{catalogLoading ? 'Loading lab catalog…' : 'Select test'}</option>
            {matching.map(item => <option key={item.id} value={item.id}>{item.name} · {item.code}</option>)}
          </select>
        </label>
      </> : <>
        <label className="text-sm">Modality<select className="clinical-field block" value={modality} onChange={event => setModality(event.target.value)}>
          {modalities.map(item => <option key={item}>{item}</option>)}
        </select></label>
        <label className="text-sm">Body part<input className="clinical-field block" value={bodyPart} required maxLength={200}
          onChange={event => setBodyPart(event.target.value)} /></label>
      </>}
      <label className="text-sm">Priority<select className="clinical-field block" value={priority} onChange={event => setPriority(event.target.value)}>
        {priorities.map(item => <option key={item}>{item}</option>)}
      </select></label>
      <button className="clinical-button" disabled={ordered.length >= 25 || (isLab && (!test || labs.some(line => line.test_id === test)))} type="submit">
        Add order
      </button>
    </form>}
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
    {isLab && !catalogLoading && !matching.length && !error && <p className="text-sm text-slate-600">No matching tests in this hospital's lab catalog.</p>}
    {ordered.length > 0 ? <ul className="divide-y divide-slate-200" aria-label="Draft orders">
      {ordered.map((order, index) => <li key={index} className="flex items-center justify-between gap-2 py-2 text-sm">
        <span>{'test_id' in order ? catalog.find(item => item.id === order.test_id)?.name ?? 'Lab test' : order.modality + ' · ' + order.body_part}
          {' · ' + order.priority}</span>
        {editable && <button type="button" className="clinical-button" onClick={() => isLab
          ? setLabs(labs.filter((_, i) => index !== i)) : setScans(scans.filter((_, i) => index !== i))}>Remove</button>}
      </li>)}
    </ul> : <p className="text-sm text-slate-600">No draft orders.</p>}
  </section>;
}

export function ConsultationResults({ encounterId }: { encounterId: string }) {
  const [history, setHistory] = useState<Awaited<ReturnType<typeof clinicalApi.consultationHistory>>>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    clinicalApi.consultationHistory(encounterId, controller.signal).then(setHistory)
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(patientError(failure)); });
    return () => controller.abort();
  }, [encounterId, revision]);
  return <section className="clinical-surface space-y-4 p-4">
    <div className="flex items-center justify-between gap-2">
      <h3 className="font-semibold">Patient history and verified results</h3>
      <button type="button" className="clinical-button" onClick={() => { setError(''); setHistory(undefined); setRevision(n => n + 1); }}>Refresh</button>
    </div>
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
    {!history && !error && <Skeleton label="Loading patient results" />}
    {history && <>
      {!history.labs.length && !history.radiology.length && !history.notes.length && <EmptyState title="No notes or diagnostic orders" />}
      {history.labs.map(order => <details key={order.id} className="rounded-lg border border-slate-200 p-3">
        <summary className="cursor-pointer font-medium">{order.name} <ClinicalStatus value={order.status} />
          {order.tat_breached && <StatusPill tone="warning">Lab turnaround target exceeded</StatusPill>}
        </summary>
        {order.results.length ? <ul className="mt-2 divide-y divide-slate-200">
          {order.results.map(result => <li key={result.id} className="flex flex-wrap items-center gap-2 py-2 text-sm tabular-nums">
            <strong>{result.parameter_name}</strong><span>{result.value} {result.unit}</span>
            {result.reference_range && <span className="text-slate-600">Ref. {result.reference_range}</span>}
            {result.is_abnormal && <StatusPill tone="warning">{result.flag || 'Abnormal'}</StatusPill>}
          </li>)}
        </ul> : <p className="mt-2 text-sm text-slate-600">Awaiting verified results.</p>}
      </details>)}
      {history.radiology.map(order => <details key={order.id} className="rounded-lg border border-slate-200 p-3">
        <summary className="cursor-pointer font-medium">{order.modality} · {order.body_part} <ClinicalStatus value={order.status} /></summary>
        {order.report ? <div className="mt-2 space-y-2 text-sm">
          {order.report.is_critical && <StatusPill tone="warning">Critical result</StatusPill>}
          <p><strong>Findings</strong> {order.report.findings}</p>
          <p><strong>Impression</strong> {order.report.impression}</p>
          {order.report.recommendation && <p><strong>Recommendation</strong> {order.report.recommendation}</p>}
        </div> : <p className="mt-2 text-sm text-slate-600">Awaiting a verified report.</p>}
      </details>)}
      {history.notes.map(note => <details key={note.id} className="rounded-lg border border-slate-200 p-3">
        <summary className="cursor-pointer font-medium">
          {note.created_at && new Date(note.created_at).toLocaleDateString('en-IN')} · {note.note_type} {note.is_amendment ? 'amendment' : 'note'}
          {' '}{note.finalized_at && <StatusPill tone="positive">Signed</StatusPill>}
        </summary>
        <dl className="mt-2 grid gap-2 text-sm sm:grid-cols-2">
          {(['subjective', 'objective', 'assessment', 'plan'] as const).map(key => <div key={key}>
            <dt className="font-semibold capitalize">{key}</dt><dd className="whitespace-pre-wrap">{note[key] || '—'}</dd>
          </div>)}
        </dl>
      </details>)}
    </>}
  </section>;
}
