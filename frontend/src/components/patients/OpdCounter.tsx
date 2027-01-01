import { useEffect, useRef, useState } from 'react';
import { appointmentApi, type RegisteredPatient } from '../../api';
import api, { encountersApi, type AssignableDoctor } from '../../services/api';
import { OpdCardPrint } from '../common/OpdCardPrint';

type Visit = {
  id: string; doctor_id: string; doctor: string; department: string; status: string;
  token_number: number | null; appointment_id: string | null; appointment_time: string | null;
};

export function OpdCounter({patient,name,onClose}: {
  patient: RegisteredPatient; name: string; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pending = useRef(false);
  const [visits,setVisits] = useState<Visit[]>();
  const [staff,setStaff] = useState<AssignableDoctor[]>([]);
  const [choice,setChoice] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [revision,reload] = useState(0);
  const [checked,setChecked] = useState<{id:string;token?:number|null}>();
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  useEffect(()=>{
    let current=true;
    setError('');
    setVisits(undefined);
    setChoice('');
    Promise.all([
      api.get<Visit[]>('/encounters/counter/'+patient.id+'/today'),
      encountersApi.listAssignableDoctors()
    ]).then(([{data},doctors])=>{
      if (!current) return;
      setVisits(data);
      setStaff(doctors.filter(d=>d.department && !data.some(v=>v.doctor_id===d.id)));
    }).catch(()=>{if(current)setError('Unable to check today’s visits. Refresh before continuing.');});
    return ()=>{current=false;};
  },[patient.id,revision]);

  const doctor=staff.find(d=>d.id===choice);
  async function checkIn(booking?: Visit) {
    if(!dialog.current?.open || pending.current) throw new Error();
    pending.current=true;
    setBusy(true);
    try {
      let id: string;
      let token: number | null | undefined;
      if(booking?.appointment_id) {
        const result=await appointmentApi.write('post','/'+booking.appointment_id+'/check-in');
        if(result.patient_id!==patient.id || result.encounter_id!==booking.id) throw new Error();
        id=booking.id;
        token=result.token_number;
      } else {
        if(!doctor?.department) throw new Error();
        const visit=await encountersApi.create({patient_id:patient.id,doctor_id:doctor.id,
          department:doctor.department,encounter_type:'OPD',counter_walk_in:true});
        if(visit.patient_id!==patient.id || visit.doctor_id!==doctor.id) throw new Error();
        id=visit.id;
        token=visit.token_number;
      }
      setChecked({id,token});
      return id;
    } catch {
      setVisits(undefined);
      setError('Check-in could not be confirmed. Refresh to check for an existing token before retrying.');
      throw new Error();
    } finally {
      pending.current=false;
      setBusy(false);
    }
  }

  return <dialog ref={dialog} aria-labelledby="counter-title"
    onCancel={e=>{e.preventDefault();if(!busy)onClose();}}
    className="m-auto w-[min(94vw,34rem)] rounded-2xl p-0 text-slate-900 shadow-xl backdrop:bg-slate-900/50">
    <header className="flex items-center justify-between border-b bg-sky-50 px-5 py-4">
      <h2 id="counter-title" className="text-lg font-bold">OPD check-in</h2>
      <button type="button" className="clinical-button" disabled={busy} onClick={onClose}>Close</button>
    </header>
    <div className="space-y-4 p-5">
      <div><strong className="break-words text-lg">{name}</strong>
        <p className="text-sm">{patient.registration_number} · DOB {patient.date_of_birth}</p>
        <p className="mt-1 text-sm text-slate-600">Confirm the name and date of birth before printing.</p>
      </div>
      {error ? <div role="alert">{error} <button type="button" className="clinical-button" onClick={()=>reload(v=>v+1)}>Refresh visits</button></div>
        : checked ? <div role="status" className="space-y-3 rounded-xl bg-teal-50 p-4">
          <strong>Checked in{checked.token ? ' · Token #'+checked.token : ''}</strong><p>If the preview did not open, reprint this visit here.</p>
          <OpdCardPrint id={checked.id}/>
        </div> : !visits ? <p role="status">Checking today’s visits…</p> :
        <fieldset disabled={busy} className="min-w-0 space-y-3">
          {!!visits.length && <legend className="font-semibold">Today’s visits · IST</legend>}
          {visits.map(v=><div key={v.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border p-3">
            <div><strong>{v.doctor}</strong><p className="text-sm">{v.department}</p>
              <p className="text-sm text-sky-800">{v.status==='SCHEDULED' ? 'Booked' :
                (v.token_number ? 'Token #'+v.token_number+' · ' : '')+v.status.toLowerCase().replace('_',' ')}
                {v.appointment_time && ' · '+new Date(v.appointment_time).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'})}</p>
            </div>
            {v.status==='SCHEDULED' ? <OpdCardPrint prepare={()=>checkIn(v)}/> : <OpdCardPrint id={v.id}/>}
          </div>)}
          {!!staff.length && <label className="block text-sm font-semibold">
            {visits.length?'Walk-in with another doctor':'Walk-in doctor'}
            <select className="clinical-field mt-1 w-full" value={choice} onChange={e=>setChoice(e.target.value)}>
              <option value="">Choose a doctor</option>
              {staff.map(d=><option key={d.id} value={d.id}>{d.full_name} · {d.department}</option>)}
            </select>
          </label>}
          {!staff.length && !visits.length && <p>No walk-in doctor available.</p>}
          {doctor && <OpdCardPrint prepare={()=>checkIn()}/>}
        </fieldset>}
    </div>
  </dialog>;
}
