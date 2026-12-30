import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AreaChart,
  Area,
  LabelList,
  BarChart,
  Bar,
  CartesianGrid,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
  Legend,
} from 'recharts';
import { billingApi } from '../api';
import { BillingRange, period } from '../components/BillingRange';
import { FocusCard, useFocusGroup } from '../components/ui/FocusCard';
import { Skeleton } from '../components/ui/ClinicalUI';

type Report = {
  patient_count: number;
  cohort_paid: number;
  gross_billed: number;
  net_collections: number;
  net_funds:number;
  advances:{method:string;opening:number;received:number;applied:number;refunded:number;closing:number}[];
  pending_receivables: number;
  discounts: number;
  arpp: number;
  collection_rate: number;
  refunds: number;
  trend: { day: string; billed: number; collected: number; refunds: number }[];
  departments: { department: string; amount: number }[];
  modes: { mode: string; received: number; percentage: number }[];
  aging: { week: number; month: number; older: number };
};
const cash = (v: number) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(v);
const palette = ['#0369a1', '#047857', '#7c3aed', '#c2410c', '#475569', '#0e7490'];
const tip = (
  <Tooltip
    labelStyle={{ color: '#075985', fontWeight: 600 }}
    cursor={{ stroke: '#94a3b8', fill: '#f0f9ff' }}
    contentStyle={{ borderRadius: 12, borderColor: '#cbd5e1' }}
    formatter={(v) => cash(Number(v))}
  />
);
function daily(rows: Report['trend'], range: ReturnType<typeof period>) {
  const values = new Map(rows.map(row=>[row.day,row]));
  const first = Date.parse(range.date_from);
  const days = 1 + (Date.parse(range.date_to)-first)/86400000;
  if (!Number.isInteger(days) || days < 1 || days > 3660) return rows;
  return Array.from({length:days},(_,i)=>{
    const day = new Date(first+i*86400000).toISOString().slice(0,10);
    return values.get(day) ?? {day,billed:0,collected:0,refunds:0};
  });
}
export default function FinanceDashboard() {
  const [range, setRange] = useState(() => period('This Month'));
  const [interval, choose] = useState('day');
  const [report, set] = useState<Report>();
  const [error, fail] = useState(false);
  const focus = useFocusGroup();
  useEffect(() => {
    const c = new AbortController();
    set(undefined);
    fail(false);
    billingApi
      .read<Report>('/analytics/summary', { ...range, interval }, c.signal)
      .then((v) => {
        if (!c.signal.aborted) set(v);
      })
      .catch(() => {
        if (!c.signal.aborted) fail(true);
      });
    return () => c.abort();
  }, [range, interval]);
  return (
    <main className="billing-ui space-y-5 tabular-nums">
      <header className="clinical-hero flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-sm font-semibold text-sky-800">Administration · Finance</p>
          <h1 className="text-2xl font-bold">Clinic finance</h1>
        </div>
        <BillingRange value={range} onChange={setRange} initial="This Month" />
      </header>
      {error ? (
        <p role="alert">
          Unable to load this period. <button onClick={() => setRange({ ...range })}>Retry</button>
        </p>
      ) : !report ? (
        <Skeleton label="Loading finance" />
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {Object.entries({
              'Billed after adjustments': cash(report.gross_billed),
              'Net collections': cash(report.net_collections),
              'Pending dues': cash(report.pending_receivables),
              'Discounts & waivers': cash(report.discounts),
              'Billed per patient': cash(report.arpp),
              'Collection rate': report.collection_rate + '%',
            }).map(([k, v]) => (
              <FocusCard
                key={k}
                itemId={k}
                selectedId={focus.selected}
                onSelect={focus.toggle}
                className="rounded-xl border border-slate-200 bg-white p-4 text-left shadow-sm"
              >
                <span className="text-sm text-slate-600">{k}</span>
                <strong className="block text-2xl">{v}</strong>
                <small>{k==='Net collections'?'Payment and refund dates':k==='Collection rate'?
                  cash(report.cohort_paid)+' / '+cash(report.gross_billed):k==='Billed per patient'?
                  report.patient_count+' distinct patients':'Invoice issue dates'}</small>
              </FocusCard>
            ))}
          </div>
          <p className="text-sm text-slate-600">
            {report.advances?.length>0 && <strong className="block">Net funds including deposits and returns {cash(report.net_funds)} / Held advances at period end {cash(report.advances.reduce((n,a)=>n+Number(a.closing),0))}</strong>}
            Collections exclude advance applications and use payment and refund dates. Billed amounts after adjustments, current dues and
            collection rate use invoices issued in this period, excluding cancellations. Billed per patient uses {report.patient_count} distinct patients. Collection rate uses {cash(report.cohort_paid)} collected against those invoices.
          </p>
          <section className="clinical-panel p-4">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <h2>Billing and cash flow</h2>
              <select
                className="clinical-field max-w-40"
                aria-label="Group trend by"
                value={interval}
                onChange={(e) => choose(e.target.value)}
              >
                <option value="day">Daily</option>
                <option value="week">Weekly</option>
                <option value="month">Monthly</option>
              </select>
            </div>
            {!report.trend.length ? (
              'No activity in this period'
            ) : (
              <ResponsiveContainer width="100%" height={280}>
                <AreaChart data={interval==='day'?daily(report.trend,range):report.trend}>
                  <CartesianGrid vertical={false} stroke="#e2e8f0" />
                  <XAxis dataKey="day" minTickGap={30} tickFormatter={v=>String(v).slice(5)} />
                  <YAxis width={90} tickFormatter={v=>cash(v)} />
                  {tip}
                  <Legend />
                  {['billed', 'collected', 'refunds'].map((k, i) => (
                    <Area
                      key={k}
                      dataKey={k}
                      stroke={palette[i]}
                      fill={palette[i]}
                      fillOpacity={0.09}
                      strokeWidth={2}
                      dot
                      isAnimationActive={false}
                    />
                  ))}
                </AreaChart>
              </ResponsiveContainer>
            )}
          </section>
          <div className="grid gap-4 lg:grid-cols-2">
            <section className="clinical-panel min-w-0 p-4">
              <h2>Department charges</h2>
              <p className="text-xs text-slate-600">Line totals before invoice-wide adjustments</p>
              {report.departments.length ? (
                <ResponsiveContainer width="100%" height={300}>
                  <BarChart margin={{right:104}} data={report.departments} layout="vertical">
                    <XAxis type="number" minTickGap={25} tickFormatter={v=>cash(v)} />
                    <YAxis type="category" dataKey="department" width={104} />
                    {tip}
                    <Bar name="Total charges" dataKey="amount" fill={palette[0]} radius={5} isAnimationActive={false}>
                      <LabelList dataKey="amount" position="right" fontSize={12} formatter={v=>cash(Number(v))}/>
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                'No charges'
              )}
              <dl className="grid gap-1 text-sm sm:sr-only">{report.departments.map(d=>
                <div key={d.department} className="flex justify-between"><dt>{d.department}</dt><dd>{cash(d.amount)}</dd></div>)}</dl>
            </section>
            <section className="clinical-panel min-w-0 p-4">
              <h2>Payment mix · before refunds</h2>
              {report.modes.some((m) => m.received > 0) ? (
                <ResponsiveContainer width="100%" height={260}>
                  <PieChart>
                    <Pie
                      data={report.modes}
                      nameKey="mode"
                      dataKey="received"
                      innerRadius="68%" label={false}
                      isAnimationActive={false}
                    >
                      {report.modes.map((m, i) => (
                        <Cell key={m.mode} fill={palette[i % 6]} />
                      ))}
                    </Pie>
                    {tip}
                    <text x="50%" y="50%" textAnchor="middle" dominantBaseline="middle" fontSize={13} fontWeight={600}>
                      {cash(report.modes.reduce((a,m)=>a+Number(m.received),0))}
                    </text>
                    <Legend
                      formatter={(name) =>
                        name + ' ' + Number(report.modes.find(m=>m.mode===name)?.percentage).toFixed(2) + '%'
                      }
                    />
                  </PieChart>
                </ResponsiveContainer>
              ) : (
                'No payments'
              )}
              {report.modes.map(m=><div key={m.mode} className="flex justify-between text-sm"><span>{m.mode} · {Number(m.percentage).toFixed(2)}%</span>{cash(m.received)}</div>)}
              <p className="mt-3 border-t pt-3">Refunds in period · {cash(report.refunds)}</p>
            </section>
          </div>
          <section className="clinical-panel p-4">
            <h2>Outstanding by invoice age</h2>
            <div className="my-3 grid gap-3 sm:grid-cols-3">
              {Object.entries({
                '0–7 days': report.aging.week,
                '8–30 days': report.aging.month,
                '31+ days': report.aging.older,

              }).map(([k, v]) => (
                <div key={k} className="rounded-xl bg-slate-50 p-3">
                  {k}
                  <strong className="block">{cash(v)}</strong>
                </div>
              ))}
            </div>
            <Link className="clinical-primary" to={'/billing?status=OUTSTANDING&' + new URLSearchParams(range)}>
              Review outstanding invoices →
            </Link>
          </section>
        </>
      )}
    </main>
  );
}
