import { OpdCardPrint } from '../components/common/OpdCardPrint';
import {BillingRange} from '../components/BillingRange'
import {BillingReports,saveFile,csvName} from './BillingReports'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { isAxiosError } from 'axios';
import { useSearchParams } from 'react-router-dom';
import { billingApi, ipdApi } from '../api';
import { EmptyState, Skeleton, StatusPill, statusText } from '../components/ui/ClinicalUI';
import { FocusCard, useFocusGroup } from '../components/ui/FocusCard';
import { useAuth } from '../context/AuthContext';
import { encountersApi, type AssignableDoctor } from '../services/api';

const writable = ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'BILLING_CLERK'];
const administrators = ['SUPER_ADMIN', 'HOSPITAL_ADMIN'];
const visible = writable;
const departments = ['OPD', 'IPD', 'LAB', 'PHARMACY', 'RADIOLOGY', 'PROCEDURE'];
const statuses = ['OUTSTANDING', 'PENDING', 'PARTIAL', 'PAID', 'REFUNDED', 'CANCELLED'];
const methods = ['CASH', 'CARD', 'UPI', 'NEFT', 'INSURANCE', 'CHEQUE'];
const payerNames = ['SELF_PAY', 'INSURANCE_TPA', 'CORPORATE'];
const categories = ['OPD_CONSULT', 'IPD_BED', 'LAB', 'RADIOLOGY', 'PROCEDURE', 'NURSING', 'CONSUMABLE'];
const actions = ['Pay', 'Charge', 'Discount', 'Payers', 'Refund'] as const;
type Action = typeof actions[number];

type Amount = string | number;
interface Line {
  id: string;
  description: string;
  quantity: number;
  unit_price: Amount;
  total: Amount;
  discount_percent: Amount;
  tax_percent: Amount;
  hsn_sac_code: string | null;
  rcm_department: string | null;
  ipd_unpriced: boolean;
  is_package_included: boolean;
}
interface Invoice {
  card_ready?: boolean;
  encounter_id?: string | null;
  id: string;
  bill_number: string;
  patient_name: string | null;
  uhid: string | null;
  bill_type: string;
  total_amount: Amount;
  paid_amount: Amount;
  balance_due: Amount;
  subtotal: Amount;
  discount_amount: Amount;
  tax_amount: Amount;
  created_at: string;
  visit_at?: string; visit_doctor?: string; visit_department?: string;
  payment_status: string;
  has_unpriced_items: boolean;
  items: Line[];
}
interface Receipt {
  id: string;
  payer: string | null;
  amount: Amount;
  payment_method: string;
  receipt_number: string; payment_date:string; transaction_reference?:string;
}
interface Credit {
  refunded_at: string;
  refund_method: string;
  payment_id: string;
  id: string;
  amount: Amount;
  credit_amount: Amount;
  credit_note_number: string;
}
interface Payer {
  payer: string;
  allocated: Amount;
  paid: Amount;
  balance_due: Amount;
  share_bps: number;
}
interface Ledger {
  context?: {hospital:string;amount_in_words?:string;address?:string;phone?:string;email?:string;gstin?:string;age?:number;gender?:string;abha?:string;doctor?:string;department?:string}
  bill: Invoice;
  payments: Receipt[];
  refunds: Credit[];
  payers: Payer[];
  estimated_unposted_stay: Amount;
  patient_coverage?: { insurer_name?: string; tpa_name?: string; policy_number_masked?: string; valid_until?: string } | null;
}
interface Queue {
  items: Invoice[];
  total: number;
  page_size: number;
}
interface Summary {
  total_collected: Amount;
  total_pending: Amount;
  active_ipd_bills: number;
  insurance_pending: Amount;
}
interface Tariff {
  id: string;
  service_code: string;
  service_name: string;
  category: string;
  unit_price: Amount;
  gst_percentage: Amount;
  hsn_sac_code: string | null;
  is_active: boolean;
}
interface ConsultationRate {
  configured: Tariff | null;
  effective: Tariff | null;
  effective_scope: 'DOCTOR' | 'DEPARTMENT' | 'HOSPITAL' | null;
}

