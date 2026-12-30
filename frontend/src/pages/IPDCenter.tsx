import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { BedDouble, ChevronDown, ChevronUp, RefreshCw } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { ipdApi } from '../api';
import { ClinicalStatus, ClearSelection, EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { cardFocusState, FocusCard, useFocusGroup, useSelectionEscape } from '../components/ui/FocusCard';
import { useAuth } from '../context/AuthContext';

type Bed = { id: string; bed_number: string; ward: string; floor: number; bed_type: string; status: string; admission_id: string | null; daily_charge: number; nursing_daily?: number|null; started_at?: string; admission_date?:string; stay_bed?:number; stay_nursing?:number };
type Entry = { id: string; name: string; price: number; registration_number: string; department: string; full_name: string };
type Bill = {
  id:string;
  settlement:{ready:boolean;steps:string[];due:number;direct:number;applied:number;deposits:number;returned:number;received:number};
  payments:{document_number:string;at_time:string;kind:string;amount:number;method:string;payer:string}[];
  shares_locked:boolean;
  advance_balance: number;
  movements: {receipt_number:string;kind:string;amount:number;recorded_at:string;document_number:string;method:string}[];
  advances: {available:number;receipt_number:string;received_at:string;amount:number;method:string;depositor:string}[];
  estimated_at: string; admission_date: string; last_transfer_at: string | null;
  stays: {
    ward: string; bed_number: string; started_at: string; ended_at: string | null;
    bed_daily: number; nursing_daily: number;
    lines: { code: string; base: number; gst: number; included: boolean; total: number }[];
  }[];
  bill_number: string; total_amount: number; estimated_unposted_stay: number; billing_stopped_at: string | null;
  items: { id: string; description: string; total: number; ipd_charge_code: string; is_package_included: boolean; ipd_unpriced: boolean }[];
  payers: { payer: string; share_bps: number; paid: number; allocated: number; balance_due:number }[];
};
type Info = Record<string, string | number | null>;
type Identity = { id: string; full_name: string; registration_number: string };
type Template = { id: string | null; specialty: string; sections: string[] };
type Draft = {
  notes?: { assessment?: string; subjective?: string; objective?: string; plan?: string; icd_codes?: string[] }[];
  labs?: Info[]; radiology?: Info[]; medication?: Info[];
  summary_payload?: { specialty: string; sections: Record<string,string> };
};
type Field = { key: string; label: string; choices?: [string,string][]; type?: string; optional?: boolean; initial?: string };
type Values = Record<string,string>;

const button = 'clinical-button';
const primary = 'clinical-primary';
const input = 'clinical-field';
const human = (value: string) => value.toLowerCase().replace(/_/g,' ').replace(/^./,c=>c.toUpperCase());
const money = (amount: number) => new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'}).format(amount);
const dateIST = (date:string) => new Date(date).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})+' IST';
function elapsed(start: string, end: string) {
  const minutes = Math.max(0, Math.floor((Date.parse(end) - Date.parse(start)) / 60000));
  return minutes < 1 ? 'Under 1 min' : [Math.floor(minutes / 1440) + 'd',
    Math.floor(minutes / 60) % 24 + 'h', minutes % 60 + 'm'].filter(v => !v.startsWith('0')).join(' ');
}

function due(bill: Bill) {
  return bill.payers.reduce((sum,p)=>sum+Number(p.balance_due),0);
}

function FinancialSummary({bill}: {bill: Bill}) {
  const estimate = Number(bill.estimated_unposted_stay);
  const received = bill.payers.reduce((sum,p)=>sum+Number(p.paid),0);
  return <>
    <div className="grid gap-3 tabular-nums sm:grid-cols-2 xl:grid-cols-4">
      {([['Posted charges',bill.total_amount],['Unposted estimate',estimate],['Net received',received],
        ['Outstanding before advances',due(bill)+estimate]] as const).map(([label,value],index)=>
        <div key={label} className={'rounded-xl p-4 '+(index===3?'bg-sky-900 text-white':'bg-slate-50 text-slate-900')}>
          <p className="text-sm">{label}</p><strong className="text-xl">{money(value)}</strong>
        </div>)}
    </div>
    <p className="font-semibold">Due now {money(due(bill))} · Projected charges {money(Number(bill.total_amount)+estimate)}</p>
    <p className="text-sm text-slate-600">{bill.billing_stopped_at ? 'Billing closed '+dateIST(bill.billing_stopped_at) :
      'Refresh to update the estimate. Charges post at transfer or billing closure.'}</p>
  </>;
}

function Review({title,caption,children,onClose,onAccept,disabled}: {
  disabled?:boolean;title:string;caption:string;children:ReactNode;onClose:()=>void;onAccept:()=>void
}) {
  const modal=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const el=modal.current!;el.showModal();return ()=>el.close()},[]);
  return <dialog ref={modal} aria-label={title} onCancel={onClose}
    className="m-auto w-[min(92vw,30rem)] rounded-2xl p-6 text-slate-900 shadow-xl backdrop:bg-slate-950/50">
    <h3 className="mb-4 text-xl font-semibold">{title}</h3>
    <div className="space-y-2 rounded-xl bg-sky-50 p-4 text-sm">{children}</div>
    <div className="mt-5 flex flex-wrap justify-end gap-2">
      <button className={button} onClick={onClose}>Cancel</button>
      <button className={primary} disabled={disabled} onClick={onAccept}>{caption}</button>
    </div>
  </dialog>;
}

