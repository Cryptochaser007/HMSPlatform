import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';

type Access = {desk_collect?:boolean; desk_print?:boolean; today?:{receipts:number;received:number}};
type Bill = {id:string;number:string;patient:string;issued:string;due:number;total:number;status:string;
  receipts:{id:string;number:string;amount:number}[]};
const money=(n:number)=>Number(n).toLocaleString('en-IN',{style:'currency',currency:'INR'});

export function useDeskAccess(role:string) {
  const [flags,set]=useState<Access>({});
  const reload=useCallback(()=>{
    if(role!=='FRONT_DESK') return;
    void api.get<Access>('/cashier/access').then(r=>set(r.data)).catch(()=>set({}));
  },[role]);
  useEffect(()=>{
    reload();
    window.addEventListener('focus',reload);
    return ()=>window.removeEventListener('focus',reload);
  },[reload]);
  return [flags,reload] as const;
}

export function DeskCashier({access,refresh}:{access:Access;refresh:()=>void}){
  const [uhid,update]=useState('');
  const [bills,set]=useState<Bill[]>([]);
  const [busy,lock]=useState(false);
  const [notice,say]=useState('');
  const pending=useRef(new Map<string,string>());
  const find=async()=>{
    const r=await api.post<Bill[]>('/cashier/lookup',{uhid:uhid.trim()});
    set(r.data);
    if(!r.data.length) say('No eligible OPD invoices found for this UHID.');
  };
  async function run(fn:()=>Promise<void>){
    if(busy)return;
    lock(true);say('');
    try { await fn(); }
    catch(e:any){
      set([]);
      say(e.response?.status===403?'Access changed. Check with your hospital administrator.':
        'Unable to confirm the result. Look up the invoice and verify its balance before retrying.');
    } finally {lock(false);refresh();}
  }
  function print(b:Bill,id?:string){
    void run(async()=>{
      const result=await api.post('/cashier/'+b.id+'/print',{uhid:uhid.trim()},
        {params:{receipt_id:id},responseType:'blob'});
      const link=document.createElement('a');
      link.href=URL.createObjectURL(result.data);
      link.download=(id?'receipt':'invoice')+'.pdf';
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);
    });
  }
  return <details className="clinical-surface space-y-3 p-4">
    <summary className="cursor-pointer font-semibold text-sky-900">OPD cashier
      {access.today && <span className="ml-3 text-sm">My receipts today (IST) · {access.today.receipts} · {money(access.today.received)} before refunds</span>}
    </summary>
    <form className="flex flex-wrap items-end gap-2" onSubmit={e=>{e.preventDefault();void run(find);}}>
      <label>Exact patient UHID<input className="clinical-field" required maxLength={50} disabled={busy}
        value={uhid} onChange={e=>{update(e.target.value);set([]);say('')}}/></label>
      <button disabled={busy} className="clinical-button">Find OPD invoices</button>
      <button type="button" disabled={busy} onClick={()=>{update('');set([]);say('')}}>Clear</button>
    </form>
    {notice && <p role="status">{notice}</p>}
    {bills.map(b=><section key={b.id} className="space-y-2 border-t py-3">
      <h3>{b.patient} · {b.number} · {new Date(b.issued).toLocaleDateString('en-IN',{timeZone:'Asia/Kolkata'})}</h3>
      <p>{b.status} · Total {money(b.total)} · Self pay due <strong>{money(b.due)}</strong></p>
      {access.desk_collect && Number(b.due)>0 && ['PENDING','PARTIAL'].includes(b.status) &&
        <form className="flex flex-wrap items-end gap-3" onSubmit={e=>{
          e.preventDefault();
          const data=new FormData(e.currentTarget);
          const amount=Number(data.get('amount')), payment_method=String(data.get('method'));
          if(!window.confirm('Record '+money(amount)+' via '+payment_method+' for '+b.patient+' on '+b.number+'?'))return;
          void run(async()=>{
            const key=[b.id,b.due,amount,payment_method].join('/');
            const payment_id=pending.current.get(key) || crypto.randomUUID();
            pending.current.set(key,payment_id);
            const r=await api.post('/cashier/'+b.id+'/pay',{uhid:uhid.trim(),amount,payment_method,payment_id});
            set([]);say('Payment recorded · '+r.data.receipt_number);await find();
          });
        }}>
          <label>Amount<input className="clinical-field" name="amount" type="number" key={b.due} defaultValue={b.due}
            min="0.01" max={b.due} step="0.01" required disabled={busy}/></label>
          <label>Method<select name="method" className="clinical-field" disabled={busy}><option>CASH</option><option>UPI</option><option>CARD</option></select></label>
          <button className="clinical-primary" disabled={busy}>Record payment</button>
        </form>}
      {access.desk_print && <div className="flex flex-wrap gap-2">
        <button className="clinical-button" disabled={busy} onClick={()=>print(b)}>Invoice PDF</button>
        {b.receipts.map(r=><button className="clinical-button" disabled={busy} key={r.id}
          onClick={()=>print(b,r.id)}>Receipt {r.number} · {money(r.amount)}</button>)}
      </div>}
    </section>)}
  </details>;
}