const moneyFormat = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const dateFormat = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeZone: 'Asia/Kolkata' });
const money = (value: Amount) => moneyFormat.format(Number(value));
const inputClass = 'clinical-field w-full';
const primary = 'clinical-primary';
const paise = (value: Amount) => Math.round(Number(value)*100);
function Visit({invoice}:{invoice:Invoice}) {
  return invoice.visit_at ? <span className="block text-sm font-medium text-sky-900">
    Visit · {new Date(invoice.visit_at).toLocaleString('en-IN',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata'})} IST
    <span className="block text-slate-700">{[invoice.visit_doctor,invoice.visit_department].filter(Boolean).join(' · ')}</span>
  </span> : null;
}

function errorMessage(error: unknown) {
  const detail: unknown = isAxiosError(error) ? error.response?.data?.detail : null;
  return typeof detail === 'string' && detail.length <= 280
    ? detail
    : 'The request could not be completed. Check the fields and try again.';
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="space-y-1 text-sm font-medium text-slate-800">
    <span>{label}</span>
    {children}
  </label>;
}

function Options({ values }: { values: string[] }) {
  return <>{values.map(value => <option key={value} value={value}>{statusText(value)}</option>)}</>;
}

function CurrencyInput({ name = 'amount', min = '0.01' }: { name?: string; min?: string }) {
  return <input className={inputClass} name={name} aria-label={statusText(name)}
    type="number" step="0.01" min={min} max="99999999.99" required />;
}

function InvoiceStatus({ invoice }: { invoice: Invoice }) {
  const status = invoice.payment_status;
  if (invoice.bill_type==='IPD' && status==='PENDING' && !invoice.has_unpriced_items && !Number(invoice.balance_due))
    return <StatusPill tone="info">No posted dues</StatusPill>;
  if (invoice.has_unpriced_items) return <StatusPill tone="warning">Pricing required</StatusPill>;
  return <StatusPill tone={status === 'PAID' ? 'positive' : status === 'PARTIAL' ? 'info' : status === 'PENDING' ? 'warning' : 'neutral'}>
    {statusText(status)}
  </StatusPill>;
}

export function Billing() {
  const { user } = useAuth();
  if (!user || !visible.includes(user.role)) {
    return <EmptyState title="Billing access is restricted">Sign in with a billing-enabled role.</EmptyState>;
  }
  return <BillingWorkspace canUpdate={writable.includes(user.role)} isAdmin={administrators.includes(user.role)} />;
}

function BillingWorkspace({ canUpdate, isAdmin }: { canUpdate: boolean; isAdmin: boolean }) {
  const metrics = useFocusGroup();
  const invoices = useFocusGroup();
  const [quickPay, setQuickPay] = useState(false);
  const openInvoice = (id: string, pay = false) => {
    setQuickPay(pay);
    invoices.select(id);
  };
  const [params, setParams] = useSearchParams();
  const requestedPatient = params.get('patient');
  const [summary, setSummary] = useState<Summary | null>(null);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [filters, setFilters] = useState({ doctor_id: '', department: '', payment_status: params.get('status')||'', search: '', payment_method:'', page: 1 });
  const [range,update]=useState({date_from:params.get('date_from')||'',date_to:params.get('date_to')||''})
  const dates=range.date_from&&range.date_to?range:undefined
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState('');
  const [view, setView] = useState<'queue' | 'tariffs' | 'receipts' | 'shift'>(params.get('view')==='shift'?'shift':params.get('view')==='receipts'?'receipts':'queue');
  const [tariffRevision, setTariffRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setSummary(null);
    if(view!=='queue')return;
    billingApi.read<Summary>('/summary', dates, controller.signal)
      .then(v=>{if(!controller.signal.aborted)setSummary(v)}).catch(() => {
        if (!controller.signal.aborted) setSummary(null);
      });
    return () => controller.abort();
  }, [revision,range,view]);

  useEffect(() => {
    const controller = new AbortController();
    setQueue(null);
    setError('');
    if(view!=='queue')return;
    const timer = window.setTimeout(() => {
      const { page, ...params } = filters;
      billingApi.read<Queue>('/bills', {
        ...Object.fromEntries(Object.entries(params).filter(([, value]) => value)),
        ...dates,page, page_size: 20, patient_id: requestedPatient || undefined,
      }, controller.signal).then(v=>{if(!controller.signal.aborted)setQueue(v)}).catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      });
    }, filters.search ? 250 : 0);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [filters, revision, requestedPatient,range,view]);

  const refresh = () => setRevision(value => value + 1);
  const changeFilter = (name: 'doctor_id' | 'department' | 'payment_status' | 'search' | 'payment_method', value: string) => {
    invoices.clear();
    setFilters(previous => ({ ...previous, [name]: value, page: 1 }));
  };
  const [invoiceDoctors, setInvoiceDoctors] = useState<AssignableDoctor[]>([]);
  const [doctorUnavailable, setDoctorUnavailable] = useState(false);
  const searchBox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (view !== 'queue') return;
    const controller = new AbortController();
    billingApi.read<AssignableDoctor[]>('/invoice-doctors', undefined, controller.signal)
      .then(list => {
        if (!controller.signal.aborted) {
          setInvoiceDoctors(list);
          setDoctorUnavailable(false);
        }
      }).catch(() => { if (!controller.signal.aborted) setDoctorUnavailable(true); });
    const shortcut = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.ctrlKey || e.altKey || e.metaKey || e.defaultPrevented ||
          document.querySelector('dialog[open], [aria-modal="true"]') ||
          (e.target instanceof Element && e.target.closest('input, textarea, select, [contenteditable]'))) return;
      e.preventDefault();
      searchBox.current?.focus();
    };
    window.addEventListener('keydown', shortcut);
    return () => { controller.abort(); window.removeEventListener('keydown', shortcut); };
  }, [view, revision]);
  const metricCards = [
    { name: dates?'Net collections':"Today's net collection" , value: summary && money(summary.total_collected) },
    { name: 'Pending dues', value: summary && money(summary.total_pending) },
    { name: 'Active IPD bills', value: summary?.active_ipd_bills },
    { name: 'Insurance / TPA pending', value: summary && money(summary.insurance_pending) },
  ];
  return <section className="billing-ui space-y-5" aria-labelledby="billing-workspace-title">
    <header className="clinical-hero flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 id="billing-workspace-title" className="text-2xl font-bold text-slate-950">Billing Command Center</h1>
        <p className="mt-1 text-sm text-slate-700">Find patient invoices, receive payments, and resolve unpriced charges.</p>
      </div>
    </header>
    <nav aria-label="Billing views" className="flex flex-wrap gap-2">{(['queue','receipts','shift','tariffs'] as const).map((v,i)=>
      <button key={v} className={view===v?primary:'clinical-button'} aria-pressed={view===v} onClick={()=>{invoices.clear();setView(v)}}>{['All Invoices','Past Receipts','EOD Shift Summary',isAdmin ? 'Billing settings' : 'Service tariffs'][i]}</button>)}</nav>
    {view==='receipts'||view==='shift'?<BillingReports key={view} shift={view==='shift'} methods={methods}/>:view === 'tariffs' ? <>
      {isAdmin && <ConsultationRates onSaved={() => setTariffRevision(value => value + 1)} />}
      {isAdmin && <NumberingSettings />}
      {isAdmin && <UpiSettings />}
      <TariffMaster canUpdate={isAdmin} revision={tariffRevision} />
    </> : <>
      <div className="flex flex-wrap justify-between gap-2">
        <BillingRange initial={dates?'Custom Range':'All dates'} value={range} onChange={v=>{invoices.clear();update(v);setFilters({...filters,page:1})}}/>
        <button className="clinical-button" onClick={()=>{const {page,...rest}=filters;void billingApi.exportCsv({...dates,...Object.fromEntries(Object.entries(rest).filter(([,v])=>v)),patient_id:requestedPatient||undefined}).then(b=>saveFile(b,csvName('invoices',dates))).catch(()=>setError('Export failed. Try a smaller range.'))}}>Export Invoices CSV</button>
      </div>
      <section aria-label="Financial summary"  className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {metricCards.map(({ name, value }) => <FocusCard key={name} className="p-4 text-left"
          itemId={name} selectedId={metrics.selected} onSelect={metrics.toggle}>
          <span className="text-sm font-medium text-slate-700">{name}</span>
          <strong className="mt-2 block break-words text-xl tabular-nums text-slate-950">{value ?? 'Unavailable'}</strong>
        </FocusCard>)}
      </section>
      <div className="min-w-0">
        <section className="clinical-panel space-y-4 p-4" aria-label="Invoice queue">
          <h2 className="text-lg font-semibold text-slate-900">Invoice queue</h2>
          <p className="text-sm text-slate-700">For walk-ins, the consultation charge appears after the doctor signs the visit. Issuing a token alone does not create the charge.</p>
          {requestedPatient && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 p-2 text-sm">
            <span>Showing invoices for the selected patient.</span>
            <button type="button" className="clinical-button" onClick={() => {
              invoices.clear(); setFilters(previous => ({...previous, page: 1})); setParams({});
            }}>Show all invoices</button>
          </div>}
          <div className="grid gap-2 sm:grid-cols-2">
            {(['department','payment_status'] as const).map(k=><div key={k} className="sm:col-span-2 flex flex-wrap gap-1.5" role="group" aria-label={k==='department'?'Department':'Payment status'}>
              {['',...(k==='department'?departments:statuses)].map(v=><button key={v} aria-pressed={filters[k]===v} className={'rounded-full border px-3 py-2 text-xs font-semibold '+(filters[k]===v?'bg-sky-800 text-white':'bg-white text-slate-700')} onClick={()=>changeFilter(k,v)}>{v?statusText(v):k==='department'?'All departments':'All statuses'}</button>)}
            </div>)}
            <Field label="Consulting doctor">
              <select className={inputClass} value={filters.doctor_id} onChange={e=>changeFilter('doctor_id',e.target.value)}>
                <option value="">All doctors</option>
                {invoiceDoctors.map(d=><option key={d.id} value={d.id}>{d.full_name}{d.department && ' / '+d.department}</option>)}
              </select>
              {doctorUnavailable && <span role="alert">Doctor list unavailable. Reload to retry.</span>}
            </Field>
            <Field label="Payment method"><select className={inputClass} value={filters.payment_method} onChange={e=>changeFilter('payment_method',e.target.value)}><option value="">All methods</option><Options values={methods}/></select></Field>
            <label className="space-y-1 text-sm font-medium sm:col-span-2">
              <span>Invoice, receipt, UHID or full name</span>
              <input ref={searchBox} aria-keyshortcuts="/" className={inputClass} value={filters.search}
                onChange={event => changeFilter('search', event.target.value)} type="search" maxLength={150} />
            </label>
          </div>
          {error && <div role="alert" className="space-y-2 rounded-lg bg-rose-50 p-3 text-sm text-rose-800">
            <p>{error}</p><button type="button" className="clinical-button" onClick={refresh}>Retry</button>
          </div>}
          {!queue && !error && <Skeleton label="Loading invoices" />}
          {queue && queue.items.length === 0 && <EmptyState title="No invoices found">Try a different search or filter.</EmptyState>}
          <p className="hidden text-xs text-slate-700 sm:block">/ Search &middot; Up and Down move between invoices &middot; Enter selects &middot; Esc closes</p>
          <div className="space-y-2" onKeyDown={event => {
            if (!(event.target instanceof HTMLElement) || !event.target.matches('[data-invoice]') ||
                !['ArrowDown', 'ArrowUp'].includes(event.key)) return;
            const rows = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[data-invoice]'));
            event.preventDefault();
            rows[rows.indexOf(event.target) + (event.key === 'ArrowDown' ? 1 : -1)]?.focus();
          }}>{queue?.items.map(invoice => <article key={invoice.id} className="rounded-xl border border-l-4 border-slate-200 bg-white focus-within:border-l-sky-700 focus-within:shadow-sm has-[[aria-pressed=true]]:border-l-sky-700"><FocusCard key={invoice.id}
            data-invoice={invoice.id} aria-haspopup="dialog" itemId={invoice.id} selectedId={invoices.selected} onSelect={openInvoice}
            className="flex w-full flex-wrap items-center justify-between gap-2 p-3 text-left !opacity-100 !filter-none aria-pressed:bg-sky-50 focus-visible:ring-2 focus-visible:ring-sky-700">
            <span className="min-w-0">
              <strong className="block break-words">{invoice.patient_name || 'Patient record'}</strong>
              <span className="block text-sm text-slate-600">{invoice.bill_number} · {invoice.uhid || 'UHID unavailable'} · {invoice.bill_type} · Issued {dateFormat.format(new Date(invoice.created_at))}</span>
              <Visit invoice={invoice}/>
            </span>
            <span className="flex flex-wrap items-center justify-end gap-2">
              <InvoiceStatus invoice={invoice} />
              <strong className="tabular-nums">{money(invoice.balance_due)} due</strong>
            </span>
          </FocusCard><div className="flex flex-wrap gap-3 px-3 pb-3 text-sm font-semibold text-sky-800">
          <button aria-haspopup="dialog" onClick={()=>openInvoice(invoice.id)}>View invoice</button>
          {invoice.card_ready && invoice.encounter_id &&
            <OpdCardPrint id={invoice.encounter_id} />}
          {paise(invoice.balance_due)>0 && !invoice.has_unpriced_items && <button aria-haspopup="dialog" onClick={()=>openInvoice(invoice.id,true)}>Record payment</button>}
          <button onClick={()=>billingApi.pdf(invoice.id).then(b=>saveFile(b,invoice.bill_number+'.pdf')).catch(()=>setError('Download failed'))}>Download PDF</button></div></article>)}</div>
          {queue && queue.total > queue.page_size && <nav className="flex flex-wrap items-center justify-between gap-2" aria-label="Invoice pages">
            <button type="button" className="clinical-button" disabled={filters.page === 1}
              onClick={() => { invoices.clear(); setFilters(p => ({ ...p, page: p.page - 1 })); }}>Previous</button>
            <span>Page {filters.page} of {Math.ceil(queue.total / queue.page_size)}</span>
            <button type="button" className="clinical-button" disabled={filters.page * queue.page_size >= queue.total}
              onClick={() => { invoices.clear(); setFilters(p => ({ ...p, page: p.page + 1 })); }}>Next</button>
          </nav>}
        </section>
        {invoices.selected && <InvoiceDrawer key={invoices.selected} billId={invoices.selected} quickPay={quickPay}
          canUpdate={canUpdate} isAdmin={isAdmin} close={invoices.clear} refreshQueue={refresh} />}
      </div>
    </>}
  </section>;
}

