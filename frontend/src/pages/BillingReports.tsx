import { useEffect, useState } from 'react';
import { billingApi } from '../api';
import { BillingRange, period } from '../components/BillingRange';
import { Skeleton } from '../components/ui/ClinicalUI';

type Row = {
  id: string;
  bill_id: string;
  bill_number: string;
  uhid: string;
  receipt_number: string;
  payment_method: string;
  payment_date: string;
  amount: number;
};
type Shift = {
  net_funds:number;
  advances:{method:string;opening:number;received:number;applied:number;refunded:number;closing:number}[];
  received: number;
  refunds: number;
  net_collections: number;
  modes: { mode: string; received: number; refunded: number; net: number }[];
};
const currency = (value: number) =>
  Number(value).toLocaleString('en-IN', { style: 'currency', currency: 'INR' });
export function csvName(kind:string, range?:{date_from:string;date_to:string}) {
  return kind + '_' + (range?.date_from && range.date_to ? range.date_from+'_to_'+range.date_to : 'all-dates') + '.csv';
}
export function saveFile(blob: Blob, name: string) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}
export function BillingReports({ shift, methods }: { shift: boolean; methods: string[] }) {
  const [range, update] = useState(() => period());
  const [filter, change] = useState({ payment_method: '', search: '', page: 1 });
  const [receipts, set] = useState<{ items: Row[]; total: number }>();
  const [summary, close] = useState<Shift>();
  const [error, fail] = useState('');
  const query = {
    ...range,
    search: filter.search || undefined,
    payment_method: filter.payment_method || undefined,
  };
  useEffect(() => {
    const c = new AbortController();
    set(undefined);
    close(undefined);
    fail('');
    const timer = setTimeout(() => {
      const request = shift
        ? billingApi.read<Shift>('/eod-summary', { date: range.date_to }, c.signal).then((v) => {
            if (!c.signal.aborted) close(v);
          })
        : billingApi
            .read<{
              items: Row[];
              total: number;
            }>('/receipts', { ...query, page: filter.page, page_size: 20 }, c.signal)
            .then((v) => {
              if (!c.signal.aborted) set(v);
            });
      request.catch(() => {
        if (!c.signal.aborted) fail('Could not load report. Check the dates or refresh.');
      });
    }, 200);
    return () => {
      clearTimeout(timer);
      c.abort();
    };
  }, [shift, filter, range]);
  return (
    <section className="clinical-panel space-y-4 p-5 tabular-nums">
      {shift ? (
        <label>
          Shift date · IST{' '}
          <input
            type="date"
            className="clinical-field"
            value={range.date_to}
            onChange={(e) => update({ ...range, date_to: e.target.value })}
          />
        </label>
      ) : (
        <>
          <BillingRange
            value={range}
            initial="Today"
            onChange={(v) => {
              update(v);
              change({ ...filter, page: 1 });
            }}
          />
          <div className="flex flex-wrap gap-3">
            <input
              type="search"
              aria-label="Find receipt"
              placeholder="Receipt, invoice, UHID or full name"
              className="clinical-field grow"
              value={filter.search}
              onChange={(e) => change({ ...filter, search: e.target.value, page: 1 })}
            />
            <select
              aria-label="Payment method"
              className="clinical-field"
              value={filter.payment_method}
              onChange={(e) => change({ ...filter, payment_method: e.target.value, page: 1 })}
            >
              <option value="">All methods</option>
              {methods.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
            <button
              className="clinical-button"
              onClick={() =>
                billingApi
                  .exportCsv({ ...query, kind: 'receipts' })
                  .then((b) => saveFile(b, csvName('receipts',range)))
                  .catch(() => fail('Export failed. Try a smaller range.'))
              }
            >
              Export Receipts CSV
            </button>
          </div>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {!error && !summary && !receipts && <Skeleton label="Loading report" />}
      {summary && (
        <>
          <h2>Net collections · {currency(summary.net_collections)}</h2>
          <div className="overflow-auto">
            <table className="w-full text-right">
              <thead>
                <tr>
                  <th>Mode</th>
                  <th>Received</th>
                  <th>Refunded</th>
                  <th>Net</th>
                </tr>
              </thead>
              <tbody>
                {summary.modes.map((m) => (
                  <tr key={m.mode}>
                    <th>{m.mode}</th>
                    <td>{currency(m.received)}</td>
                    <td>{currency(m.refunded)}</td>
                    <td>{currency(m.net)}</td>
                  </tr>
                ))}
                <tr className="bg-sky-50 font-bold">
                  <th>Total</th>
                  <td>{currency(summary.received)}</td>
                  <td>{currency(summary.refunds)}</td>
                  <td>{currency(summary.net_collections)}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </>
      )}
      {summary?.advances?.length ? <section className="space-y-3 rounded-xl bg-sky-50 p-4">
        <h3 className="font-semibold">IPD advance reconciliation</h3>
        <div className="overflow-auto"><table className="w-full text-right tabular-nums">
          <thead><tr>{['Mode','Opening','Deposited','Applied','Returned','Closing'].map(k=><th key={k}>{k}</th>)}</tr></thead>
          <tbody>{summary.advances.map(a=><tr key={a.method}><th>{a.method}</th>
            {[a.opening,a.received,a.applied,a.refunded,a.closing].map((v,i)=><td key={i}>{currency(v)}</td>)}
          </tr>)}</tbody>
        </table></div>
        <strong>Net funds including advances {currency(summary.net_funds)}</strong>
        <p className="text-sm">Applications reduce held credit without new cash.</p>
      </section>:null}
      {receipts && (
        <>
          {!receipts.total && <p>No receipts match this search.</p>}
          {receipts.items.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-3 border-b pb-3">
              <div className="grow">
                <strong>{r.receipt_number}</strong>
                <p className="text-sm text-slate-600">
                  {r.bill_number} · {r.uhid} ·{' '}
                  {new Date(r.payment_date).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })}
                </p>
              </div>
              {r.payment_method} <strong>{currency(r.amount)}</strong>
              <button
                className="clinical-button"
                onClick={() =>
                  billingApi
                    .pdf(r.bill_id, { receipt_id: r.id })
                    .then((b) => saveFile(b, r.receipt_number + '.pdf'))
                    .catch(() => fail('Receipt download failed.'))
                }
              >
                Print receipt
              </button>
            </div>
          ))}
          {receipts.total > 20 && (
            <div className="flex justify-between">
              {[-1, 1].map((n) => (
                <button
                  key={n}
                  className="clinical-button"
                  disabled={n < 0 ? filter.page === 1 : filter.page * 20 >= receipts.total}
                  onClick={() => change({ ...filter, page: filter.page + n })}
                >
                  {n < 0 ? 'Previous' : 'Next'}
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}