function Advances({bill,path,patient,busy,collect,move,admin}: {
  admin:boolean;
  move:(number:string,data:object)=>Promise<boolean|undefined>;
  bill: Bill; path: string; patient: Identity; busy: boolean;
  collect: (data: object) => Promise<boolean | undefined>;
}) {
  const [method,setMethod] = useState('CASH');
  const [error,setError] = useState('');
  const [change,setChange]=useState<{number:string;kind:string;limit:number;method:string}|null>(null);
  const [value,setValue]=useState('');
  const [reason,setReason]=useState('');
  const [returned,setReturned]=useState(false);
  const [override,setOverride]=useState(false);
  const [why,setWhy]=useState('');
  const selfDue=Number(bill.payers.find(p=>p.payer==='SELF_PAY')?.balance_due ?? 0);
  const start=(row:Bill['advances'][number],kind:string)=>{
    const limit=kind==='REFUND'?Number(row.available):Math.min(selfDue,Number(row.available));
    setReturned(false);setOverride(false);setWhy('');
    setChange({number:row.receipt_number,kind,limit,method:row.method});
    setValue(kind==='APPLY'?limit.toFixed(2):'');setReason('');setError('');
  };
  async function processChange(){
    if(!change || busy) return;
    const key='movement:'+patient.id+':'+change.number+':'+change.kind;
    const request_id=sessionStorage.getItem(key)||crypto.randomUUID();
    sessionStorage.setItem(key,request_id);
    const ok=await move(change.number,{kind:change.kind,amount:value,request_id,reason:reason.trim()||null,
      ...(change.kind==='REFUND'?{funds_returned:returned,...(risk?{override,justification:why.trim()}:{})}:{})});
    if(ok) sessionStorage.removeItem(key);
    else setError('Review the ledger before retrying this transaction.');
    setChange(null);
  }
  const [who,setWho]=useState('');
  const [amount,setAmount]=useState('');
  const [review,setReview]=useState<Values|null>(null);
  const entry=useRef<HTMLFormElement>(null);
  const pendingKey = 'ipd-advance:'+patient.id;
  const request = useRef('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries(new FormData(form)) as Values;
    if (!data.mobile) delete (data as Partial<Values>).mobile;
    setReview(data);
  }
  async function accept(data:Values) {
    setReview(null);
    setError('');
    request.current ||= sessionStorage.getItem(pendingKey) || crypto.randomUUID();
    sessionStorage.setItem(pendingKey,request.current);
    if (await collect({...data,request_id:request.current})) {
      sessionStorage.removeItem(pendingKey);
      request.current = '';
      entry.current?.reset();
      entry.current?.closest('details')?.removeAttribute('open');
      setAmount('');setWho('');
      setMethod('CASH');

    } else {
      setError('Check the latest receipt history before retrying. Retry the same transaction without changing its details.');
    }
  }
  const credit = Number(bill.advance_balance);
  const net = due(bill)+Number(bill.estimated_unposted_stay)-credit;
  const excess=Math.max(0,Math.round(-net*100)/100);
  const requested=Number(value)||0;
  const risk=change?.kind==='REFUND' && !bill.billing_stopped_at &&
    (requested>excess || requested===change.limit || bill.items.some(i=>i.ipd_unpriced));
  const blocked=!!bill.billing_stopped_at && requested>excess;
  const projected=net-Number(amount);
  const preview=<p className="rounded-lg bg-emerald-50 p-3 font-semibold text-emerald-900 sm:col-span-2">
    Deposit {money(Number(amount))} / Estimated {projected<0?'credit':'payable'} after deposit {money(Math.abs(projected))}
  </p>;
  return <section className="space-y-3 rounded-xl border border-sky-200 bg-sky-50/50 p-4">
    <div className="flex flex-wrap justify-between gap-3 tabular-nums">
      <h4 className="font-semibold">Unapplied advances {money(credit)}</h4>
      <span className={net<0?'rounded-lg bg-emerald-100 px-3 py-1 text-emerald-900':''}>{net<0?'Estimated excess credit':'Estimated net after advances'} <strong>{money(Math.abs(net))}</strong></span>
    </div>
    <p className="text-sm">Only applied credit reduces posted self-pay dues. Refunds return held funds using the original method.</p>
    {credit>0 && !selfDue && <p className="text-sm">Apply credit becomes available when there are posted self-pay dues.</p>}
    {!!bill.advances.length && <details open><summary className="cursor-pointer font-semibold">Advance history ({bill.advances.length})</summary>
    {bill.advances.map(row=><div key={row.receipt_number} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-white p-3 text-sm">
      <div><strong>{row.receipt_number}</strong><p>{dateIST(row.received_at)} · {human(row.depositor)} · {row.method}</p></div>
      <div>Deposited {money(row.amount)}<br/><strong>Available {money(row.available)}</strong></div>
      {Number(row.available)>0 && <div className="flex flex-wrap gap-2">
        <button className={button} disabled={busy || selfDue<=0} onClick={()=>start(row,'APPLY')}>Apply credit</button>
        {admin && <button className={button} disabled={busy} onClick={()=>start(row,'REFUND')}>Record refund</button>}
      </div>}
      <button className={button} onClick={()=>void ipdApi.advanceReceipt(path,row.receipt_number).catch(()=>setError('Receipt download failed. Retry the download only.'))}>Advance receipt PDF</button>
    </div>)}
    {bill.movements?.map(m=><div key={m.document_number} className="flex flex-wrap justify-between gap-2 border-t py-3 text-sm">
      <div><strong>{m.kind==='APPLY'?'Applied':'Refunded'} {money(m.amount)} / {m.document_number}</strong>
        <p>{dateIST(m.recorded_at)} / {m.receipt_number} / {m.method}</p></div>
      {m.kind==='REFUND' && <button className={button} onClick={()=>void ipdApi.advanceReceipt(path,m.document_number,'returns').catch(()=>setError('Refund PDF unavailable.'))}>Refund PDF</button>}
    </div>)}
    </details>}
    {change && <Review title={change.kind==='APPLY'?'Apply credit to self pay':'Record advance refund'}
      caption={change.kind==='APPLY'?'Confirm application':'Confirm refund recorded'} onClose={()=>setChange(null)}
      disabled={busy || !/^\d+(?:\.\d{1,2})?$/.test(value) || Number(value)<=0 || Number(value)>change.limit || (change.kind==='REFUND' && (!returned || blocked || reason.trim().length<3 || (risk && (!override || why.trim().length<8))))}
      onAccept={()=>void processChange()}>
      <strong>{patient.full_name} / {patient.registration_number}</strong>
      <p>{change.number} / Maximum {money(change.limit)}</p>
      {change.kind==='REFUND' && <>
        <p>Held across receipts <strong>{money(credit)}</strong> / Outstanding {money(credit+net)}</p>
        <p className="font-semibold text-emerald-900">Estimated excess credit {money(excess)}</p>
        {excess>0 && <button className={button} onClick={()=>{setReturned(false);setValue(Math.min(change.limit,excess).toFixed(2))}}>Use excess up to {money(Math.min(excess,change.limit))}</button>}
      </>}
      <label className="block space-y-1">Amount (INR)<input className={input} inputMode="decimal" value={value} onChange={e=>{setValue(e.target.value);setReturned(false);setOverride(false)}}/></label>
      {change.kind==='REFUND'?<>
        <label className="block pt-2">Refund reason<input className={input} maxLength={200} value={reason} onChange={e=>setReason(e.target.value)}/></label>
        {requested>change.limit?<p role="alert">Exceeds this receipt balance.</p>:<p>Remaining advance {money(credit-requested)}</p>}
        {blocked && <p role="alert">Posted dues must stay covered. Apply credit first.</p>}
        {risk && <div className="space-y-2 rounded-lg bg-amber-100 p-3 text-amber-950">
          <p>This would exhaust this receipt, exceed estimated credit or leave unpriced items. Estimated shortfall {money(Math.max(0,net+requested))}.</p>
          <label className="block"><input type="checkbox" checked={override} onChange={e=>setOverride(e.target.checked)}/> Authorize admin override</label>
          <label className="block">Override justification (8+ characters)<input className={input} value={why} maxLength={300} onChange={e=>setWhy(e.target.value)}/></label>
        </div>}
        <label className="block pt-2"><input type="checkbox" checked={returned} onChange={e=>setReturned(e.target.checked)}/> I confirm {money(requested)} was returned via {change.method}.</label>
        <p>No bank transfer will be initiated.</p></>:
        <p>This reduces posted dues without collecting new funds.</p>}
    </Review>}
    {!bill.billing_stopped_at && <details>
      <summary className="cursor-pointer font-semibold text-sky-900">Collect advance</summary>
      <p className="my-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-950">{window.location.hostname === 'hmsplatform-rho.vercel.app'
        ? 'Record only funds already received. Apply or return remaining credit before discharge.'
        : 'Pilot testing only. Use synthetic funds. Reconcile all credit before discharge.'}</p>
      <form ref={entry} className="grid gap-3 text-sm sm:grid-cols-2" onSubmit={submit}>
        <label>Deposit amount (INR)<input className={input} name="amount" value={amount} onChange={e=>setAmount(e.target.value)} type="number" min="0.01" max="99999999.99" step="0.01" required/></label>
        <label>Deposited by<select className={input} name="depositor" required value={who} onChange={e=>setWho(e.target.value)}>
          <option value="">Choose</option><option value="RELATIVE">Relative</option><option value="PATIENT">Patient</option><option value="OTHER">Other</option>
        </select></label>
        {who && who!=='PATIENT' && <>
          <label>Depositor name<input className={input} name="depositor_name" required minLength={2} maxLength={60}/></label>
          <label>Relationship<input className={input} name="relationship" required minLength={2} maxLength={40}/></label>
          <label>Mobile (optional, last four digits retained)<input className={input} name="mobile" inputMode="numeric" pattern="[6-9][0-9]{9}"/></label>
        </>}
        <label>Deposit method<select className={input} name="method" value={method} onChange={e=>setMethod(e.target.value)}>
          {['CASH','UPI','CARD','NEFT'].map(v=><option key={v}>{v}</option>)}
        </select></label>
        {method!=='CASH' && <label>Transaction reference<input className={input} name="reference" required minLength={4} maxLength={64}/></label>}
        <div className="sm:col-span-2"><button className={primary} disabled={busy}>Review advance</button></div>
        {Number(amount)>0 && preview}
      </form>
    </details>}
    {error && <p role="alert" className="text-red-800">{error}</p>}
    {review && <Review title="Confirm advance deposit" caption={'Confirm '+money(Number(amount))+' deposit'}
      onClose={()=>setReview(null)} onAccept={()=>void accept(review)}>
      <strong>{patient.full_name} / {patient.registration_number}</strong>
      <p>{bill.stays[bill.stays.length-1]?.ward} / {bill.stays[bill.stays.length-1]?.bed_number}</p>
      <p>From {review.depositor_name || patient.full_name} ({review.relationship || human(who)}) via {method}</p>
      <p>Available before deposit {money(credit)}</p>
      {preview}
      <p>Confirm funds received. This deposit does not pay an invoice.</p>
    </Review>}
  </section>;
}