function InvoiceDrawer({ billId, canUpdate, isAdmin, close, refreshQueue, quickPay }: {
  quickPay?: boolean;
  billId: string; canUpdate: boolean; isAdmin: boolean; close: () => void; refreshQueue: () => void;
}) {
  const { verifySession, sessionIssue } = useAuth();
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [refundReceipt,setRefundReceipt] = useState('');
  const [refundAmount,setRefundAmount] = useState('');
  const [action, setAction] = useState<Action>('Pay');
  const [unpriced, setUnpriced] = useState<Line | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [tariffs, setTariffs] = useState<Tariff[]>([]);
  const [tariffId, setTariffId] = useState('');
  const [showQr, setShowQr] = useState(false);
  const [paymentMethod, setPaymentMethod] = useState('CASH');
  const [amount, setAmount] = useState('');
  const [paymentPayer, setPaymentPayer] = useState('SELF_PAY');
  const requestId = useRef(crypto.randomUUID());
  const base = '/bills/' + billId;
  const panel = useRef<HTMLDialogElement>(null);
  const paymentInput = useRef<HTMLInputElement>(null);
  const [jump, setJump] = useState<'payer' | 'amount' | null>(quickPay ? 'amount' : null);
  useEffect(() => {
    const dialog = panel.current;
    if (!dialog || sessionIssue) return;
    const opener = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      const target = opener instanceof HTMLElement && opener.isConnected
        ? opener : document.querySelector<HTMLElement>(`[data-invoice="${billId}"]`) ?? document.querySelector<HTMLElement>('input[aria-keyshortcuts="/"]');
      target?.focus({preventScroll:true});
    };
  }, [billId, sessionIssue]);

  useEffect(() => {
    if (!jump || !ledger || sessionIssue) return;
    const target = jump === 'payer' ? panel.current?.querySelector<HTMLSelectElement>('select[name=payer]') : paymentInput.current;
    target?.scrollIntoView({block:'center'});
    target?.focus({preventScroll:true});
    setJump(null);
  }, [jump, ledger, sessionIssue]);

  useEffect(() => {
    const controller = new AbortController();
    billingApi.read<Ledger>(base + '/ledger', undefined, controller.signal)
      .then(setLedger).catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      });
    return () => controller.abort();
  }, [base]);

  useEffect(() => {
    if (action !== 'Charge') return;
    const controller = new AbortController();
    billingApi.read<Tariff[]>('/tariffs', undefined, controller.signal).then(setTariffs)
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [action]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const value = (name: string) => String(data.get(name) || '');
    const optional = (name: string) => value(name).trim() || null;
    setBusy(true); setError(''); setNotice('');
    try {
      if (!await verifySession()) return;
      if (unpriced) {
        await billingApi.write('put', base + '/items/' + unpriced.id + '/pricing', {
          unit_price: value('amount'), gst_percentage: value('gst'), hsn_sac_code: optional('hsn'),
        });
        setUnpriced(null);
      } else if (action === 'Pay') {
        if (!withinBalance(value('amount')) || value('payer') !== selectedPayer?.payer) return;
        await billingApi.write('post', base + '/payments', {
          amount: value('amount'), payment_method: value('method'), payer: value('payer'),
          transaction_reference: optional('reference'),
        }, requestId.current);
      } else if (action === 'Refund') {
        if (!validRefund) return;
        await billingApi.write('post', base + '/refund', {
          amount: value('amount'), payment_id: value('payment'), reason: value('reason'),
          refund_method: value('method'), issue_credit: data.has('credit'), refund_id: requestId.current,
        });
      } else if (action === 'Payers') {
        const shares = Object.fromEntries(payerNames.map(payer => [payer, Math.round(Number(value(payer)) * 100)]));
        await billingApi.write('put', base + '/payer-splits', { shares });
      } else if (action === 'Discount') {
        await billingApi.write('put', base + '/discount', { amount: value('amount') });
      } else {
        const tariff = tariffs.find(item => item.id === tariffId);
        await billingApi.write('post', base + '/items', {
          description: tariff?.service_name || value('description'), department: value('department'), item_type: 'OTHER',
          quantity: Number(value('quantity')), discount_percent: value('line_discount'),
          ...(tariff ? { catalog_type: 'TARIFF', catalog_id: tariff.id }
            : { unit_price: value('amount'), tax_percent: value('gst'), hsn_sac_code: optional('hsn') }),
          reference_id: requestId.current,
        });
      }
      requestId.current = crypto.randomUUID();
      form.reset();
      setAmount('');
      setShowQr(false);
      setRefundAmount('');
      setNotice('Saved to the invoice.');
      refreshQueue();
      setLedger(await billingApi.read<Ledger>(base + '/ledger'));
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function download(filename: string, documentId?: { receipt_id: string } | { credit_id: string }) {
    setError('');
    try {
      const url = URL.createObjectURL(await billingApi.pdf(billId, documentId));
      const link = document.createElement('a');
      link.href = url;
      link.download = filename + '.pdf';
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) { setError(errorMessage(failure)); }
  }

  useEffect(() => {
    if (ledger && panel.current && document.activeElement === document.body) {
      panel.current.querySelector<HTMLButtonElement>('button[aria-label="Close invoice"]')?.focus({preventScroll:true});
    }
  }, [ledger]);
  const dismiss = () => { if (!busy) close(); };
  const dialogProps = {
    ref: panel, className: 'invoice-dialog', 'aria-label': 'Invoice details',
    onCancel: (event: React.SyntheticEvent) => { event.preventDefault(); dismiss(); },
  };
  if (!ledger) return <dialog {...dialogProps}><div className="p-5">
    {error ? <p role="alert">{error}</p> : <Skeleton label="Loading invoice" />}
    <button type="button" className="clinical-button mt-2" onClick={close}>Close invoice</button>
  </div></dialog>;
  const { bill, payments, refunds, payers } = ledger;
  const open = bill.payment_status !== 'CANCELLED' && bill.payment_status !== 'REFUNDED';
  const unpaid = open && Number(bill.balance_due) > 0 && !bill.has_unpriced_items;
  const groups = bill.items.reduce<Record<string, Line[]>>((map, item) => {
    (map[item.rcm_department || bill.bill_type] ??= []).push(item);
    return map;
  }, {});
  const due = payers.filter(p=>paise(p.balance_due)>0);
  const selectedPayer = due.find(p=>p.payer===paymentPayer) ?? due[0];
  const withinBalance = (amount: string) => !!selectedPayer && /^\d+(?:\.\d{1,2})?$/.test(amount) &&
    paise(amount)>0 && paise(amount)<=paise(selectedPayer.balance_due);
  const validPayment = withinBalance(amount);
  const timeline = [
    ...payments.map(payment => ({at:payment.payment_date, payment, refund:null})),
    ...refunds.map(refund => ({at:refund.refunded_at, refund, payment:payments.find(p=>p.id===refund.payment_id)})),
  ].sort((a,b)=>Date.parse(b.at)-Date.parse(a.at));
  const refundable=payments.filter(p=>p.payment_method!=='ADVANCE');
  const original = refundable.find(p=>p.id===refundReceipt) ?? refundable[0];
  const remaining = original ? paise(original.amount)-refunds.filter(r=>r.payment_id===original.id)
    .reduce((n,r)=>n+paise(r.amount),0) : 0;
  const validRefund = /^\d+(?:\.\d{1,2})?$/.test(refundAmount) && paise(refundAmount)>0 && paise(refundAmount)<=remaining;
  const credit = refunds.reduce((n,r)=>n+paise(r.credit_amount),0);
  const returned = refunds.reduce((n,r)=>n+paise(r.amount),0);
  const gross = payments.reduce((n,p)=>n+paise(p.amount),0);
  const byMethod = payments.reduce<Record<string,number>>((totals,p)=>{
    totals[p.payment_method]=(totals[p.payment_method]??0)+paise(p.amount);
    return totals;
  },{});
  const available = actions.filter(mode => mode === 'Pay' || (canUpdate && (
    mode === 'Refund' ? isAdmin && refundable.length > 0 : open && bill.payment_status !== 'PAID' && payments.length === 0
  )));

  const total = paise(bill.total_amount);
  const progress = open && total > 0 && !bill.has_unpriced_items
    ? Math.min(paise(bill.balance_due)>0 ? 99 : 100, Math.max(0, Math.round(paise(bill.paid_amount)*100/total))) : null;
  const doctor = bill.visit_doctor || ledger.context?.doctor;
  const department = bill.visit_department || ledger.context?.department;
  const stamp = (date: string) => new Date(date).toLocaleString('en-IN', {
    dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata',
  }) + ' IST';
  return <dialog {...dialogProps}>
    <section className="invoice-panel flex max-h-[92dvh] flex-col">
    <header className="shrink-0 space-y-3 border-b border-slate-200 bg-slate-50 p-3 sm:p-5">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <h2 id="billing-invoice-title" className="text-lg font-bold">{bill.patient_name || 'Patient invoice'}</h2>
          <p className="text-xs text-slate-700 sm:text-sm">{bill.uhid} &middot; {bill.bill_number}</p>
        </div>
        <button type="button" className="clinical-button shrink-0" disabled={busy} onClick={dismiss} aria-label="Close invoice">Close &times;</button>
      </div>
      <dl className="grid grid-cols-3 gap-2 text-xs text-slate-700 sm:text-sm">
        <div><dt>Invoice total</dt><dd className="invoice-value">{money(bill.total_amount)}</dd></div>
        <div><dt>Net received</dt><dd className="invoice-value text-emerald-800">{money(bill.paid_amount)}</dd></div>
        <div><dt>Outstanding</dt><dd className={'invoice-value '+(unpaid?'text-amber-800':'')}>{money(bill.balance_due)}</dd></div>
      </dl>
      {progress !== null && <div className="flex items-center gap-3">
        <progress aria-label="Payment progress" value={progress} max={100} className="h-2 min-w-0 flex-1 overflow-hidden rounded-full accent-emerald-600"/>
        <span className="text-xs font-semibold text-emerald-800">{progress}% paid</span>
      </div>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <InvoiceStatus invoice={bill} />
        {unpaid && selectedPayer && <button type="button" disabled={busy} className="clinical-primary"
          onClick={()=>{
            setUnpriced(null);
            setAction('Pay');
            if (due.length === 1) setAmount((paise(selectedPayer.balance_due)/100).toFixed(2));
            setJump(due.length > 1 ? 'payer' : 'amount');
          }}>
          {due.length>1 ? 'Choose payer' : 'Pay remaining '+money(selectedPayer.balance_due)}
        </button>}
      </div>
    </header>
    <div className="invoice-scroll min-h-0 space-y-4 overflow-y-auto overscroll-contain p-3 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-sm font-bold text-sky-800">{ledger.context?.hospital} &middot; TAX INVOICE</p>
          <p className="text-xs">{[ledger.context?.address,ledger.context?.phone,ledger.context?.email,ledger.context?.gstin].filter(Boolean).join(' / ')}</p>
        </div>
        {bill.bill_type==='IPD' && <button className="clinical-button" type="button"
          onClick={()=>void ipdApi.statement(bill.id).catch(()=>setError('No inpatient statement available for this invoice.'))}>IPD statement PDF</button>}
        <button type="button" className="clinical-button" onClick={() => void download(bill.bill_number)}>Download invoice PDF</button>
      </div>
      <div className="grid gap-3 border-b border-slate-200 pb-4 text-sm sm:grid-cols-2">
        <div><h3 className="font-semibold">Patient details</h3>
          <p>{[ledger.context?.age!=null?ledger.context.age+' yrs':'',ledger.context?.gender,ledger.context?.abha].filter(Boolean).join(' / ')}</p>
          {bill.created_at && <p>Issued {stamp(bill.created_at)}</p>}
        </div>
        <div><h3 className="font-semibold">Consulting doctor</h3>
          <p>{[doctor,department].filter(Boolean).join(' / ') || 'Not recorded'}</p>
          {bill.visit_at && <p>Visit {stamp(bill.visit_at)}</p>}
        </div>
      </div>
    {Number(ledger.estimated_unposted_stay) > 0 && <p className="rounded-lg bg-sky-50 p-3 text-sm text-slate-800">
      Bed and nursing accrual since the last transfer is estimated at <strong>{money(ledger.estimated_unposted_stay)}</strong>.
      This amount posts at the next transfer or when the stay is closed for billing.
    </p>}
    {ledger.patient_coverage && <section className="rounded-lg bg-slate-50 p-3 text-sm">
      <h3 className="font-semibold">Patient policy on file</h3>
      <p>{[ledger.patient_coverage.insurer_name, ledger.patient_coverage.tpa_name, ledger.patient_coverage.policy_number_masked].filter(Boolean).join(' · ')}</p>
      {ledger.patient_coverage.valid_until && <p>Valid until {ledger.patient_coverage.valid_until}</p>}
    </section>}
    <dl className="grid grid-cols-2 gap-2 text-sm tabular-nums sm:grid-cols-3">
      {[
        ['Subtotal', bill.subtotal], ['Discount', bill.discount_amount], ['GST', bill.tax_amount], ...(paise(bill.tax_amount)?[['CGST (intra-state)',Math.floor(paise(bill.tax_amount)/2)/100],['SGST (intra-state)',Math.ceil(paise(bill.tax_amount)/2)/100]]:[]),
        ['Before credits', (paise(bill.total_amount)+credit)/100], ['Credit adjustment', credit ? -credit/100 : 0],
        ['Adjusted total', bill.total_amount], ['Net received', bill.paid_amount],
      ].map(([name, value]) => <div key={name}><dt className="text-slate-600">{name}</dt><dd className="font-semibold">{money(value)}</dd></div>)}
    </dl>
    <p className="text-sm font-medium text-sky-900">{ledger.context?.amount_in_words}</p>
    {Object.entries(groups).map(([department, items]) => <section className="space-y-2" key={department}>
      <h3 className="font-semibold text-slate-900">{department}</h3>
      <ul className="divide-y divide-slate-200">
        {items.map((item,index) => <li key={item.id} className="flex flex-wrap items-start justify-between gap-2 py-2 text-sm">
          <span><b className="text-slate-500">{index+1}. </b>{item.description.replace(/\bOPD_CONSULT\b/gi,'OPD consultation')}<span className="block text-slate-600">
            Qty {item.quantity} · {money(item.unit_price)} · GST {item.tax_percent}%{item.hsn_sac_code && ' · HSN/SAC ' + item.hsn_sac_code}
          </span></span>
          {item.ipd_unpriced ? (
            canUpdate && open ? <button type="button" className="clinical-button" disabled={busy} onClick={() => setUnpriced(item)}>Set price</button>
              : <StatusPill tone="warning">Pricing required</StatusPill>
          ) : item.is_package_included ? <StatusPill tone="positive">Package included</StatusPill> : <strong className="tabular-nums">{money(item.total)}</strong>}
        </li>)}
      </ul>
    </section>)}
    <section className="space-y-2">
      <h3 className="font-semibold">Payer balances</h3>
      <ul className="space-y-1 text-sm">{payers.filter(payer => payer.share_bps > 0 || Number(payer.paid) > 0).map(payer =>
        <li className="flex justify-between gap-2 tabular-nums" key={payer.payer}>
          <span>{statusText(payer.payer)} · {money(payer.allocated)} allocated</span><strong>{money(payer.balance_due)} due</strong>
        </li>)}</ul>
    </section>
    {payments.length > 0 && <section className="space-y-2">
      <h3 className="font-semibold">Receipts and credits</h3>
      <div className="grid gap-1 rounded-lg bg-sky-50 p-3 text-sm tabular-nums sm:grid-cols-2">
        {Object.entries(byMethod).map(([method,total])=><span key={method}>{statusText(method)} · {money(total/100)}</span>)}
        <strong>Total received {money(gross/100)}</strong><span>Total refunded {money(returned/100)}</span>
        <strong>Net received {money((gross-returned)/100)}</strong>
      </div>
      <h4 className="font-semibold">Payment history</h4>
      <ol className="divide-y divide-slate-200 text-sm" aria-label="Payment history">
        {timeline.map(({at, payment, refund}) => <li key={refund?.id ?? payment!.id}
          className="flex flex-wrap items-center justify-between gap-2 py-3">
          <div className="min-w-0 break-words">
            <strong className={refund ? 'text-rose-800' : 'text-emerald-800'}>
              {refund ? money(refund.amount)+' refunded' : money(payment!.amount)+(payment!.payment_method==='ADVANCE'?' applied':' received')}
            </strong> &middot; {refund?.refund_method ?? payment?.payment_method}
            {payment?.payer && ' / '+statusText(payment.payer)}
            <p>{payment?.receipt_number || 'Original receipt unavailable'}</p>
            {refund && <p>{refund.credit_note_number} &middot; {money(refund.credit_amount)} credit</p>}
            <time className="text-xs text-slate-700" dateTime={at}>{new Date(at).toLocaleString('en-IN',
              {timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'short'})} IST</time>
          </div>
          {refund ? <button type="button" className="clinical-button" onClick={()=>void download(refund.credit_note_number,{credit_id:refund.id})}>Refund PDF</button>
            : payment && <button type="button" className="clinical-button" onClick={()=>void download(payment.receipt_number,{receipt_id:payment.id})}>Receipt PDF</button>}
        </li>)}
      </ol>
    </section>}
    <div className="flex flex-wrap gap-2" aria-label="Invoice actions">
      {available.map(mode => <button id={mode==='Pay'?'quick-pay':undefined} key={mode} type="button"  className={mode === 'Refund' ? 'clinical-button !border-rose-300 !text-rose-800 aria-pressed:!bg-rose-50 aria-pressed:ring-2 aria-pressed:ring-rose-600' : !unpriced && action === mode ? primary : "clinical-button"} aria-pressed={!unpriced && action === mode}
        disabled={busy} onClick={() => { setAmount(''); setRefundAmount(''); setAction(mode); setUnpriced(null); setShowQr(false); setError(''); setNotice(''); }}>{mode}</button>)}
    </div>
    {error && <p role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}
    {notice && <p role="status" className="rounded-lg bg-emerald-50 p-2 text-sm text-emerald-800">{notice}</p>}
    {!unpriced && action === 'Pay' && !unpaid && <p className="text-sm text-slate-600">
      {bill.has_unpriced_items ? 'Resolve unpriced charges before receiving payment.' : 'No payment is due.'}
    </p>}
    {(unpriced || (available.includes(action) && (action !== 'Pay' || unpaid))) &&
      <form onSubmit={save} key={unpriced?.id || action} className="grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
        {unpriced ? <>
          <h3 className="font-semibold sm:col-span-2">Set price for {unpriced.description}</h3>
          <Field label="Unit price"><CurrencyInput min="0" /></Field>
          <TaxFields />
        </> : action === 'Payers' ? payerNames.map(name => <Field key={name} label={statusText(name) + ' (%)'}>
          <input className={inputClass} name={name} type="number" step="0.01" min="0" max="100" required
            defaultValue={(payers.find(payer => payer.payer === name)?.share_bps ?? 0) / 100} />
        </Field>) : action === 'Discount' ? <Field label="Invoice discount"><CurrencyInput min="0" /></Field>
          : action === 'Charge' ? <>
            <Field label="Price source"><select className={inputClass} value={tariffId} onChange={event => setTariffId(event.target.value)}>
              <option value="">Ad-hoc charge</option>
              {tariffs.filter(item => item.is_active).map(item => <option value={item.id} key={item.id}>{item.service_name} · {money(item.unit_price)}</option>)}
            </select></Field>
            {!tariffId && <Field label="Description"><input className={inputClass} name="description" required maxLength={500} /></Field>}
            <Field label="Department"><select className={inputClass} name="department" defaultValue={bill.bill_type}>
              <Options values={departments} />
            </select></Field>
            <Field label="Quantity"><input className={inputClass} name="quantity" type="number" min="1" defaultValue="1" required /></Field>
            {!tariffId && <Field label="Unit price"><CurrencyInput min="0" /></Field>}
            <Field label="Line discount (%)"><input className={inputClass} name="line_discount" type="number" min="0" max={isAdmin ? 100 : 10} step="0.01" defaultValue="0" required /></Field>
            {!tariffId && <TaxFields />}
          </> : <>
            {action==='Refund' ? <Field label="Refund amount">
              <input required type="number" step="0.01" min="0.01" max={remaining/100} name="amount" className={inputClass}
                value={refundAmount} onChange={e=>setRefundAmount(e.target.value)}/>
              <span aria-live="polite">Refundable {money(remaining/100)}</span>
              {refundAmount && !validRefund && <span role="alert" className="block text-rose-800">Enter a positive amount within the receipt balance.</span>}
            </Field> : <div className="min-w-0 space-y-1">
              <Field label="Payment amount">
                <input ref={paymentInput} type="number" name="amount" inputMode="decimal" required min="0.01" step="0.01"
                  max={selectedPayer?.balance_due ?? 0} value={amount} className={inputClass} onChange={e=>setAmount(e.target.value)}/>
              </Field>
              {selectedPayer && <button className="clinical-button w-full !border-sky-300 !bg-sky-50 !text-sky-900" type="button" disabled={busy}
                onClick={()=>setAmount((paise(selectedPayer.balance_due)/100).toFixed(2))}>
                Pay full {money(selectedPayer.balance_due)} / {statusText(selectedPayer.payer)}
              </button>}
              {amount && !validPayment && <p role="alert">Enter a positive amount within this payer's balance.</p>}
            </div>}
            <Field label="Payment method"><select className={inputClass} name="method" value={action === 'Pay' ? paymentMethod : undefined}
              onChange={event => { if (action === 'Pay') setPaymentMethod(event.target.value); setShowQr(false); }}><Options values={methods} /></select></Field>
            {action === 'Pay' ? <>
              <Field label="Payer"><select className={inputClass} name="payer" disabled={busy} value={selectedPayer?.payer ?? ''} onChange={event => {
                setAmount(''); setPaymentPayer(event.target.value); setShowQr(false);
              }}>
                {payers.filter(payer => Number(payer.balance_due) > 0).map(payer =>
                  <option key={payer.payer} value={payer.payer}>{statusText(payer.payer)} · {money(payer.balance_due)} due</option>)}
              </select></Field>
              <Field label="Transaction reference (optional)"><input className={inputClass} name="reference" maxLength={96} /></Field>
              {paymentMethod === 'UPI' && selectedPayer?.payer === 'SELF_PAY' && payers.some(p => p.payer === 'SELF_PAY' && Number(p.balance_due) > 0) &&
                <div className="sm:col-span-2">
                  <button type="button" className="clinical-button" onClick={() => setShowQr(value => !value)}>
                    {showQr ? 'Hide UPI QR' : 'Scan & pay UPI'}
                  </button>
                  {showQr && <UpiQr billId={billId} due={payers.find(p => p.payer === 'SELF_PAY')!.balance_due} />}
                </div>}
            </> : <>
              <Field label="Original receipt"><select className={inputClass} name="payment" required value={original?.id} onChange={e=>{setRefundReceipt(e.target.value);setRefundAmount('');}}>
                {refundable.map(payment => <option key={payment.id} value={payment.id}>{payment.receipt_number}</option>)}
              </select></Field>
              <Field label="Reason"><input className={inputClass} name="reason" required minLength={3} maxLength={500} /></Field>
              <label className="flex items-center gap-2 text-sm sm:col-span-2">
                <input name="credit" type="checkbox" defaultChecked /> Apply a matching credit to the invoice
              </label>
            </>}
          </>}
        <button type="submit" className={primary + ' sm:col-span-2'} disabled={busy || (!unpriced && action==='Pay' && !validPayment) || (!unpriced && action==='Refund' && !validRefund)}>
          {busy ? 'Saving…' : unpriced ? 'Save price' : action === 'Pay' ? 'Record payment' : action === 'Refund' ? 'Record refund' : 'Save ' + action.toLowerCase()}
        </button>
      </form>}
    </div>
    </section>
  </dialog>;
}

function UpiQr({ billId, due }: { billId: string; due: Amount }) {
  const [image, setImage] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    billingApi.upiQr(billId, controller.signal).then(setImage)
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [billId, due]);
  if (error) return <p className="mt-2 text-sm text-slate-700">{error}</p>;
  if (!image) return <Skeleton label="Generating UPI QR" />;
  return <div className="mt-2 space-y-2 text-sm">
    <img alt={'Scan to pay the patient balance of ' + money(due)} width={200} height={200} src={image} />
    <p>Confirm the payee and {money(due)} in the UPI app. Record the payment here after verifying the transfer.</p>
  </div>;
}

type Prefixes = { invoice_prefix: string; receipt_prefix: string };

function NumberingSettings() {
  const [draft, setDraft] = useState<Prefixes>();
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    billingApi.read<Prefixes>('/numbering', undefined, controller.signal).then(setDraft)
      .catch(() => { if (!controller.signal.aborted) setMessage('Unable to load numbering. Reopen Billing settings to retry.'); });
    return () => controller.abort();
  }, []);
  const stamp = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Kolkata'}).format(new Date()).replace(/-/g, '');
  const valid = draft && /^[A-Z][A-Z0-9]{0,2}$/.test(draft.invoice_prefix)
    && /^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*$/.test(draft.receipt_prefix) && draft.receipt_prefix.length <= 8;
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!valid || busy) return;
    setBusy(true);
    try {
      setDraft(await billingApi.write<Prefixes>('put', '/numbering', draft));
      setMessage('Prefixes saved for new documents.');
    } catch { setMessage('Unable to save prefixes. Please try again.'); }
    finally { setBusy(false); }
  }
  return <form className="rounded-xl border border-slate-200 bg-white p-5 space-y-3" onSubmit={save}>
    <h2 className="font-bold text-slate-900">Invoice numbering</h2>
    <p className="text-sm text-slate-600">Changes apply to new documents only. Daily counters continue until midnight IST. Examples use 0001.</p>
    {draft && <>
      <div className="grid gap-4 sm:grid-cols-2">
        {(['invoice_prefix','receipt_prefix'] as const).map(key => {
          const invoice = key === 'invoice_prefix';
          return <label key={key} className="grid gap-1 text-sm">
            {invoice ? 'Invoice prefix' : 'Receipt prefix'}
            <input className={inputClass} required disabled={busy} maxLength={invoice ? 3 : 8}
              value={draft[key]} onChange={e => {setMessage(''); setDraft({...draft,[key]:e.target.value.toUpperCase()});}} />
            <span className="text-slate-600">{invoice ? '1-3 letters or digits, starting with a letter.' : 'Up to 8 characters. Start with a letter. Hyphens may separate groups.'}</span>
            <span className="rounded-lg bg-sky-50 px-3 py-2 font-mono text-sky-900">{draft[key]}-{stamp}-0001</span>
          </label>;
        })}
      </div>
      {!valid && <p role="alert" className="text-red-700">Check both prefixes. Use A-Z and 0-9, with optional separators for receipts.</p>}
      <button className={primary} disabled={!valid || busy}>{busy ? 'Saving...' : 'Save prefixes'}</button>
    </>}
    <p role="status" className="text-sm">{message}</p>
  </form>;
}

