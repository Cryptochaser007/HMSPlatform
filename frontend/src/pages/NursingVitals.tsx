import { useEffect, useState } from 'react';
import { triageApi, patientError, type TriageVisit } from '../api';
import { useAuth } from '../context/AuthContext';
import type { RecordedVitals } from '../types';

// Reference ranges for resting adults from MedlinePlus and the FDA pulse oximetry guide.
export const vitalFields = [
  { id: 'bp_systolic', label: 'Systolic (mmHg)', min: 50, max: 300, adult: [90, 120] },
  { id: 'bp_diastolic', label: 'Diastolic (mmHg)', min: 30, max: 200, adult: [60, 80] },
  { id: 'pulse', label: 'Pulse (bpm)', min: 20, max: 300, adult: [60, 100] },
  { id: 'temperature', label: 'Temperature (°C)', min: 30, max: 45, step: 0.1, adult: [36.5, 37.3] },
  { id: 'spo2', label: 'SpO₂ (%)', min: 50, max: 100, adult: [95, 100] },
  { id: 'respiratory_rate', label: 'Respirations/min', min: 5, max: 60, adult: null },
  { id: 'weight', label: 'Weight (kg)', min: 0.5, max: 500, step: 0.1, adult: null },
  { id: 'height', label: 'Height (cm)', min: 20, max: 300, step: 0.1, adult: null },
] as const;

export function VitalsHistory({id}:{id:string}) {
  const [open,toggle] = useState(false);
  const [rows,setRows] = useState<Awaited<ReturnType<typeof triageApi.history>>>();
  const [failed,fail] = useState(false);
  useEffect(()=>{
    if(!open)return;
    const c=new AbortController();
    fail(false); setRows(undefined);
    triageApi.history(id,c.signal).then(setRows).catch(()=>{if(!c.signal.aborted)fail(true);});
    return ()=>c.abort();
  },[open,id]);
  return <div className="min-w-0">
    <button type="button" className="clinical-button" aria-expanded={open} onClick={()=>toggle(!open)}>Vitals history</button>
    {open && <div className="mt-2 max-h-72 overflow-auto">
      {failed?'Cannot load vitals. Close and reopen to retry.':!rows?'Loading…':!rows.length?'No recorded vitals yet.':
        <table className="clinical-table tabular-nums"><caption>Latest 30 finalized readings · IST</caption>
          <thead><tr><th>Recorded</th><th>Source</th>{vitalFields.map(f=><th key={f.id}>{f.label}</th>)}<th>BMI</th></tr></thead>
          <tbody>{rows.map((r,i)=><tr key={i}><td>{new Date(r.at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})}</td>
            <td>{r.source}</td>{vitalFields.map(f=><td key={f.id}>{r.vitals[f.id]??'—'}</td>)}<td>{r.vitals.bmi??'—'}</td></tr>)}</tbody>
        </table>}
    </div>}
  </div>;
}

