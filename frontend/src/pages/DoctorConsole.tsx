import { OpdCardPrint } from '../components/common/OpdCardPrint';
import { useEffect, useState } from 'react';
import { useOpdDay } from '../opdDay';
import { Link } from 'react-router-dom';
import { RefreshCw, Stethoscope } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { encountersApi } from '../services/api';
import { triageApi, type TriageVisit } from '../api';
import { Skeleton, EmptyState } from '../components/ui/ClinicalUI';
import type { Encounter } from '../types';

function VisitDetails({visit, handoff}: {visit: Encounter; handoff?: TriageVisit}) {
  const [now,setNow] = useState(Date.now);
  useEffect(() => {
    if (!handoff?.started_at) return;
    const tick = setInterval(()=>setNow(Date.now()), 15000);
    return ()=>clearInterval(tick);
  }, [handoff?.started_at]);
  if (!handoff || visit.patient_id !== handoff.patient_id || visit.doctor_id !== handoff.doctor_id) return null;
  const active = visit.status === 'IN_PROGRESS';
  return <span className="grid gap-1 text-sm">
    <strong>{handoff.name} · {handoff.uhid}</strong>
    {handoff.ready && <span className="font-semibold text-teal-800">{active ? 'Vitals recorded' : 'Vitals ready'}
      {handoff.handover_at && ' · '+new Date(handoff.handover_at).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'})+' IST'}</span>}
    {active && handoff.started_at && <span>Consulting · {Math.max(0,Math.floor((now-Date.parse(handoff.started_at))/60000))} min</span>}
  </span>;
}

export function DoctorConsole() {
  const { user } = useAuth();
  const [visits, setVisits] = useState<Encounter[]>();
  const [error, setError] = useState(false);
  const today = useOpdDay();
  const [revision, refresh] = useState(0);
  const [handoffs, setHandoffs] = useState<TriageVisit[]>();
  useEffect(() => {
    const controller = new AbortController();
    const load = () => triageApi.queue(controller.signal).then(setHandoffs).catch(() => {
      if (!controller.signal.aborted) setHandoffs(undefined);
    });
    void load();
    const timer = setInterval(() => { if (!document.hidden) void load(); }, 20000);
    return () => { clearInterval(timer); controller.abort(); };
  }, [revision]);
  useEffect(() => {
    if (!user?.id) return;
    let active = true;
    setError(false);
    setVisits(undefined);
    encountersApi.list({ doctor_id: user.id, target_date: today, page_size: 100 }).then(({items}) => {
      if (active) setVisits(items.filter(v => v.doctor_id === user.id &&
        ['CHECKED_IN', 'IN_PROGRESS'].includes(v.status)));
    }).catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [user?.id, revision, today]);

  return <div className="space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-4 rounded-2xl bg-teal-950 p-6 text-white">
      <div><p className="text-sm text-teal-100">{user?.full_name} · {user?.department || 'Outpatient care'}</p>
        <h1 className="mt-1 text-3xl font-semibold">Doctor Console</h1></div>
      <Link className="rounded-lg bg-white px-4 py-3 font-semibold text-teal-950" to="/queue">View OPD queue</Link>
    </header>
    <nav aria-label="Clinical shortcuts" className="flex flex-wrap gap-3">
      <Link className="clinical-button" to="/appointments">Appointments</Link>
      <Link className="clinical-button" to="/patients">Patient records</Link>
      <Link className="clinical-button" to="/ipd">Inpatient rounds</Link>
    </nav>
    <section className="clinical-panel space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-lg font-semibold"><Stethoscope size={20}/> My active visits today</h2>
        <button className="clinical-button" onClick={()=>refresh(n=>n+1)}><RefreshCw size={16}/> Refresh</button>
      </div>
      {error ? <p role="alert">Visits could not load. Refresh to retry.</p> :
        !visits ? <Skeleton label="Loading assigned visits"/> :
        !visits.length ? <EmptyState title="No active visits in this list">Check the OPD queue for arrivals or open a previous visit in Doctor Consultation.</EmptyState> :
        visits.map(v => <div key={v.id} className="flex flex-wrap items-center gap-2"><Link to={'/emr?encounter_id='+v.id}
          className="flex flex-1 flex-wrap items-center gap-3 rounded-xl border p-4 hover:border-teal-500 focus-visible:ring-2">
          <strong className="rounded-lg bg-teal-50 p-2 text-teal-900">Token {v.token_number ?? '—'}</strong>
          <VisitDetails visit={v} handoff={handoffs?.find(h=>h.id===v.id)} />
          <span className="flex-1">{v.department} · {v.status === 'IN_PROGRESS' ? 'In consultation' : 'Waiting'}</span>
          {v.priority !== 'NORMAL' && <strong className="text-rose-800">{v.priority}</strong>}
          <span className="font-semibold text-teal-800">{v.status === 'IN_PROGRESS' ? 'Resume consultation' : 'Open consultation'} →</span>
        </Link>{v.encounter_type === 'OPD' && <OpdCardPrint id={v.id} doctorId={v.doctor_id} />}</div>)}
    </section>
  </div>;
}
