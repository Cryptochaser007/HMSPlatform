import { OpdCounter } from '../components/patients/OpdCounter';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { CheckCircle2, ClipboardPlus, Search, Users } from 'lucide-react';
import { registrationApi, type RegisteredPatient, type RegistryResult } from '../api';
import { PatientRegistration } from '../components/patients/PatientRegistration';
import { patientError } from '../api';
import { PatientDetails } from '../components/patients/PatientDetails';
import { ClearSelection, EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { cardFocusState, useFocusGroup } from '../components/ui/FocusCard';
import { useAbdmEnabled } from '../context/AbdmAvailability';
import { useAuth } from '../context/AuthContext';

const registrationRoles = ['SUPER_ADMIN','HOSPITAL_ADMIN','FRONT_DESK','DOCTOR'];
const editRoles = [...registrationRoles, 'NURSE'];
const billingRoles = ['SUPER_ADMIN','HOSPITAL_ADMIN','BILLING_CLERK'];
const displayName = (patient: RegisteredPatient) => [patient.first_name, patient.middle_name, patient.last_name].filter(Boolean).join(' ');
const masked = (value: string) => '•••• ' + value.slice(-4);
const shortDate = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata' });

export function Patients() {
  const { user }=useAuth();
  return <RegistryWorkspace key={[user?.hospital_id,user?.id,user?.role].join('/')} role={user?.role||''} />;
}

function RegistryWorkspace({role}:{role:string}) {
  const { patientId } = useParams();
  const restore = useRef<string | null>(null);
  const abdmEnabled=useAbdmEnabled();
  const navigate=useNavigate();
  const focus=useFocusGroup();
  const [mode,setMode]=useState<'search'|'register'>('search');
  const [query,setQuery]=useState('');
  const [page,setPage]=useState(1);
  const [result,setResult]=useState<RegistryResult|null>(null);
  const [refresh,setRefresh]=useState(0);
  const [loading,setLoading]=useState(true);
  const [working,setWorking]=useState(false);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState<{uhid:string}|null>(null);
  const quick = ['HOSPITAL_ADMIN','FRONT_DESK'].includes(role);
  const [counter,setCounter] = useState<RegisteredPatient|null>(null);
  const mobile = /^\d{10}$/.test(query.trim()) ? query.trim() : undefined;
  const canCreate=registrationRoles.includes(role);
  const canEdit=editRoles.includes(role);
  const canBill=billingRoles.includes(role);
  useEffect(()=>{
    if(patientId){
      restore.current=patientId;
      focus.select(patientId);
      setMode('search');setNotice(null);setResult(null);setLoading(true);
      return;
    }
    if(mode!=='search')return;
    const controller=new AbortController();
    setError('');setLoading(true);
    const timer=window.setTimeout(()=>{
      registrationApi.search(query.trim(),page,controller.signal).then(records=>{if(!controller.signal.aborted)setResult(records);})
        .catch(failure=>{if(!controller.signal.aborted)setError(patientError(failure));})
        .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    },query?240:0);
    return()=>{window.clearTimeout(timer);controller.abort();};
  },[query,page,refresh,mode,patientId,focus.select]);

  useEffect(()=>{
    if(patientId || loading || !restore.current)return;
    const link=document.getElementById('view-'+restore.current);
    if(!link)focus.clear();
    (link??document.getElementById('registry-search'))?.focus();
    restore.current=null;
  },[patientId,loading,focus.clear]);

  if(patientId)return <PatientDetails key={patientId} id={patientId} canEdit={canEdit} abdmEnabled={abdmEnabled}/>;

  function done(patient:RegisteredPatient, openOpd:boolean){
    setNotice({uhid:patient.registration_number});
    setMode('search');setQuery('');setPage(1);setRefresh(v=>v+1);
    if(openOpd && quick)setCounter(patient);
    else if(openOpd)navigate('/queue?patient='+encodeURIComponent(patient.id)+'&new=1');
  }

  return <section className="space-y-5" aria-labelledby="patient-workspace-title">
    {counter && <OpdCounter key={counter.id} patient={counter} name={displayName(counter)}
      onClose={()=>{setCounter(null);document.getElementById('registry-search')?.focus();}}/>}
    <header className="clinical-hero flex flex-wrap items-end justify-between gap-4">
      <div><h1 id="patient-workspace-title" className="flex items-center gap-2 text-2xl font-bold text-slate-950">
        <Users className="h-6 w-6 text-sky-700" aria-hidden/> Patient registry
      </h1>
      <p className="mt-1 text-sm text-slate-600">Find existing records or register a patient and issue their UHID.</p></div>
      <div className="flex flex-wrap gap-2" aria-label="Patient workspace mode">
        <button type="button" className={mode==='search'?'clinical-primary':'clinical-button'} aria-pressed={mode==='search'} disabled={working}
          onClick={()=>{setMode('search');}}><Search className="h-4 w-4" aria-hidden/> Search Patient</button>
        {canCreate&&<button type="button" className={mode==='register'?'clinical-primary':'clinical-button'}
          aria-pressed={mode==='register'} disabled={working}
          onClick={()=>{setNotice(null);setMode('register');}}><ClipboardPlus className="h-4 w-4" aria-hidden/> Register Patient</button>}
      </div>
    </header>
    {notice&&<div role="status" className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
      <CheckCircle2 className="h-5 w-5" aria-hidden/> Patient registered
      <strong className="font-mono tabular-nums">{notice.uhid}</strong>
    </div>}
    {mode==='register'?<>
      <PatientRegistration quickCounter={quick} initialPhone={quick?mobile:undefined} abdmEnabled={abdmEnabled} canIssueToken={canCreate}
        onDone={done} onWorking={setWorking}/>
    </>:<>
      <form role="search" onSubmit={e=>e.preventDefault()} className="clinical-surface flex flex-wrap items-end gap-3 p-4">
        <label className="min-w-0 flex-1 text-sm font-medium" htmlFor="registry-search">Find a patient by name, mobile number or UHID
          <input id="registry-search" className="clinical-field w-full tabular-nums" type="search" value={query} maxLength={150}
            placeholder={abdmEnabled?'UHID, name, mobile, or ABHA':'UHID, name, or mobile number'}
            onChange={e=>{setResult(null);setLoading(true);setQuery(e.target.value);setPage(1);focus.clear();}}/>
        </label>
        {focus.selected&&<ClearSelection onClick={focus.clear}/>}
      </form>
      {error&&<div role="alert" className="clinical-surface flex flex-wrap items-center gap-2 p-4 text-sm text-rose-800">
        {error}<button type="button" className="clinical-button" onClick={()=>setRefresh(v=>v+1)}>Retry</button>
      </div>}
      <div className="clinical-surface min-w-0 overflow-hidden">
        {loading?<Skeleton label="Loading patient records" rows={4}/>:!error&&(!result?.items.length?
          <EmptyState title={query?'No matching patients':'No patients registered'}>{query?'Try a different name, UHID, or mobile number.':'Use Register Patient to start a new record.'}
            {quick&&mobile&&<button type="button" className="clinical-primary ml-2" onClick={()=>{setNotice(null);setMode('register');}}>Register with this mobile</button>}</EmptyState>:
          <div className="overflow-x-auto">
            {query.trim() && result.total>1 && <p className="bg-amber-50 px-4 py-3 text-sm text-amber-950" role="status">
              {result.total} matches. Confirm date of birth and UHID before choosing a patient.
            </p>}
            <table aria-label="Patient registry" className="clinical-table clinical-table-stack w-full">
            <thead><tr className="bg-slate-50 text-xs font-semibold text-slate-700">
              {['UHID','Patient','Date of birth','Mobile',...(abdmEnabled?['ABHA']:[]),'Actions'].map(label=><th key={label} scope="col" className="px-3 py-3 text-left">{label}</th>)}
            </tr></thead>
            <tbody>{result.items.map(patient=><tr key={patient.id} {...cardFocusState(focus.selected,patient.id)} className="focus-row">
              <td data-label="UHID" className="p-3"><button type="button" className="min-h-11 rounded-md font-mono text-sm font-semibold text-sky-800"
                aria-pressed={focus.selected===patient.id} onClick={()=>focus.toggle(patient.id)}>{patient.registration_number}</button></td>
              <td data-label="Patient" className="p-3"><strong className="block text-sm">{displayName(patient)}</strong>
                {patient.is_dialysis_patient&&<StatusPill tone="info">Dialysis</StatusPill>}</td>
              <td data-label="Date of birth" className="p-3 text-xs tabular-nums">{shortDate.format(new Date(patient.date_of_birth+'T00:00:00Z'))}
                {patient.date_of_birth_estimated&&<small className="block">Estimated</small>}</td>
              <td data-label="Mobile" className="p-3 text-sm tabular-nums">{patient.phone || 'No mobile'}</td>
              {abdmEnabled&&<td data-label="ABHA" className="p-3 font-mono text-xs">{patient.abha_id?masked(patient.abha_id):'—'}</td>}
              <td data-label="Actions" className="p-3"><div className="flex flex-wrap gap-1">
                <Link id={'view-'+patient.id} className="clinical-primary" to={'/patients/'+encodeURIComponent(patient.id)}
                  aria-label={'View Details for '+displayName(patient)}>View Details</Link>
                {quick&&<button type="button" className="clinical-primary" onClick={()=>setCounter(patient)}>OPD check-in</button>}
                {canCreate&&<Link className="clinical-button" to={'/queue?patient='+encodeURIComponent(patient.id)+'&new=1'}>New OPD visit</Link>}
                {canCreate&&<Link className="clinical-button" to={'/appointments?patient='+encodeURIComponent(patient.id)}>Book appointment</Link>}
                {canCreate&&<Link className="clinical-button" to={'/ipd?patient='+encodeURIComponent(patient.id)}>Admit IPD</Link>}
                {canBill&&<Link className="clinical-button" to={'/billing?patient='+encodeURIComponent(patient.id)}>View bills</Link>}
              </div></td>
            </tr>)}</tbody>
          </table></div>)}
      </div>
      {!loading&&!error&&result&&result.total>result.page_size&&<nav aria-label="Patient results pages" className="flex flex-wrap items-center justify-between gap-2">
        <button className="clinical-button" type="button" disabled={page===1} onClick={()=>{setPage(page-1);focus.clear();}}>Previous</button>
        <span className="text-sm">Page {page} of {Math.ceil(result.total/result.page_size)}</span>
        <button className="clinical-button" type="button" disabled={page*result.page_size>=result.total} onClick={()=>{setPage(page+1);focus.clear();}}>Next</button>
      </nav>}
    </>}
  </section>;
}