function StayHistory({bill}: {bill: Bill}) {
  if (!bill.stays?.length) return null;
  return <section className="space-y-3 rounded-xl border border-slate-200 p-4 text-sm tabular-nums">
    <div className="flex flex-wrap justify-between gap-2">
      <h3 className="font-semibold">Bed stay history</h3>
      <span>As of {dateIST(bill.estimated_at)}</span>
    </div>
    <p>Admitted {dateIST(bill.admission_date)} ({elapsed(bill.admission_date,bill.estimated_at)}) ·
      {bill.last_transfer_at ? ' Last transfer ' + dateIST(bill.last_transfer_at) : ' No transfers'}</p>
    {bill.stays.slice().reverse().map(stay =>
      <details key={stay.started_at} open={!stay.ended_at} className="rounded-lg border-l-4 border-sky-200 bg-slate-50 p-3">
        <summary className="cursor-pointer">
          {!stay.ended_at && <span className="mr-2 rounded-full bg-emerald-100 px-2 py-1 text-xs font-semibold text-emerald-900">Current stay</span>}
          <strong>{stay.ward} · {stay.bed_number}</strong> · {stay.ended_at ? 'Posted' : 'Unposted estimate'}
          {' '}{stay.lines.length ? money(stay.lines.reduce((n,l) => n + Number(l.total),0)) : 'Breakdown unavailable'}
          <span className="block text-xs text-slate-600">{dateIST(stay.started_at)} to {stay.ended_at ? dateIST(stay.ended_at) : 'now'}
            {' ' }({elapsed(stay.started_at,stay.ended_at ?? bill.estimated_at)})</span>
        </summary>
        <p className="mt-2 font-semibold">Combined rate {money(Number(stay.bed_daily)+Number(stay.nursing_daily))}/day before GST and package coverage</p>
        {stay.lines.map(line => {
          const bed = line.code === 'BED_CHARGE';
          const rate = bed ? stay.bed_daily : stay.nursing_daily;
          return <div key={line.code} className="mt-2 flex flex-wrap justify-between gap-2 border-t pt-2">
            <div>{bed ? 'Bed' : 'Nursing'} · {money(rate)}/day · {money(Number(rate)/24)}/hr
              <p className="text-xs text-slate-600">Prorated {money(line.base)} · GST {money(line.gst)}
                {line.included && <span className="text-emerald-800"> · Package covers {money(line.base)}</span>}</p>
            </div>
            <strong>{money(line.total)}</strong>
          </div>;
        })}
      </details>)}
  </section>;
}

function BedRates({bed, destination=false}:{bed:Bed; destination?:boolean}) {
  const active = !!bed.started_at && !destination;
  const daily = active ? bed.stay_bed : bed.daily_charge;
  const nursing = active ? bed.stay_nursing : bed.nursing_daily;
  const rate = (v?:number|null) => v == null ? 'Not configured' : money(v)+'/day · '+money(Number(v)/24)+'/hr';
  return <div className="rounded-xl bg-sky-50 p-3 text-sm tabular-nums text-sky-950">
    <strong>{destination?'Destination':active?'Current stay':'Configured rates'} · {bed.ward} · {bed.bed_number}</strong>
    <p>Bed {rate(daily)}</p><p>Nursing {rate(nursing)}</p>
    {daily!=null && nursing!=null && <p>Total {money(Number(daily)+Number(nursing))}/day</p>}
    {active && bed.admission_date && <p>Admitted {dateIST(bed.admission_date)}</p>}
    {active && bed.started_at && <p>Stay since {dateIST(bed.started_at)}</p>}
  </div>;
}
const options = (items: string[]): [string,string][] => items.map(v=>[v,human(v)]);
const payers = ['SELF_PAY','INSURANCE_TPA','CORPORATE'];
const showTime = (value: string | number | null) => value ? new Date(value).toLocaleString() : '—';

