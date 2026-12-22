import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AreaChart,
  Area,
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
  gross_billed: number;
  net_collections: number;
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
              'Gross billed': cash(report.gross_billed),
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
                className="p-4 text-left"
              >
                <span className="text-sm text-slate-600">{k}</span>
                <strong className="block text-2xl">{v}</strong>
              </FocusCard>
            ))}
          </div>
          <p className="text-sm text-slate-600">
            Collections use payment and refund dates. Billed amounts after adjustments, current dues and
            collection rate use invoices issued in this period, excluding cancellations.
          </p>
          <section className="clinical-panel p-4">
            <div className="flex items-center justify-between">
              <h2>Billing and cash flow</h2>
              <select
                className="clinical-field"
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
                <AreaChart data={report.trend}>
                  <CartesianGrid vertical={false} stroke="#e2e8f0" />
                  <XAxis dataKey="day" />
                  <YAxis width={80} />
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
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={report.departments} layout="vertical">
                    <XAxis type="number" />
                    <YAxis type="category" dataKey="department" width={104} />
                    {tip}
                    <Bar dataKey="amount" fill={palette[0]} radius={5} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                'No charges'
              )}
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
                      innerRadius="52%"
                      isAnimationActive={false}
                    >
                      {report.modes.map((m, i) => (
                        <Cell key={m.mode} fill={palette[i % 6]} />
                      ))}
                    </Pie>
                    {tip}
                    <Legend
                      formatter={(name) =>
                        name + ' ' + report.modes.find((m) => m.mode === name)?.percentage + '%'
                      }
                    />
                  </PieChart>
                </ResponsiveContainer>
              ) : (
                'No payments'
              )}
            </section>
          </div>
          <section className="clinical-panel p-4">
            <h2>Outstanding by invoice age</h2>
            <div className="my-3 grid gap-3 sm:grid-cols-4">
              {Object.entries({
                '0–7 days': report.aging.week,
                '8–30 days': report.aging.month,
                '31+ days': report.aging.older,
                'Refunds in period': report.refunds,
              }).map(([k, v]) => (
                <div key={k} className="rounded-xl bg-slate-50 p-3">
                  {k}
                  <strong className="block">{cash(v)}</strong>
                </div>
              ))}
            </div>
            <Link className="clinical-primary" to={'/billing?status=PENDING&' + new URLSearchParams(range)}>
              Review pending invoices →
            </Link>
          </section>
        </>
      )}
    </main>
  );
}