function UpiSettings() {
  const { verifySession } = useAuth();
  const [vpa, setVpa] = useState('');
  const [busy, setBusy] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    billingApi.read<{ upi_vpa: string | null }>('/upi-settings', undefined, controller.signal)
      .then(result => { setVpa(result.upi_vpa ?? ''); setLoaded(true); })
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(errorMessage(failure)); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, []);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setNotice(''); setError('');
    try {
      if (!await verifySession()) return;
      await billingApi.write('put', '/upi-settings', { upi_vpa: vpa.trim() || null });
      setNotice(vpa.trim() ? 'UPI address saved for this hospital.' : 'UPI QR payments disabled for this hospital.');
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <form onSubmit={save} className="clinical-surface space-y-3 p-4">
    <h3 className="font-semibold">UPI payment address</h3>
    <div className="flex flex-wrap items-end gap-3">
      <Field label="Hospital UPI address"><input className={inputClass} maxLength={128} value={vpa}
        autoComplete="off" spellCheck={false} disabled={!loaded || busy} onChange={event => setVpa(event.target.value)} /></Field>
      <button type="submit" className={primary} disabled={!loaded || busy}>Save UPI settings</button>
    </div>
    <p className="text-sm text-slate-600">Use the hospital’s verified payment address. Leave it blank to disable QR payments.</p>
    {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
  </form>;
}

function TaxFields() {
  return <>
    <Field label="GST (%)"><input className={inputClass} name="gst" type="number" min="0" max="100" step="0.01" defaultValue="0" required /></Field>
    <Field label="HSN / SAC (optional)"><input className={inputClass} name="hsn" inputMode="numeric" pattern="[0-9]+" maxLength={20} /></Field>
  </>;
}

function ConsultationRates({ onSaved }: { onSaved: () => void }) {
  const { verifySession } = useAuth();
  const [doctors, setDoctors] = useState<AssignableDoctor[]>([]);
  const [doctorError, setDoctorError] = useState('');
  const [doctorId, setDoctorId] = useState('');
  const [rate, setRate] = useState<ConsultationRate | null>(null);
  const [amount, setAmount] = useState('');
  const [gst, setGst] = useState('0');
  const [hsn, setHsn] = useState('');
  const [active, setActive] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let current = true;
    encountersApi.listAssignableDoctors().then(items => { if (current) setDoctors(items); })
      .catch((failure: unknown) => { if (current) setDoctorError(errorMessage(failure)); });
    return () => { current = false; };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    billingApi.read<ConsultationRate>('/consultation-rate', doctorId ? { doctor_id: doctorId } : undefined, controller.signal)
      .then(result => {
        const initial = result.configured ?? result.effective;
        setAmount(initial ? String(initial.unit_price) : '');
        setGst(initial ? String(initial.gst_percentage) : '0');
        setHsn(initial?.hsn_sac_code ?? '');
        setActive(result.configured?.is_active ?? true);
        setRate(result);
      })
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [doctorId]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(''); setNotice(''); setSaving(true);
    try {
      if (!await verifySession()) return;
      const result = await billingApi.write<ConsultationRate>('put', '/consultation-rate', {
        doctor_id: doctorId || null, unit_price: amount, gst_percentage: gst, hsn_sac_code: hsn || null, is_active: active,
      });
      setRate(result);
      onSaved();
      setNotice('Consultation rate saved for future walk-in charges.');
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }

  return <form onSubmit={save} className="clinical-surface space-y-3 p-4">
    <h2 className="font-semibold">Walk-in consultation rates</h2>
    <p className="text-sm text-slate-600">Set the hospital default or choose a doctor by name. Doctor and department rates take precedence over the hospital default.</p>
    <Field label="Rate applies to">
      <select value={doctorId} className={inputClass} disabled={saving} onChange={event => {
        setDoctorId(event.target.value); setRate(null); setError(''); setNotice('');
      }}>
        <option value="">Hospital default</option>
        {doctors.map(doctor => <option key={doctor.id} value={doctor.id}>
          {doctor.full_name}{doctor.department ? ' · ' + doctor.department : ''}
        </option>)}
      </select>
    </Field>
    {doctorError && <p role="alert" className="text-sm text-rose-700">{doctorError}</p>}
    {!rate && !error && <Skeleton label="Loading consultation rate" />}
    {rate && <>
      <p className="text-sm text-slate-700">Current rate for this selection{' '}
        {rate.effective ? <strong>{money(rate.effective.unit_price)} · {statusText(rate.effective_scope!)} rate · {rate.effective.gst_percentage}% GST</strong>
          : <strong>Pricing required</strong>}
      </p>
      <fieldset disabled={saving} className="grid gap-3 sm:grid-cols-3">
        <Field label="Unit price"><input className={inputClass} type="number" min="0" max="99999999.99" step="0.01" required
          value={amount} onChange={event => setAmount(event.target.value)} /></Field>
        <Field label="GST (%)"><input className={inputClass} type="number" min="0" max="100" step="0.01" required
          value={gst} onChange={event => setGst(event.target.value)} /></Field>
        <Field label="HSN / SAC (optional)"><input className={inputClass} inputMode="numeric" pattern="[0-9]+" maxLength={20}
          value={hsn} onChange={event => setHsn(event.target.value)} /></Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active}
          onChange={event => setActive(event.target.checked)} /> Active</label>
      </fieldset>
      {active && amount !== '' && <p className="text-sm text-slate-700">
        Rate to save <strong>{money(amount)} plus {gst || '0'}% GST</strong>.
      </p>}
      <button type="submit" className={primary} disabled={saving}>Save consultation rate</button>
    </>}
    {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
  </form>;
}

function TariffMaster({ canUpdate, revision }: { canUpdate: boolean; revision: number }) {
  const { verifySession } = useAuth();
  const [tariffs, setTariffs] = useState<Tariff[] | null>(null);
  const [selected, setSelected] = useState<Tariff | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    billingApi.read<Tariff[]>('/tariffs', undefined, controller.signal).then(setTariffs).catch((failure: unknown) => {
      if (!controller.signal.aborted) setError(errorMessage(failure));
    });
    return () => controller.abort();
  }, [revision]);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const value = (name: string) => String(data.get(name) || '');
    setBusy(true); setError(''); setNotice('');
    try {
      if (!await verifySession()) return;
      const tariff = await billingApi.write<Tariff>('put', '/tariffs', {
        service_code: value('code'), service_name: value('name'), category: value('category'),
        unit_price: value('amount'), gst_percentage: value('gst'), hsn_sac_code: value('hsn') || null,
        is_active: data.has('active'),
      });
      setTariffs(await billingApi.read<Tariff[]>('/tariffs'));
      setSelected(tariff);
      setNotice('Tariff saved for future charges.');
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }
  return <section className="clinical-panel space-y-4 p-4">
    <h2 className="text-lg font-semibold">Service tariffs</h2>
    {error && <p role="alert" className="text-sm text-rose-800">{error}</p>}
    {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
    {!tariffs && !error && <Skeleton label="Loading tariffs" />}
    {tariffs?.length === 0 && <EmptyState title="No tariffs configured">Add a tariff for the services your hospital bills.</EmptyState>}
    {tariffs && tariffs.length > 0 && <div className="overflow-auto"><table className="w-full min-w-[33rem] text-left text-sm">
      <thead><tr className="bg-slate-100">{['Service', 'Code', 'Unit price', 'GST', 'Status', ...(canUpdate ? ['Action'] : [])].map(label =>
        <th scope="col" className="p-2" key={label}>{label}</th>)}</tr></thead>
      <tbody className="divide-y divide-slate-200">{tariffs.map(tariff => <tr key={tariff.id}>
        <td className="p-2">{tariff.service_name}</td><td className="p-2">{tariff.service_code}</td>
        <td className="p-2 tabular-nums">{money(tariff.unit_price)}</td><td className="p-2">{tariff.gst_percentage}%</td>
        <td className="p-2">{tariff.is_active ? 'Active' : 'Inactive'}</td>
        {canUpdate && <td className="p-2"><button type="button" className="clinical-button" disabled={busy} onClick={() => setSelected(tariff)}>Edit</button></td>}
      </tr>)}</tbody>
    </table></div>}
    {canUpdate && <form onSubmit={save} key={selected?.id || 'new-tariff'}
      className="grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2 lg:grid-cols-3">
      <h3 className="font-semibold sm:col-span-2 lg:col-span-3">{selected ? 'Edit tariff' : 'Add tariff'}</h3>
      <Field label="Service code"><input className={inputClass} name="code" required maxLength={100}
        defaultValue={selected?.service_code} readOnly={Boolean(selected)} /></Field>
      <Field label="Service name"><input className={inputClass} name="name" required maxLength={200} defaultValue={selected?.service_name} /></Field>
      <Field label="Category"><select className={inputClass} name="category" defaultValue={selected?.category}><Options values={categories} /></select></Field>
      <Field label="Unit price"><input className={inputClass} name="amount" type="number" min="0" step="0.01" required defaultValue={selected?.unit_price} /></Field>
      <Field label="GST (%)"><input className={inputClass} name="gst" type="number" min="0" max="100" step="0.01" required defaultValue={selected?.gst_percentage ?? 0} /></Field>
      <Field label="HSN / SAC (optional)"><input className={inputClass} name="hsn" pattern="[0-9]+" maxLength={20} defaultValue={selected?.hsn_sac_code ?? ''} /></Field>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="active" defaultChecked={selected?.is_active ?? true} /> Active</label>
      <button type="submit" className={primary} disabled={busy}>Save tariff</button>
      {selected && <button type="button" className="clinical-button" disabled={busy} onClick={() => setSelected(null)}>Add another tariff</button>}
    </form>}
  </section>;
}
