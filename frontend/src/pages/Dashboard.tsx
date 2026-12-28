import { useEffect, useState, type ReactNode } from 'react';
import { displayTime, visitDay, useOpdDay, arrival } from '../opdDay';
import { billingApi } from '../api';
import { Link } from 'react-router-dom';
import { ArrowUpRight, BedDouble, Clock, CreditCard, LayoutGrid, ShieldCheck, Stethoscope, Users } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { ABHA_UNAVAILABLE, useAbdmEnabled } from '../context/AbdmAvailability';
import { ClearSelection, EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { cardFocusState, FocusCard, useFocusGroup } from '../components/ui/FocusCard';
import { encountersApi, patientsApi, wardsApi } from '../services/api';
import type { Encounter, WardOccupancyStats } from '../types';

type DashboardData = { patients: number | null; waiting: number | null; queue: Encounter[]; beds: WardOccupancyStats | null };

function Metric({ id, title, value, detail, icon, active, onSelect }: {
  id: string; title: string; value: ReactNode; detail: string; icon: ReactNode;
  active: string | null; onSelect: (id: string) => void;
}) {
  return <FocusCard itemId={id} selectedId={active} onSelect={onSelect} className="clinical-surface min-w-0 space-y-4 p-4 sm:p-5">
    <span className="flex flex-wrap items-center justify-between gap-2">
      <span className="text-sm font-medium text-slate-600">{title}</span>
      <span className="rounded-lg bg-sky-50 p-2 text-sky-800">{icon}</span>
    </span>
    <span className="block text-3xl font-semibold tracking-tight text-slate-900 tabular-nums">{value}</span>
    <span className="block text-xs text-slate-600">{detail}</span>
  </FocusCard>;
}

type CashierData = {
  recent: {total:number; items:{receipt_number:string;payment_method:string;amount:number}[]};
  outstanding:number; ipd:number; net:number;
};
function BillingConsole() {
  const [data,set] = useState<CashierData>();
  const [error,fail] = useState(false);
  const [revision,refresh] = useState(0);
  const money = (n:number)=>Number(n).toLocaleString('en-IN',{style:'currency',currency:'INR'});
  useEffect(()=>{
    const c = new AbortController();
    const date = new Date(Date.now()+19800000).toISOString().slice(0,10);
    set(undefined); fail(false);
    Promise.all([
      billingApi.read<CashierData['recent']>('/receipts',{date_from:date,date_to:date,page_size:5},c.signal),
      billingApi.read<{total:number}>('/bills',{payment_status:'OUTSTANDING',page_size:5},c.signal),
      billingApi.read<{active_ipd_bills:number}>('/summary',undefined,c.signal),
      billingApi.read<{net_collections:number}>('/eod-summary',{date},c.signal),
    ]).then(([recent,bills,summary,shift])=>{
      if(!c.signal.aborted) set({recent,outstanding:bills.total,ipd:summary.active_ipd_bills,net:shift.net_collections});
    }).catch(()=>{if(!c.signal.aborted)fail(true)});
    return ()=>c.abort();
  },[revision]);
  return <main className="space-y-5 tabular-nums">
    <header className="flex flex-wrap items-center justify-between gap-4 rounded-2xl bg-indigo-950 p-6 text-white">
      <div><h1 className="text-2xl font-bold">Billing Console</h1><p>Hospital collections · Today, IST</p></div>
      <Link className="rounded-xl bg-white px-4 py-3 font-semibold text-indigo-950" to="/billing">Open billing</Link>
    </header>
    <nav className="flex flex-wrap gap-2">
      <Link className="clinical-primary" to="/billing?status=OUTSTANDING">Collect payment</Link>
      <Link className="clinical-button" to="/billing?view=receipts">Find receipt</Link>
      <Link className="clinical-button" to="/billing?view=shift">EOD shift summary</Link>
      <button className="clinical-button" onClick={()=>refresh(n=>n+1)}>Refresh</button>
    </nav>
    {error?<p role="alert">Could not load billing activity. Refresh to retry.</p>:!data?<Skeleton label="Loading billing"/>:<>
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {Object.entries({'Net today':money(data.net),'Receipts today':data.recent.total,'Outstanding invoices · all dates':data.outstanding,'Active IPD bills':data.ipd}).map(([k,v])=>
          <div className="clinical-surface p-4" key={k}><dt>{k}</dt><dd className="text-xl font-bold">{v}</dd></div>)}
      </dl>
      <section className="clinical-surface p-5"><h2>Recent receipts today</h2>
        {!data.recent.items.length && <p>No receipts yet today.</p>}
        {data.recent.items.map(r=><div key={r.receipt_number} className="flex flex-wrap justify-between gap-2 border-t py-3">
          <span>{r.receipt_number}</span><span>{r.payment_method}</span><strong>{money(r.amount)}</strong></div>)}
      </section>
    </>}
  </main>;
}

export function Dashboard() {
  const { user } = useAuth();
  return user?.role==='BILLING_CLERK'?<BillingConsole/>:<GeneralDashboard/>;
}
const choices = {
  REISSUE: { label: 'Issue today’s token', reasons: [['RETURNED_FOR_VISIT', 'Patient returned for the same visit']] },
  NO_SHOW: { label: 'Mark no-show', reasons: [['NOT_PRESENT', 'Absent when called'], ['LEFT_BEFORE_CONSULTATION', 'Left before consultation']] },
  CANCELLED: { label: 'Cancel check-in', reasons: [['PATIENT_REQUEST', 'Patient requested cancellation'], ['DUPLICATE_CHECK_IN', 'Duplicate check-in']] },
} as const;

function EarlierActions({ visit, today, done }: {visit: Encounter; today: string; done: (message:string)=>void}) {
  const [action, choose] = useState<keyof typeof choices | ''>('');
  const [reason, select] = useState('');
  const [busy, lock] = useState(false);
  const [error, report] = useState('');
  const days = Math.round((Date.parse(today) - Date.parse(visitDay(visit))) / 86400000);
  async function confirm() {
    if (!action || !reason || busy) return;
    lock(true);
    report('');
    try {
      const result = await encountersApi.resolveToken(visit, action, reason);
      done(action === 'REISSUE' ? 'Today’s token issued · #' + result.token_number :
        action === 'NO_SHOW' ? 'No-show recorded.' : 'Check-in cancelled.');
    } catch (err) {
      const detail = (err as {response?: {data?: {detail?: unknown}}})?.response?.data?.detail;
      report(typeof detail === 'string' ? detail : 'Unable to confirm. Refresh and check the queue before retrying.');
    } finally { lock(false); }
  }
  return <div className="mt-2 space-y-2">
    <div className="flex flex-wrap items-center gap-2">
      <span>{visit.patient_name} · {visit.uhid}</span>
      <StatusPill tone="warning">{days === 1 ? 'Yesterday' : days + ' days ago'}</StatusPill>
    </div>
    {visit.uhid && <fieldset className="flex flex-wrap items-center gap-2" disabled={busy}>
      <select aria-label="Check-in action" className="clinical-button" value={action}
        onChange={e => { choose(e.target.value as typeof action); select(''); report(''); }}>
        <option value="">Choose action</option>
        {Object.entries(choices).map(([key, item]) => <option key={key} value={key}>{item.label}</option>)}
      </select>
      {action && <>
        <select aria-label="Reason" className="clinical-button max-w-full" value={reason} onChange={e => select(e.target.value)}>
          <option value="">Select reason</option>
          {choices[action].reasons.map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <p className="w-full text-slate-700">{action === 'REISSUE'
          ? 'Confirm the patient is here. This keeps the same visit, doctor and invoice.'
          : 'This closes the visit. Admin confirmation also cancels any eligible unpaid consultation invoice. No refund is issued.'}</p>
        <button type="button" className="clinical-button" disabled={!reason} onClick={confirm}>
          {busy ? 'Saving…' : 'Confirm · ' + choices[action].label}
        </button>
        <button type="button" onClick={() => { choose(''); select(''); report(''); }}>Dismiss</button>
      </>}
    </fieldset>}
    {error && <p role="alert" className="text-red-800">{error}</p>}
  </div>;
}

function GeneralDashboard() {
  const [notice, notify] = useState('');
  const { user } = useAuth();
  const abdmEnabled = useAbdmEnabled();
  const metrics = useFocusGroup();
  const actions = useFocusGroup();
  const [data, setData] = useState<DashboardData | null>(null);
  const today = useOpdDay();
  const [revision, refresh] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const [page, setPage] = useState(1);
  const [earlier, setEarlier] = useState<{ items: Encounter[]; total: number } | null>();
  const review = ['SUPER_ADMIN','HOSPITAL_ADMIN','FRONT_DESK'].includes(user?.role ?? '');
  useEffect(() => {
    if (!review) return;
    let active = true;
    setEarlier(undefined);
    encountersApi.list({waiting_scope:'earlier', page_size:5, page})
      .then(result => { if (active) setEarlier(result); })
      .catch(() => { if (active) setEarlier(null); });
    return () => { active = false; };
  }, [review, user?.id, today, page, revision]);
  const canSeeBeds = ['SUPER_ADMIN','HOSPITAL_ADMIN','DOCTOR','NURSE','FRONT_DESK','BILLING_CLERK','LAB_TECHNICIAN'].includes(user?.role ?? '');

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setData(null);
    let fetching = true;
    const timer = window.setInterval(async () => {
      if (document.hidden || fetching) return;
      fetching = true;
      const result = await encountersApi.list({ waiting_scope: 'today', page_size: 5, queue_poll: 1 }).catch(() => null);
      if (active) setData(old => old && ({ ...old, waiting: result?.total ?? null, queue: result?.items ?? [] }));
      fetching = false;
    }, 45000);
    void Promise.all([
      patientsApi.list().catch(() => null),
      encountersApi.list({ waiting_scope: 'today', page_size: 5 }).catch(() => null),
      canSeeBeds ? wardsApi.getOccupancy(controller.signal).catch(() => null) : Promise.resolve(null),
    ]).then(([registry, queue, beds]) => {
      fetching = false;
      if (active) setData({ patients: registry?.total ?? null, waiting: queue?.total ?? null, queue: queue?.items ?? [], beds });
    });
    return () => { active = false; controller.abort(); window.clearInterval(timer); };
  }, [canSeeBeds, today, revision, user?.id]);

  const admin = user?.role === 'HOSPITAL_ADMIN';
  const [money, setMoney] = useState<{total_collected:string;total_pending:string}>();
  useEffect(() => {
    if (!admin) return;
    const controller = new AbortController();
    billingApi.read<{total_collected:string;total_pending:string}>('/summary', undefined, controller.signal)
      .then(setMoney).catch(() => { if (!controller.signal.aborted) setMoney(undefined); });
    return () => controller.abort();
  }, [admin, user?.id, revision, today]);
  const quickActions = [
    { id: 'registry', title: 'Patient registry', text: 'Find a patient or register a new UHID.', href: '/patients', Icon: Users },
    { id: 'wards', title: 'Bed inventory', text: 'Review capacity by ward and floor.', href: '/wards', Icon: BedDouble },
    ...(admin ? [
      { id: 'staff', title: 'Doctors & staff', text: 'Manage the roster and consultation hours.', href: '/staff', Icon: Stethoscope },
      { id: 'visits', title: 'Appointments', text: 'Book a visit or check in arrivals.', href: '/appointments', Icon: Clock },
      { id: 'billing', title: 'Billing', text: 'Review collections and outstanding dues.', href: '/billing', Icon: CreditCard },
    ] : []),
    ...(user?.role === 'SUPER_ADMIN'
      ? [{ id: 'rbac', title: 'Access matrix', text: 'Inspect permissions by hospital role.', href: '/rbac', Icon: ShieldCheck }] : []),
    ...(canSeeBeds ? [{ id: 'ipd', title: 'IPD Command Center', text: 'Manage admissions and bedside workflows.', href: '/ipd', Icon: LayoutGrid }] : []),
    { id: 'abha', title: 'ABHA care portal', text: abdmEnabled ? 'Manage ABHA and consent-based record sharing.' : ABHA_UNAVAILABLE, href: '/abha', Icon: CreditCard, disabled: !abdmEnabled },
  ];
  const oldest = data?.queue[0];
  const waited = oldest ? oldest.opd_wait_minutes ?? Math.max(0, Math.floor((Date.now() - arrival(oldest)) / 60000)) : null;

  return <div className="space-y-6">
    <header className="relative isolate overflow-hidden rounded-2xl bg-indigo-950 p-5 text-white shadow-sm sm:p-7">
      <div aria-hidden="true" className="pointer-events-none absolute -right-16 -top-40 -z-10 h-96 w-96 rounded-full border-[42px] border-sky-400/10 bg-sky-400/10" />
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-medium text-sky-200">{user?.department || 'Hospital workspace'}</p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight sm:text-3xl">{admin ? 'Hospital Command Center' : 'Welcome, ' + user?.full_name}</h1>
          <p className="mt-2 text-sm text-slate-300">{admin ? 'Manage staffing, patient flow and collections.' : 'Review the queue and open your workspace.'}</p>
        </div>
        <Link to="/queue" className="clinical-button text-sky-950">Open OPD queue <ArrowUpRight size={16} aria-hidden="true" /></Link>
      </div>
    </header>
    {admin && <div className="grid gap-3 sm:grid-cols-2">
      {([['Today’s net collection',money?.total_collected],['Pending dues',money?.total_pending]] as const)
        .map(([title,value]) => <Link key={title} to="/billing" className="rounded-2xl border border-slate-200 bg-white shadow-sm flex flex-wrap items-center justify-between gap-3 p-5 hover:border-indigo-400">
          <span className="font-medium text-slate-700">{title}</span>
          <strong className="text-xl tabular-nums text-indigo-900">{value == null ? '—' : Number(value).toLocaleString('en-IN',{style:'currency',currency:'INR'})}</strong>
        </Link>)}
    </div>}

    <section className="space-y-3" aria-labelledby="dashboard-census-title">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="dashboard-census-title" className="text-lg font-semibold">Hospital overview</h2>
        {metrics.selected && <ClearSelection onClick={metrics.clear} />}
      </div>
      {!data ? <Skeleton label="Loading hospital overview" rows={3} /> : <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Metric id="queue" title="Waiting in OPD" value={data.waiting ?? '—'} detail={data.waiting === null ? 'Queue data unavailable' : 'Today · IST'} icon={<Clock size={18} />} active={metrics.selected} onSelect={metrics.toggle} />
        <Metric id="patients" title="Registered patients" value={data.patients ?? '—'} detail={data.patients === null ? 'Registry data unavailable' : 'Hospital patient records'} icon={<Users size={18} />} active={metrics.selected} onSelect={metrics.toggle} />
        <Metric id="beds" title="IPD occupancy" value={data.beds ? data.beds.occupancy_rate + '%' : '—'}
          detail={data.beds ? data.beds.occupied + ' occupied · ' + data.beds.available + ' available' : 'Census unavailable'}
          icon={<BedDouble size={18} />} active={metrics.selected} onSelect={metrics.toggle} />
        <Metric id="abdm" title="ABHA access" value={abdmEnabled ? 'Enabled' : 'Off'} detail="Current workspace access" icon={<CreditCard size={18} />} active={metrics.selected} onSelect={metrics.toggle} />
      </div>}
    </section>

    <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
      <section className="clinical-surface min-w-0 space-y-4 p-4 sm:p-5" aria-labelledby="dashboard-queue-title">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="dashboard-queue-title" className="text-lg font-semibold">Waiting today · IST</h2>
          <button className="clinical-button" onClick={() => { setPage(1); refresh(n => n + 1); }}>Refresh</button>
          {waited !== null && Number.isFinite(waited) && <StatusPill tone="info">Longest wait · {waited} min</StatusPill>}
        </div>
        {!data ? <Skeleton label="Loading waiting activity" /> : data.queue.length ? <ul className="divide-y divide-slate-100">
          {data.queue.slice(0,5).map(visit => <li className="flex items-center gap-3 py-3 text-sm" key={visit.id}>
            <span className="grid min-h-9 min-w-12 place-content-center rounded-lg bg-sky-50 px-2 font-semibold text-sky-900 tabular-nums">#{visit.token_number ?? '—'}</span>
            <div className="min-w-0 flex-1">
              <p className="font-semibold">{visit.department}</p>
              <p className="text-xs text-slate-600">Checked in {displayTime(visit)} IST</p>
            </div>
            <StatusPill tone={visit.priority === 'EMERGENCY' ? 'danger' : visit.priority === 'URGENT' ? 'warning' : 'neutral'}>
              {visit.priority === 'NORMAL' ? 'Routine' : visit.priority === 'URGENT' ? 'Urgent' : 'Emergency'}
            </StatusPill>
          </li>)}
        </ul> : <EmptyState title={data.waiting === null ? 'Queue activity unavailable' : 'No waiting OPD tokens today'} />}
        {notice && <p role="status" className="text-emerald-800">{notice}</p>}
        {review && earlier === null && <p role="alert">Earlier check-ins could not load. Refresh to retry.</p>}
        {review && earlier && earlier.total > 0 && <details open={expanded} onToggle={e => setExpanded(e.currentTarget.open)} className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm">
          <summary className="cursor-pointer font-semibold">Earlier OPD check-ins ({earlier.total})</summary>
          <p className="my-2 text-slate-600">Still marked waiting. Excluded from today’s count. Confirm patient identity before taking action.</p>
          <ul className="divide-y">{earlier.items.map(v => <li key={v.id} className="py-2">
            <strong>#{v.token_number ?? '—'} · {v.department}</strong>
            <div>{displayTime(v, true)} IST · {v.doctor_name || 'Doctor unavailable'}</div>
            <EarlierActions visit={v} today={today} done={message => {
              notify(message); setPage(1); refresh(n => n + 1);
            }}/>
          </li>)}</ul>
          {earlier.total > 5 && <div className="flex items-center justify-between">
            <button className="clinical-button" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button>
            Page {page} of {Math.ceil(earlier.total / 5)}
            <button className="clinical-button" disabled={page * 5 >= earlier.total} onClick={() => setPage(page + 1)}>Next</button>
          </div>}
        </details>}
      </section>

      <section className="space-y-3" aria-labelledby="dashboard-shortcuts-title">
        <div className="flex items-center justify-between gap-2">
          <h2 id="dashboard-shortcuts-title" className="text-lg font-semibold">Quick actions</h2>
          {actions.selected && <ClearSelection onClick={actions.clear} />}
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {quickActions.map(({ id, title, text, href, Icon, disabled }) =>
            <article key={id} {...cardFocusState(actions.selected,id)} className="clinical-surface focus-surface min-w-0 p-2">
              <div className="flex items-center gap-1">
                <FocusCard itemId={id} selectedId={actions.selected} visual="trigger" onSelect={actions.toggle} disabled={disabled}
                  className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2 text-sm font-semibold hover:bg-slate-50">
                  <Icon size={17} className="shrink-0 text-sky-800" aria-hidden="true" />{title}
                </FocusCard>
                {!disabled && <Link to={href} aria-label={'Open '+title} className="clinical-button !px-2.5"><ArrowUpRight size={16} /></Link>}
              </div>
              <p className="px-2 pb-2 text-xs text-slate-600">{text}</p>
            </article>)}
        </div>
      </section>
    </div>
  </div>;
}
