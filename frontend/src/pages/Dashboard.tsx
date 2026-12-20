import { useEffect, useState, type ReactNode } from 'react';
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

export function Dashboard() {
  const { user } = useAuth();
  const abdmEnabled = useAbdmEnabled();
  const metrics = useFocusGroup();
  const actions = useFocusGroup();
  const [data, setData] = useState<DashboardData | null>(null);
  const canSeeBeds = ['SUPER_ADMIN','HOSPITAL_ADMIN','DOCTOR','NURSE','FRONT_DESK','BILLING_CLERK','LAB_TECHNICIAN'].includes(user?.role ?? '');

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    void Promise.all([
      patientsApi.list().catch(() => null),
      encountersApi.list({ status_filter: 'CHECKED_IN' }).catch(() => null),
      canSeeBeds ? wardsApi.getOccupancy(controller.signal).catch(() => null) : Promise.resolve(null),
    ]).then(([registry, queue, beds]) => {
      if (active) setData({ patients: registry?.total ?? null, waiting: queue?.total ?? null, queue: queue?.items ?? [], beds });
    });
    return () => { active = false; controller.abort(); };
  }, [canSeeBeds]);

  const admin = user?.role === 'HOSPITAL_ADMIN';
  const [money, setMoney] = useState<{total_collected:string;total_pending:string}>();
  useEffect(() => {
    if (!admin) return;
    const controller = new AbortController();
    billingApi.read<{total_collected:string;total_pending:string}>('/summary', undefined, controller.signal)
      .then(setMoney).catch(() => { if (!controller.signal.aborted) setMoney(undefined); });
    return () => controller.abort();
  }, [admin, user?.id]);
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
  const oldest = data?.queue.reduce<Encounter | undefined>((current, item) =>
    !current || Date.parse(item.created_at) < Date.parse(current.created_at) ? item : current, undefined);
  const waited = oldest ? Math.max(0, Math.floor((Date.now() - Date.parse(oldest.created_at)) / 60000)) : null;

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
        .map(([title,value]) => <Link key={title} to="/billing" className="clinical-panel flex flex-wrap items-center justify-between gap-2 p-4 hover:border-indigo-400">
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
        <Metric id="queue" title="Waiting in OPD" value={data.waiting ?? '—'} detail={data.waiting === null ? 'Queue data unavailable' : 'Checked-in encounters'} icon={<Clock size={18} />} active={metrics.selected} onSelect={metrics.toggle} />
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
          <h2 id="dashboard-queue-title" className="text-lg font-semibold">Waiting activity</h2>
          {waited !== null && Number.isFinite(waited) && <StatusPill tone="info">Oldest loaded token · {waited} min since issue</StatusPill>}
        </div>
        {!data ? <Skeleton label="Loading waiting activity" /> : data.queue.length ? <ul className="divide-y divide-slate-100">
          {data.queue.slice(0,5).map(visit => <li className="flex items-center gap-3 py-3 text-sm" key={visit.id}>
            <span className="grid min-h-9 min-w-12 place-content-center rounded-lg bg-sky-50 px-2 font-semibold text-sky-900 tabular-nums">#{visit.token_number ?? '—'}</span>
            <div className="min-w-0 flex-1">
              <p className="font-semibold">{visit.department}</p>
              <p className="text-xs text-slate-600">Issued {new Date(visit.created_at).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}</p>
            </div>
            <StatusPill tone={visit.priority === 'EMERGENCY' ? 'danger' : visit.priority === 'URGENT' ? 'warning' : 'neutral'}>
              {visit.priority === 'NORMAL' ? 'Routine' : visit.priority === 'URGENT' ? 'Urgent' : 'Emergency'}
            </StatusPill>
          </li>)}
        </ul> : <EmptyState title={data.waiting === null ? 'Queue activity unavailable' : 'No waiting encounters'} />}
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