function Panel({title,children}: {title: string; children: ReactNode}) {
  return <section className="clinical-surface min-w-0 space-y-4 p-4 sm:p-5"><h3 className="border-b border-slate-100 pb-3 text-base font-semibold text-slate-900">{title}</h3>{children}</section>;
}
function Form({fields,caption,busy,onSubmit}: {fields: Field[]; caption: string; busy: boolean; onSubmit: (data: Values) => void}) {
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    onSubmit(Object.fromEntries(new FormData(e.currentTarget)) as Values);
  }
  return <form onSubmit={submit} className="grid min-w-0 gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2">
    {fields.map(f=><label key={f.key} className="text-sm font-medium">{f.label}
      {f.choices ? <select className={input} name={f.key} required={!f.optional} defaultValue={f.initial ?? ''}>
        <option value="">{f.optional ? 'None' : 'Choose'}</option>{f.choices.map(([id,name])=><option key={id} value={id}>{name}</option>)}
      </select> : <input className={input} name={f.key} type={f.type ?? 'text'} step={f.type==='number' ? 'any' : undefined} required={!f.optional} defaultValue={f.initial}/>}
    </label>)}
    <div className="sm:col-span-2"><button className={primary} disabled={busy}>{caption}</button></div>
  </form>;
}
function message(err: unknown) {
  const detail=(err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  return typeof detail==='string' ? detail : 'Request failed. Check the entered values and try again.';
}

import { VitalsQueue } from './NursingVitals';

export function IPDCenter() {
  const { user } = useAuth();
  const [query] = useSearchParams();
  const requestedEncounter = query.get("encounter");
  const requestedPatient = query.get("patient");
  const role = user?.role ?? '';
  const admin = ['HOSPITAL_ADMIN','SUPER_ADMIN'].includes(role);
  const doctor = role==='DOCTOR';
  const nurse = role==='NURSE';
  const finance = admin || role==='BILLING_CLERK';
  const billing = admin || role==='BILLING_CLERK';
  const supply = nurse || role==='LAB_TECHNICIAN' || role==='SUPER_ADMIN';
  const clinical = admin || doctor || nurse;
  const intake = admin || doctor || role==='FRONT_DESK';
  const transfer = admin || doctor || nurse;
  const manageBed = admin || nurse || role==='FRONT_DESK';
  const [closing,setClosing]=useState('');
  const [tab,setTab] = useState('Census');
  const [beds,setBeds] = useState<Bed[]>([]);
  const [inventoryReady,setInventoryReady] = useState(false);
  const [drawerOpen,setDrawerOpen] = useState(true);
  const wardFocus = useFocusGroup();
  const packageFocus = useFocusGroup();
  const doseFocus = useFocusGroup();
  const surgeryFocus = useFocusGroup();
  const [selected,setSelected] = useState<Bed | null>(null);
  const [target,setTarget] = useState('');
  const [reason,setReason] = useState('');
  const [filter,setFilter] = useState({ward:'',floor:'',bed_type:''});
  const [candidates,setCandidates] = useState<Entry[]>([]);
  const [packages,setPackages] = useState<Entry[]>([]);
  const [clinicians,setClinicians] = useState<Entry[]>([]);
  const [bill,setBill] = useState<Bill | null>(null);
  const [preauth,setPreauth] = useState<Info | null>(null);
  const [coverage,setCoverage] = useState<{aid:string; policy:Info | null} | null>(null);
  const [alerts,setAlerts] = useState<Info[]>([]);
  const [doses,setDoses] = useState<Info[]>([]);
  const [medication,setMedication] = useState<Info[]>([]);
  const [surgery,setSurgery] = useState<Info[]>([]);
  const [vitals,setVitals] = useState<Info[]>([]);
  const [templates,setTemplates] = useState<Template[]>([]);
  const [draft,setDraft] = useState<Draft | null>(null);
  const [template,setTemplate] = useState<Template | null>(null);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [busy,setBusy] = useState(false);
  const [identity,setIdentity] = useState<Identity | null>(null);
  const refreshVersion = useRef(0);
  const mutationPending = useRef(false);
  const aid = selected?.admission_id;
  const patientInsurance = coverage?.aid === aid ? coverage?.policy : null;
  const verified = Boolean(aid) && identity?.id === aid;
  const path = '/admissions/'+aid;

  async function refresh() {
    const version = ++refreshVersion.current;
    const current = () => version === refreshVersion.current;
    const [updated,patient] = await Promise.all([
      ipdApi.read<Bed[]>('/beds'), aid ? ipdApi.read<Identity>(path) : Promise.resolve(null),
    ]);
    if (!current()) return;
    setBeds(updated);
    setInventoryReady(true);
    setIdentity(patient);
    if (selected) setSelected(updated.find(b=>aid && b.admission_id===aid) ?? updated.find(b=>b.id===selected.id) ?? null);
    if (intake && tab==='Census') {
      const [visits,catalog] = await Promise.all([
        ipdApi.read<Entry[]>('/admission-candidates', requestedPatient ? {patient_id:requestedPatient} : undefined),
        ipdApi.read<Entry[]>('/packages'),
      ]);
      if (current()) {setCandidates(visits);setPackages(catalog);}
    }
    if (tab==='Billing' && finance) {
      const feed = await ipdApi.read<Info[]>('/billing-alerts', aid ? {admission_id:aid} : undefined);
      if (!current()) return;
      setAlerts(feed);
      if (aid) {
        const [current,approval,coverage] = await Promise.all([
          ipdApi.read<Bill>(path+'/bill'),ipdApi.read<Info | null>(path+'/preauth'),
          billing ? ipdApi.read<Info | null>(path+'/patient-insurance') : Promise.resolve(null),
        ]);
        if (version === refreshVersion.current) {setBill(current);setPreauth(approval);setCoverage({aid,policy:coverage});}
      }
    }
    if (!aid || !clinical) return;
    if (tab==='Medication') {
      const [grid,items] = await Promise.all([ipdApi.read<Info[]>(path+'/emar'),ipdApi.read<Info[]>(path+'/prescription-items')]);
      if (current()) {setDoses(grid);setMedication(items);}
    }
    if (tab==='OT & ICU') {
      const [procedures,readings] = await Promise.all([ipdApi.read<Info[]>(path+'/ot'),ipdApi.read<Info[]>(path+'/icu')]);
      if (!current()) return;
      setSurgery(procedures);setVitals(readings);
      if (doctor) {
        const roster = await ipdApi.read<Entry[]>('/clinicians');
        if (current()) setClinicians(roster);
      }
    }
    if (tab==='Discharge') {
      const [choices,data] = await Promise.all([ipdApi.read<Template[]>('/discharge-templates'),ipdApi.read<Draft>(path+'/discharge')]);
      if (current()) {setTemplates(choices);setDraft(data);}
    }
  }

  useEffect(()=>{
    setAlerts([]);setBill(null);setPreauth(null);setDoses([]);setMedication([]);setSurgery([]);setVitals([]);setDraft(null);setTemplate(null);
    setError('');
    void refresh().catch(e=>setError(message(e)));
    const timer = window.setInterval(() => {
      if (tab === 'Census' && document.visibilityState === 'visible' && !mutationPending.current) {
        void refresh().catch(e=>setError(message(e)));
      }
    }, 20000);
    return () => { window.clearInterval(timer); refreshVersion.current++; };
  },[aid,tab,role]);

  async function act(method: 'post' | 'put', url: string, data: object | undefined, result: string) {
    if (mutationPending.current) return;
    mutationPending.current = true;
    const version = refreshVersion.current;
    setBusy(true);setError('');setNotice('');
    try {
      const saved=await ipdApi.write<{receipt_number?:string;document_number?:string}>(method,url,data);
      if (version === refreshVersion.current) {
        setNotice(saved?.receipt_number ? result+' '+saved.receipt_number+' / Download the PDF in advance history.' : result+' '+(saved?.document_number||''));
        try { await refresh(); }
        catch {
          if (url.includes('/advances')) setBill(null);
          setError('Saved. Refresh to see the latest ledger before continuing.');
        }
      }
      return true;
    }
    catch (e) { setError(message(e)); }
    finally { mutationPending.current = false; setBusy(false); }
  }
  const post=(url: string,data: object | undefined, result: string)=>void act('post',url,data,result);
  const put=(url: string,data: object, result: string)=>void act('put',url,data,result);
  function clearBed() {
    if (mutationPending.current) return;
    if (aid) refreshVersion.current++;
    setSelected(null);
    setIdentity(null);
    setTarget('');
    setReason('');
    setNotice('');
    packageFocus.clear();
  }
  useSelectionEscape(Boolean(selected) && !busy && !packageFocus.selected && !doseFocus.selected && !surgeryFocus.selected, clearBed);

  useEffect(() => {
    doseFocus.clear();
    surgeryFocus.clear();
  }, [aid,tab]);

  function choose(b: Bed) {
    if (b.admission_id !== aid) refreshVersion.current++;
    if (b.id !== selected?.id) packageFocus.clear();
    setSelected(b);
    setDrawerOpen(true);
    setTarget('');
    setReason('');
    setNotice('');
    wardFocus.clear();
  }
  const visible = beds.filter(b=>Object.entries(filter).every(([key,value])=>!value || String(b[key as keyof Bed])===value));
  const bedChoices: [string,string][] = beds.filter(b=>b.status==='AVAILABLE').map(b=>[b.id,b.ward+' · '+b.bed_number]);
  const tabs = [...(nurse?['OPD vitals']:[]),'Census',...(finance?['Billing']:[]),...(clinical?['Medication','OT & ICU','Discharge']:[])];

  return <div className="space-y-5 text-slate-900 tabular-nums">
    <header className="clinical-pagebar">
      <div className="flex min-w-0 items-start gap-3">
        <div className="rounded-xl bg-sky-100 p-3 text-sky-800"><BedDouble size={24} aria-hidden="true" /></div>
        <div className="min-w-0">
          <h1>{nurse ? 'Nursing Console' : 'IPD Command Center'}</h1>
          <p className="mt-1 text-sm text-slate-600">{tab==='OPD vitals' ? 'Outpatient assessment and doctor handover' : selected ? selected.ward+' · '+selected.bed_number : 'Select a bed to open its inpatient workflow.'}</p>
          {tab!=='OPD vitals' && aid && verified && identity && <p className="mt-2 text-sm font-semibold">{identity.full_name} <span className="ml-1 text-sky-800">{identity.registration_number.replace(/^(UHID[- ]?)+/i, 'UHID-')}</span></p>}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {selected && tab==='Census' && <a className={button+' xl:hidden'} href="#bed-inspector">View bed actions</a>}
        {selected && <ClearSelection onClick={clearBed} disabled={busy} />}
        <button className={button} disabled={busy} onClick={()=>void refresh().catch(e=>setError(message(e)))}><RefreshCw size={16} aria-hidden="true"/> Refresh</button>
      </div>
    </header>
    {nurse && tab!=='OPD vitals' && <section aria-label="Bedside tasks" className="grid gap-3 sm:grid-cols-3">
      {[
        ['Census','Beds & supplies','Select an occupied bed to log supplies or manage turnover.'],
        ['Medication','Medication rounds','Review due doses and record administration.'],
        ['OT & ICU','ICU observations','Review trends and enter bedside observations.'],
      ].map(([view,title,help]) => <button key={view} disabled={busy || (view!=='Census' && !verified)}
        className="rounded-xl border border-sky-200 bg-sky-50 p-4 text-left enabled:hover:border-sky-600 focus-visible:ring-2 disabled:bg-slate-50"
        onClick={()=>setTab(view)}>
        <strong className="block text-sky-900">{title}</strong>
        <span className="text-sm text-slate-600">{view!=='Census' && !verified ? 'Select an occupied bed first.' : help}</span>
      </button>)}
    </section>}
    <nav className="clinical-tabs" aria-label="Inpatient workflows">
      {tabs.map(t=><button key={t} aria-pressed={tab===t} disabled={busy} onClick={()=>setTab(t)}>{t}</button>)}
    </nav>
    {nurse && tab==='OPD vitals' && <VitalsQueue />}
    {error && <p role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-900">{error}</p>}
    {notice && <p role="status" className="rounded-lg bg-emerald-50 p-3 text-sm text-emerald-900">{notice}</p>}
    {tab==='Census' && <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.7fr)_minmax(19rem,1fr)]">
      <Panel title="Ward and floor map">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <StatusPill tone="positive">{beds.filter(b => b.status === 'AVAILABLE').length} available</StatusPill>
          <StatusPill tone="info">{beds.filter(b => b.status === 'OCCUPIED').length} occupied</StatusPill>
          <StatusPill tone="warning">{beds.filter(b => ['HOUSEKEEPING','CLEANING'].includes(b.status)).length} in turnover</StatusPill>
          {wardFocus.selected && <ClearSelection onClick={wardFocus.clear} />}
        </div>
        <div className="grid gap-2 sm:grid-cols-3">{(['ward','floor','bed_type'] as const).map(k=><label key={k} className="text-sm">{human(k)}
          <select className={input} value={filter[k]} onChange={e=>setFilter({...filter,[k]:e.target.value})}><option value="">All</option>
            {[...new Set(beds.map(b=>String(b[k])))].map(v=><option key={v}>{v}</option>)}</select>
        </label>)}</div>
        {!inventoryReady && !error && <Skeleton label="Loading ward map" rows={4} />}
        {inventoryReady && !visible.length && <EmptyState title="No beds in this view">Choose a different ward, floor, or bed type.</EmptyState>}
        {[...new Set(visible.map(b=>b.ward))].map(ward => {
          const wardBeds = visible.filter(b=>b.ward===ward);
          return <section key={ward} {...cardFocusState(wardFocus.selected,ward)} className="focus-surface space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
            <h4>
              <FocusCard itemId={ward} selectedId={wardFocus.selected} visual="trigger" onSelect={wardFocus.toggle}
                className="flex w-full items-center justify-between gap-3 rounded-lg px-2 text-sm font-semibold">
                <span>{ward}</span><span className="text-xs font-medium text-slate-600">Floor {wardBeds[0].floor} · {wardBeds.length} beds</span>
              </FocusCard>
            </h4>
            <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
              {wardBeds.map(b => <FocusCard key={b.id} itemId={b.id} selectedId={selected?.id ?? null}
                onSelect={()=>selected?.id===b.id ? clearBed() : choose(b)}
                className="min-h-24 space-y-2 rounded-xl border border-slate-200 bg-white p-3 shadow-sm"
                draggable={!busy && transfer && !!b.admission_id}
                onDragStart={e=>e.dataTransfer.setData('text/plain',b.id)}
                onDragOver={e=>{if(transfer && b.status==='AVAILABLE')e.preventDefault();}}
                onDrop={e=>{
                  e.preventDefault();
                  const source=beds.find(bed=>bed.id===e.dataTransfer.getData('text/plain'));
                  if(!busy && transfer && source?.admission_id && b.status==='AVAILABLE'){choose(source);setTarget(b.id);}
                }}
                disabled={busy}>
                <span className="block text-base font-bold">{b.bed_number}</span>
                <ClinicalStatus value={b.status} />
                <span className="block text-xs text-slate-600">{human(b.bed_type)}</span>
              </FocusCard>)}
            </div>
          </section>;
        })}
      </Panel>
      <aside id="bed-inspector" className="clinical-surface min-w-0 scroll-mt-20 xl:sticky xl:top-20" aria-label="Bed inspection">
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 p-4">
          <div><h3 className="font-semibold">Bed inspector</h3>{selected && <p className="text-sm font-medium text-slate-700">{selected.bed_number} · {selected.ward}</p>}</div>
          {selected && <button type="button" className={button} aria-expanded={drawerOpen} aria-controls="ipd-inspection-panel" onClick={()=>setDrawerOpen(open=>!open)}>
            {drawerOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />} {drawerOpen ? 'Collapse' : 'Expand'}
          </button>}
        </div>
        <div id="ipd-inspection-panel" hidden={Boolean(selected) && !drawerOpen} className="space-y-4 p-4 xl:max-h-[calc(100vh-9rem)] xl:overflow-y-auto">
        {!selected && <EmptyState title="Select a bed">Admission, transfer, and turnaround controls appear here.</EmptyState>}
        {selected && <><ClinicalStatus value={selected.status} /><BedRates bed={selected}/></>}
        {selected?.status==='AVAILABLE' && intake && <>
          {packages.length>0 && <section className="space-y-2" aria-label="Care package selection">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-sm font-semibold">Care package <span className="font-normal text-slate-600">(optional)</span></h4>
              {packageFocus.selected && <ClearSelection onClick={packageFocus.clear} disabled={busy} />}
            </div>
            {packages.map(p=><FocusCard key={p.id} itemId={p.id} selectedId={packageFocus.selected} onSelect={packageFocus.toggle} disabled={busy}
              className="flex w-full justify-between gap-2 rounded-lg border border-slate-200 bg-white p-3 text-sm">
              <span>{p.name}</span><strong>{money(p.price)}</strong>
            </FocusCard>)}
          </section>}
          {requestedPatient && candidates.length === 0 ? <div className="space-y-2 text-sm">
            <p>This patient has no active encounter eligible for admission.</p>
            <Link className={button} to={'/queue?patient='+encodeURIComponent(requestedPatient)+'&new=1'}>New OPD visit</Link>
          </div> : <Form key={requestedPatient || requestedEncounter || 'admit'} caption="Admit from encounter" busy={busy}
            fields={[{key:'encounter_id',label:'Active OPD or emergency encounter',initial:requestedEncounter ?? (requestedPatient && candidates.length === 1 ? candidates[0].id : undefined),choices:candidates.map(c=>[c.id,c.registration_number+' · '+c.department])}]}
            onSubmit={v=>post('/admissions',{...v,bed_id:selected.id,package_id:packageFocus.selected},'Admission opened.')}/>
          }
        </>}
        {aid && verified && transfer && <form className="space-y-2" onSubmit={e=>{e.preventDefault();post(path+'/transfers',{bed_id:target,reason},'Transfer recorded.');}}>
          <label className="block text-sm">Destination bed<select className={input} required value={target} onChange={e=>setTarget(e.target.value)}><option value="">Choose a bed</option>{bedChoices.map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
          {beds.filter(b=>b.id===target).map(b=><BedRates key={b.id} bed={b} destination />)}
          <label className="block text-sm">Transfer reason<input className={input} required value={reason} onChange={e=>setReason(e.target.value)}/></label>
          <button className={primary} disabled={busy}>Confirm transfer</button>
        </form>}
        {selected && manageBed && selected.status!=='OCCUPIED' && <div className="flex flex-wrap gap-2">
          {(selected.status==='HOUSEKEEPING'?['CLEANING']:selected.status==='CLEANING'?['COMPLETE']:['AVAILABLE','RESERVED','MAINTENANCE'].filter(s=>s!==selected.status)).map(s=>
            <button key={s} className={button} disabled={busy} onClick={()=>put('/beds/'+selected.id+'/status',{status:s},'Bed status updated.')}>{s==='CLEANING'?'Start cleaning':s==='COMPLETE'?'Mark clean':'Set '+human(s).toLowerCase()}</button>)}
        </div>}
        {billing && selected && <Form key={selected.id} caption="Save daily rates for future stays" busy={busy}
          fields={[{key:'bed_daily',label:'Bed per day (₹)',type:'number',initial:String(selected.daily_charge)},{key:'nursing_daily',label:'Nursing per day (₹)',type:'number',initial:String(selected.nursing_daily??'')}]}
          onSubmit={v=>put('/beds/'+selected.id+'/tariff',v,'Tariff saved for future bed stays.')}/>}
        {aid && verified && supply && <Form caption="Log supply usage" busy={busy} fields={[{key:'code',label:'Supply code'},{key:'quantity',label:'Quantity',type:'number'}]}
          onSubmit={v=>post(path+'/supplies',{...v,event_id:crypto.randomUUID()},'Supply usage recorded.')}/>}
        </div>
      </aside>
    </div>}
    {tab!=='Census' && tab!=='OPD vitals' && !aid && <EmptyState title="Select an occupied bed in Census">Verify the patient's name and UHID before using the bedside tools.</EmptyState>}
    {tab!=='Census' && aid && !verified && !error && <Skeleton label="Loading the admission" />}

{tab==='Billing' && <div className="space-y-4">
      {alerts.some(a=>!aid || a.admission_id===aid) && <Panel title={aid?"Pre-authorization alerts for this admission":"Hospital-wide pre-authorization alerts"}><ul className="space-y-2 text-sm">{alerts.filter(a=>!aid || a.admission_id===aid).map(a=><li key={String(a.preauth_id)+a.threshold} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3">
        <span>{a.ward} / {a.bed_number} {aid && identity?.registration_number}</span>
        <StatusPill tone={Number(a.threshold)>=100?'danger':'warning'}>{a.threshold===100?'Approved cap exceeded':a.threshold+'% of approved cap reached'}</StatusPill>
      </li>)}</ul></Panel>}
      {aid && verified && bill && <><Panel title="Running bill">
        <div className="space-y-2 rounded-xl bg-white py-2 xl:sticky xl:top-16 xl:z-10">
          <FinancialSummary bill={bill}/>
        </div>
        {bill.settlement && <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="font-semibold">Discharge settlement</h4>
            <StatusPill tone={bill.settlement.ready?'positive':'warning'}>{bill.settlement.ready?'Financially settled':'Interim statement'}</StatusPill>
          </div>
          <div className="grid gap-3 text-sm tabular-nums sm:grid-cols-3">
            {([['Direct payments, net',bill.settlement.direct],['Applied credit',bill.settlement.applied],
              ['Posted dues',bill.settlement.due],['Deposited',bill.settlement.deposits],
              ['Returned',bill.settlement.returned],['Still held',bill.advance_balance]] as const).map(([label,value])=>
                <div key={label}>{label}<strong className="block">{money(value)}</strong></div>)}
          </div>
          {bill.settlement.ready?<p className="text-sm text-emerald-900">Financial checks passed. The clinician must complete the discharge separately.</p>:
            <ol className="list-decimal space-y-1 pl-5 text-sm">{bill.settlement.steps.map(step=><li key={step}>{step}</li>)}</ol>}
          <div className="flex flex-wrap gap-2">
        {billing && !bill.billing_stopped_at && <>
          <button className={button} disabled={busy} onClick={()=>setClosing(aid)}>{Number(bill.advance_balance)>0?'Post final stay charges':'Close billing for discharge'}</button>
          {closing===aid && <Review title="Review billing closure" caption={Number(bill.advance_balance)>0?'Stop accrual and post charges':'Close billing'} onClose={()=>setClosing('')}
            onAccept={()=>{setClosing('');post(path+(Number(bill.advance_balance)>0?'/post-final-stay':'/settlement'),undefined,'Stay charges posted. Reconcile balances and advances before discharge.')}}>
            <strong>{identity?.full_name} / {identity?.registration_number}</strong>
            <p>Projected charges {money(Number(bill.total_amount)+Number(bill.estimated_unposted_stay))}</p>
            <p>Estimated outstanding {money(due(bill)+Number(bill.estimated_unposted_stay))}</p>
            <p>This stops accrual and posts final charges. Resolve all credits and dues before discharge.</p>
          </Review>}
        </>}
        {billing && bill.billing_stopped_at && <button className={button} disabled={busy} onClick={()=>post(path+'/reopen',undefined,'Billing reopened and stay accrual resumed.')}>Reopen inpatient billing</button>}
          <button className={button} onClick={()=>void ipdApi.statement(bill.id).catch(()=>setError('Statement unavailable. Refresh and retry.'))}>IPD statement PDF</button>
          </div>
          {bill.payments.length>0 && <details><summary className="cursor-pointer font-semibold">Invoice transactions ({bill.payments.length})</summary>
            {bill.payments.slice().reverse().map(p=><div className="flex flex-wrap justify-between gap-2 border-t py-2 text-sm" key={p.document_number}>
              <span>{dateIST(p.at_time)} / {p.document_number} / {human(p.payer)}</span>
              <strong>{p.method==='ADVANCE'?'Applied credit':human(p.kind)+' / '+p.method} {money(p.amount)}</strong>
            </div>)}
          </details>}
        </section>}
        {billing && identity && bill.advances && <Advances key={aid} bill={bill} patient={identity} path={path} busy={busy}
          admin={admin} move={(number,data)=>act('post',path+'/advances/'+number+'/movements',data,'Ledger updated.')}
          collect={data=>act('post',path+'/advances',data,'Advance recorded.')}/>}
        <StayHistory bill={bill}/>
        <h4 className="font-semibold">Posted charges and payer balances</h4>
        <p className="text-sm text-slate-600">{bill.bill_number.startsWith('Legacy-')?'Earlier invoice / '+dateIST(bill.admission_date):bill.bill_number}</p>
        <div className="overflow-x-auto"><table className="clinical-table">
          <thead><tr><th className="px-3 py-2.5">Charge</th><th className="px-3 py-2.5 text-right">Amount</th></tr></thead>
          <tbody>{bill.items.map(i=><tr key={i.id}>
            <td className="px-3 py-3"><span className="font-medium">{i.description}</span></td>
            <td className="px-3 py-3 text-right">{i.ipd_unpriced?<StatusPill tone="warning">Tariff required</StatusPill>:i.is_package_included?<StatusPill tone="positive">Included in package</StatusPill>:money(i.total)}</td>
          </tr>)}</tbody>
        </table></div>
        <div className="grid gap-2 sm:grid-cols-3">{bill.payers.map(p=><div key={p.payer} className="rounded-xl border border-slate-200 p-3 text-sm">
          <h4 className="mb-2 font-semibold">{human(p.payer)}</h4>
          <p className="flex justify-between gap-2">Allocated <strong>{money(p.allocated)}</strong></p>
          <p className="flex justify-between gap-2">Due <strong>{money(p.balance_due)}</strong></p>
          <p className="flex justify-between gap-2">Received <strong>{money(p.paid)}</strong></p>
        </div>)}</div>
        {bill.shares_locked && <p className="text-sm text-slate-600">Payer shares locked after payment.</p>}
        {billing && !bill.shares_locked && <details><summary>Set payer percentages</summary>
          <Form caption="Save payer shares" busy={busy} fields={payers.map(p=>({key:p,label:human(p)+' %',type:'number',initial:String((bill.payers.find(x=>x.payer===p)?.share_bps??0)/100)}))}
            onSubmit={v=>put(path+'/payer-splits',{shares:Object.fromEntries(Object.entries(v).map(([p,value])=>[p,Math.round(Number(value)*100)]))},'Payer shares saved.')}/>
        </details>}
        {!doctor && due(bill)===0 && <p className="text-sm text-slate-600">No posted balance to collect.</p>}
        {!doctor && due(bill)>0 && <details><summary>Record payment</summary>
          <Form caption="Record payer payment" busy={busy} fields={[{key:'payer',label:'Payer',choices:options(bill.payers.filter(p=>p.share_bps>0).map(p=>p.payer))},{key:'amount',label:'Received (₹)',type:'number'},{key:'payment_method',label:'Method',choices:options(['CASH','UPI','CARD','NEFT','INSURANCE','CHEQUE'])}]}
            onSubmit={v=>post(path+'/payments',{...v,payment_id:crypto.randomUUID()},'Payment recorded.')}/>
        </details>}
      </Panel>
      <details key={aid} className="rounded-xl border bg-white p-4">
        <summary className="cursor-pointer font-semibold">Insurance and TPA pre-authorization {preauth ? ' / '+human(String(preauth.status)) : '/ None on file'}</summary>
        <div className="mt-4 space-y-4">
        {preauth ? <PreauthMeter preauth={preauth} /> : <EmptyState title="No pre-authorization on file" />}
        {billing && patientInsurance && !preauth && <p className="text-sm text-slate-700">Patient policy on file. Confirm eligibility and the approved amount separately.</p>}
        {billing && <Form key={aid+':'+Boolean(patientInsurance)+':'+Boolean(preauth)} caption="Save pre-authorization" busy={busy} fields={[
          {key:'insurer_name',label:'Insurer',initial:String(preauth?.insurer_name ?? patientInsurance?.insurer_name ?? '')},
          {key:'tpa_name',label:'TPA',optional:true,initial:String(preauth?.tpa_name ?? patientInsurance?.tpa_name ?? '')},
          {key:'policy_number',label:'Policy number',initial:preauth ? undefined : String(patientInsurance?.policy_number ?? '')},
          {key:'preauth_reference_id',label:'Reference',optional:true},{key:'approved_amount',label:'Approved amount (₹)',type:'number'},
          {key:'status',label:'Status',choices:options(['SUBMITTED','APPROVED','DENIED','CLOSED'])}]}
          onSubmit={v=>put(path+'/preauth',{...v,tpa_name:v.tpa_name||null,preauth_reference_id:v.preauth_reference_id||null},'Pre-authorization saved.')}/>}
        </div>
      </details></>}
      {billing && <details className="rounded-xl border bg-white p-4"><summary className="font-semibold">Billing configuration</summary>
        <details><summary>Define charge tariff</summary><Form caption="Save tariff" busy={busy} fields={[{key:'code',label:'Charge code (for example SUPPLY:SYRINGE)'},{key:'price',label:'Price (₹)',type:'number'}]} onSubmit={v=>put('/charge-tariffs',v,'Tariff saved.')}/></details>
        <details><summary>Create a care package</summary><Form caption="Create package" busy={busy} fields={[{key:'name',label:'Package name'},{key:'price',label:'Price (₹)',type:'number'},{key:'codes',label:'Included charge codes, comma-separated',optional:true}]}
          onSubmit={v=>post('/packages',{name:v.name,price:v.price,inclusion_codes:v.codes.split(',').map(s=>s.trim()).filter(Boolean)},'Care package created.')}/></details>
      </details>}
    </div>}
    {tab==='Medication' && aid && verified && <Panel title="Medication administration record">
      {!doses.length && <p className="text-sm text-slate-600">No doses have been scheduled.</p>}
      {doseFocus.selected && <ClearSelection onClick={doseFocus.clear} />}
      <div className="grid gap-3 lg:grid-cols-2">{doses.map(d=>{
        const id=String(d.id);
        return <article key={id} {...cardFocusState(doseFocus.selected,id)} className="focus-surface space-y-2 rounded-xl border border-slate-200 bg-white p-3 text-sm">
          <FocusCard itemId={id} selectedId={doseFocus.selected} visual="trigger" onSelect={doseFocus.toggle} className="w-full space-y-2 rounded-lg p-2">
            <span className="flex flex-wrap items-center justify-between gap-2"><strong>{d.drug_name}</strong><ClinicalStatus value={String(d.status)} /></span>
            <span className="block">{d.dosage} · {d.route}{d.iv_rate_ml_hr && ' · '+d.iv_rate_ml_hr+' mL/hr'}</span>
            <span className="block text-slate-600">{showTime(d.scheduled_time)} · {human(String(d.administration_type))}</span>
          </FocusCard>
          {d.remarks && <p className="mt-1 px-2">{d.remarks}</p>}
          {nurse && d.status==='DUE' && <Form caption="Record administration" busy={busy} fields={[{key:'status',label:'Outcome',choices:options(['GIVEN','MISSED','HELD','REFUSED'])},{key:'remarks',label:'Reason for missed, held or refused dose',optional:true}]}
            onSubmit={v=>post('/emar/'+d.id+'/administrations',{...v,remarks:v.remarks||null},'Dose outcome recorded.')}/>}
        </article>;
      })}</div>
      {doctor && <Form caption="Schedule dose" busy={busy} fields={[
        {key:'prescription_item_id',label:'Signed prescription item',choices:medication.map(i=>[String(i.id),i.drug_name+' · '+i.dosage])},
        {key:'administration_type',label:'Type',choices:options(['SCHEDULED','IV_DRIP','STAT'])},{key:'scheduled_time',label:'Dose time',type:'datetime-local'},
        {key:'iv_rate_ml_hr',label:'Prescribed IV rate (mL/hr)',optional:true,type:'number'}]}
        onSubmit={v=>post(path+'/emar',{...v,scheduled_time:new Date(v.scheduled_time).toISOString(),iv_rate_ml_hr:v.iv_rate_ml_hr||null},'Dose scheduled.')}/>}
    </Panel>}
    {tab==='OT & ICU' && aid && verified && <div className="grid gap-4 lg:grid-cols-2">
      <Panel title="Operating theatre">
        {!surgery.length && <p className="text-sm text-slate-600">No procedures scheduled.</p>}
        {surgeryFocus.selected && <ClearSelection onClick={surgeryFocus.clear} />}
        {surgery.map(s=>{
          const id=String(s.id);
          return <article key={id} {...cardFocusState(surgeryFocus.selected,id)} className="focus-surface space-y-2 rounded-xl border border-slate-200 bg-white p-3 text-sm">
            <FocusCard itemId={id} selectedId={surgeryFocus.selected} visual="trigger" onSelect={surgeryFocus.toggle} className="w-full space-y-2 rounded-lg p-2">
              <span className="flex flex-wrap items-center justify-between gap-2"><strong>{s.procedure_name}</strong><ClinicalStatus value={String(s.status)} /></span>
              <span className="block text-slate-600">{s.ot_room} · {showTime(s.scheduled_start)}</span>
            </FocusCard>
            {doctor && (s.status==='IN_PROGRESS'?['COMPLETED']:s.status==='SCHEDULED'?['IN_PROGRESS','CANCELLED']:[]).map(status=><button key={status} className={button} disabled={busy} onClick={()=>put('/ot/'+s.id+'/status',{status},'OT status updated.')}>{human(status)}</button>)}
          </article>;
        })}
        {doctor && <Form caption="Schedule surgery" busy={busy} fields={[
          {key:'surgeon_id',label:'Surgeon',choices:clinicians.map(c=>[c.id,c.full_name])},
          {key:'anesthetist_id',label:'Anaesthetist',choices:clinicians.map(c=>[c.id,c.full_name])},
          {key:'ot_room',label:'Room'},{key:'procedure_name',label:'Procedure'},
          {key:'scheduled_start',label:'Scheduled start',type:'datetime-local'},{key:'anesthesia_notes',label:'Anaesthesia notes',optional:true},
          {key:'surgeon_fee',label:'Surgeon fee (₹)',type:'number'},{key:'ot_charges',label:'OT charges (₹)',type:'number'}]}
          onSubmit={v=>post(path+'/ot',{...v,scheduled_start:new Date(v.scheduled_start).toISOString(),anesthesia_notes:v.anesthesia_notes||null},'Surgery scheduled.')}/>}
      </Panel>
      <Panel title="ICU observations">
        {!vitals.length && <p className="text-sm text-slate-600">No ICU observations recorded.</p>}
        {!!vitals.length && <div className="overflow-x-auto"><table className="clinical-table whitespace-nowrap">
          <thead><tr>{['Recorded','HR','SpO₂','BP','Resp','°C'].map(metric=><th key={metric} className="px-2 py-2.5">{metric}</th>)}</tr></thead>
          <tbody>{vitals.slice(0,20).map((v,index)=><tr key={String(v.recorded_at)+index}>
            {[showTime(v.recorded_at),v.heart_rate,v.spo2,(v.bp_systolic??'—')+'/'+(v.bp_diastolic??'—'),v.resp_rate,v.temp_celsius]
              .map((value,i)=><td key={i} className="px-2 py-3">{value??'—'}</td>)}
          </tr>)}</tbody>
        </table></div>}
        {(doctor||nurse) && <Form caption="Record ICU observation" busy={busy} fields={[
          {key:'heart_rate',label:'Heart rate',type:'number',optional:true},{key:'spo2',label:'SpO₂ (%)',type:'number',optional:true},
          {key:'bp_systolic',label:'Systolic BP',type:'number',optional:true},{key:'bp_diastolic',label:'Diastolic BP',type:'number',optional:true},
          {key:'resp_rate',label:'Respiratory rate',type:'number',optional:true},{key:'temp_celsius',label:'Temperature (°C)',type:'number',optional:true}]}
          onSubmit={v=>post('/icu/telemetry',{...Object.fromEntries(Object.entries(v).filter(([,value])=>value!=='')),admission_id:aid,bed_id:selected?.id,source:'MANUAL_ENTRY',recorded_at:new Date().toISOString()},'Observation recorded.')}/>}
      </Panel>
    </div>}
    {tab==='Discharge' && aid && verified && <Panel title="Specialty discharge summary">
      {draft?.summary_payload && <article className="space-y-4 text-sm"><h4 className="text-lg font-semibold">{draft.summary_payload.specialty}</h4>{Object.entries(draft.summary_payload.sections).map(([k,v])=><div key={k}><strong>{k}</strong><p className="mt-1 whitespace-pre-wrap rounded-xl bg-slate-50 p-3 text-slate-700">{v}</p></div>)}</article>}
      {draft && !draft.summary_payload && doctor && <>
        <Form caption="Save template" busy={busy} fields={[{key:'specialty',label:'Specialty'},{key:'sections',label:'Section titles, comma-separated'}]}
          onSubmit={v=>put('/discharge-templates',{specialty:v.specialty,sections:v.sections.split(',').map(s=>s.trim()).filter(Boolean)},'Template saved.')}/>
        <label className="block text-sm">Discharge template<select className={input} value={template?.specialty??''} onChange={async e=>{
          const chosen=templates.find(t=>t.specialty===e.target.value);
          if (!chosen) {setTemplate(null);return;}
          if (chosen.id) {setTemplate(chosen);return;}
          setError('');
          try {const created=await ipdApi.write('put','/discharge-templates',{specialty:chosen.specialty,sections:chosen.sections});setTemplate({...chosen,id:created.id});}
          catch (error) {setError(message(error));}
        }}><option value="">Choose a specialty</option>{templates.map(t=><option key={t.specialty}>{t.specialty}</option>)}</select></label>
        {template && <form key={template.specialty} className="space-y-3" onSubmit={e=>{
          e.preventDefault();const values=new FormData(e.currentTarget);
          post(path+'/discharge',{template_id:template.id,discharge_type:values.get('kind'),
            sections:Object.fromEntries(template.sections.map((name,i)=>[name,values.get('section-'+i)]))},'Discharge completed. Housekeeping task opened.');
        }}>
          <label className="block text-sm">Discharge type<select name="kind" className={input}>{options(['NORMAL','AGAINST_ADVICE','ABSCONDED','DEATH','TRANSFER']).map(([k,label])=><option key={k} value={k}>{label}</option>)}</select></label>
          {template.sections.map((name,index)=><label key={name} className="block text-sm">{name}
            <textarea name={'section-'+index} className={input} rows={4} maxLength={8000} defaultValue={draftSection(name,draft)}/>
          </label>)}
          <button className={primary} disabled={busy}>Sign and discharge</button>
        </form>}
      </>}
    </Panel>}
  </div>;
}

function draftSection(section: string,draft: Draft) {
  const name=section.toLowerCase();
  if (name.includes('diagnos')) return (draft.notes??[]).map(n=>[n.assessment,n.icd_codes?.join(', ')].filter(Boolean).join(' · ')).filter(Boolean).join('\n').slice(0,8000);
  if (name.includes('course')) return (draft.notes??[]).map(n=>[n.subjective,n.objective,n.assessment,n.plan].filter(Boolean).join('\n')).filter(Boolean).join('\n\n').slice(0,8000);
  if (name.includes('investig')) return [...(draft.labs??[]).map(l=>[l.name,l.parameter_name,l.value,l.unit].filter(Boolean).join(' · ')),...(draft.radiology??[]).map(l=>[l.modality,l.impression].filter(Boolean).join(' · '))].join('\n').slice(0,8000);
  if (name.includes('medication') && draft.medication?.length) {
    const review = draft.medication.map(m=>[m.drug_name,m.dosage,m.route].filter(Boolean).join(' · ')).join('\n');
    return ('Inpatient prescriptions for clinical review. Confirm take-home medicines and follow-up before signing.\n'+review).slice(0,8000);
  }
  return '';
}



function PreauthMeter({ preauth }: { preauth: Info }) {
  const approved = Number(preauth.approved_amount);
  const utilized = Number(preauth.utilized_amount);
  if (approved <= 0) return <div className="rounded-xl border border-slate-200 p-4 text-sm">
    <strong>{preauth.insurer_name}</strong> · <ClinicalStatus value={String(preauth.status)} />
  </div>;
  const percent = utilized / approved * 100;
  const progress = Math.min(100, Math.max(0,percent));
  const tone = percent > 100 ? 'danger' : percent >= 95 ? 'danger' : percent >= 80 ? 'warning' : 'info';
  const bar = percent >= 95 ? 'bg-rose-600' : percent >= 80 ? 'bg-amber-600' : 'bg-sky-700';
  return <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2"><strong>{preauth.insurer_name}</strong><ClinicalStatus value={String(preauth.status)} /></div>
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
      <span><strong>{money(utilized)}</strong> of {money(approved)} approved</span>
      <StatusPill tone={tone}>{percent.toFixed(1)}% {percent > 100 ? '· over cap' : percent >= 95 ? '· critical' : percent >= 80 ? '· near cap' : 'used'}</StatusPill>
    </div>
    <div className="relative h-3 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-label="Approved amount used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} aria-valuetext={percent.toFixed(1)+' percent used'}>
      <div className={'h-full rounded-full transition-[width] duration-200 '+bar} style={{width:progress+'%'}} />
      {[80,95].map(t=><span key={t} aria-hidden="true" className="absolute inset-y-0 w-px bg-slate-800" style={{left:t+'%'}} />)}
    </div>
    <p className="text-xs text-slate-600">Warning from 80% · Critical from 95% · Over cap above 100%</p>
  </div>;
}