export function VitalsQueue() {
  const [rows,setRows]=useState<TriageVisit[]>();
  const [visit,select]=useState<TriageVisit>();
  const [search,find]=useState('');
  const [doctor,filter]=useState('');
  const [revision,refresh]=useState(0);
  const [notice,tell]=useState('');
  const [failed,fail]=useState(false);
  useEffect(()=>{
    if(visit)return;
    const c=new AbortController();
    const load=()=>triageApi.queue(c.signal).then(items=>{if(!c.signal.aborted){setRows(items);fail(false);}})
      .catch(()=>{if(!c.signal.aborted)fail(true);});
    void load();
    const timer=setInterval(()=>{if(!document.hidden)void load();},30000);
    return ()=>{clearInterval(timer);c.abort();};
  },[revision,visit]);
  const visible=rows?.filter(v=>(!doctor||v.doctor_id===doctor)&&
    [v.name,v.uhid,v.department,String(v.token)].some(value=>value.toLowerCase().includes(search.trim().toLowerCase())));
  return <section className="grid items-start gap-4 lg:grid-cols-[minmax(18rem,2fr)_minmax(0,3fr)]">
    <div className="clinical-panel space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between"><h2 className="text-lg font-semibold">Vitals queue · Today</h2>
        <button className="clinical-button" disabled={!!visit} onClick={()=>refresh(n=>n+1)}>Refresh queue</button></div>
      <input aria-label="Find waiting patient" className="clinical-field w-full" placeholder="Name, UHID, department or token" value={search} onChange={e=>find(e.target.value)}/>
      <select className="clinical-field w-full" aria-label="Assigned doctor" value={doctor} onChange={e=>filter(e.target.value)}>
        <option value="">All doctors</option>
        {[...new Map(rows?.map(v=>[v.doctor_id,v.doctor])).entries()].map(([id,name])=><option key={id} value={id}>{name}</option>)}
      </select>
      {notice && <p role="status" className="text-teal-800">{notice}</p>}
      {failed?<p role="alert">Queue unavailable. Refresh to retry.</p>:!visible?'Loading…':!visible.length?'No matching OPD arrivals.':
        visible.map(v=><article key={v.id} className="space-y-1 rounded-xl border p-3 text-sm">
          <div className="flex justify-between gap-2"><strong>{v.name}</strong><strong>#{v.token}</strong></div>
          <p>{v.uhid} · {v.priority} · {new Date(v.arrived).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'})} IST</p>
          <p>{v.doctor} · {v.department}</p>
          <button className="clinical-button" disabled={!!visit} onClick={()=>{select(v);tell('');}}>{v.ready?'Handed over · Review':'Start vitals'}</button>
        </article>)}
    </div>
    {visit?<Assessment key={visit.id} visit={visit} close={sent=>{
      if(sent){tell('Vitals sent to the assigned doctor.');setRows(undefined);}
      select(undefined);
    }}/>:<div className="clinical-panel p-6">Select a checked-in OPD patient to record vitals or review previous readings.</div>}
  </section>;
}

function Assessment({visit,close}:{visit:TriageVisit;close:(sent:boolean)=>void}) {
  const {verifySession}=useAuth();
  const [values,set]=useState<RecordedVitals>({});
  const [busy,lock]=useState(false);
  const [error,fail]=useState('');
  const bmi=values.height && values.weight ? (values.weight/(values.height/100)**2).toFixed(1):null;
  return <form className="clinical-panel min-w-0 space-y-4 p-5" onSubmit={async e=>{
    e.preventDefault();
    if(busy||visit.ready)return;
    const note=String(new FormData(e.currentTarget).get('observation')||'');
    if(!Object.values(values).some(v=>v!=null)){fail('Enter at least one measurement.');return;}
    if(!!values.bp_systolic!==!!values.bp_diastolic){fail('Enter both blood pressure readings.');return;}
    lock(true);fail('');
    try{
      if(!await verifySession())return;
      await triageApi.send(visit,values,note);
      close(true);
    }catch(e){fail(patientError(e));}finally{lock(false);}
  }}>
    <h2 className="text-xl font-semibold">{visit.name} · {visit.uhid}</h2>
    <p>Token {visit.token} · {visit.doctor} · {visit.department}</p>
    <VitalsHistory id={visit.id}/>
    {!visit.ready && <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
      {vitalFields.map(f=><label className="text-sm font-semibold" key={f.id}>{f.label}
        <input className="clinical-field block w-full" name={f.id} type="number" min={f.min} max={f.max}
          step={'step' in f?f.step:1} onChange={e=>set({...values,[f.id]:e.target.value?e.target.valueAsNumber:undefined})}/>
      </label>)}
      <p>BMI · {bmi??'—'}</p>
      <label className="sm:col-span-2">Nursing observations (optional)
        <textarea className="clinical-field w-full" name="observation" maxLength={500}/></label>
      <label className="sm:col-span-2"><input type="checkbox" required/> I verified the patient, UHID and readings before handover.</label>
    </fieldset>}
    {error && <p role="alert">{error}</p>}
    <div className="flex flex-wrap gap-2">
      {!visit.ready && <button className="clinical-primary" disabled={busy}>Save &amp; send to doctor</button>}
      <button className="clinical-button" type="button" disabled={busy} onClick={()=>close(false)}>{visit.ready?'Close':'Discard draft'}</button>
    </div>
  </form>;
}
