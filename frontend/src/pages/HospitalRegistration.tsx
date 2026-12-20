import { useEffect, useRef, useState, type FormEvent } from 'react';
import { isAxiosError } from 'axios';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Check, ChevronDown, Eye, EyeOff, Hospital, Pencil, Pill, Search, Stethoscope, X } from 'lucide-react';
import { version } from '../../package.json';
import { useAuth } from '../context/AuthContext';
import { authApi, departmentApi } from '../services/api';

const steps = [
  ['Facility', 'Register your hospital', 'Tell us about your hospital or clinic. You can set up wards and beds after sign-in.'],
  ['Departments', 'Choose your departments', 'Select the services you offer. Your team will use these departments when assigning doctors.'],
  ['Administrator', 'Create your admin account', 'Use an individual work email. This account will manage staff and hospital settings.'],
];
const linkStyle = 'font-semibold text-sky-800 hover:underline';
const opd = 'Outpatient Department (OPD)';

function identifier(name: string, suffix: string) {
  const base = name.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').slice(0, 71).replace(/^-|-$/g, '');
  return (base || 'facility') + '-' + suffix;
}

function DepartmentPicker({ selected, change }: { selected: string[]; change: (values: string[]) => void }) {
  const [groups, setGroups] = useState<Record<string, string[]>>({});
  const [query, setQuery] = useState('');
  const [attempt, retry] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    setFailed(false);
    departmentApi.catalog().then(result => {
      if (!Object.values(result).flat().some(name => name !== opd)) throw Error();
      if (live) setGroups(result);
    }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [attempt]);
  const term = query.trim().toLowerCase();
  const visible = Object.entries(groups).map(([group, names]) => ({
    group, names: names.filter(name => name.toLowerCase().includes(term)),
  })).filter(group => group.names.length);
  const toggle = (name: string) => change(selected.includes(name) ? selected.filter(n => n !== name) : [...selected, name]);
  if (failed) return <div role="alert">Departments could not load. <button type="button" className="clinical-button" onClick={() => retry(n => n+1)}>Retry</button></div>;
  if (!Object.keys(groups).length) return <p role="status">Loading departments…</p>;
  return <div className="space-y-3">
    <div className="relative">
      <Search aria-hidden className="absolute left-3 top-4 text-slate-500" size={19}/>
      <input type="search" className="clinical-field pl-10" aria-label="Search departments" placeholder="Search departments" value={query}
        onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') e.preventDefault(); }}/>
    </div>
    <div className="flex flex-wrap items-center gap-4 text-sm">
      <strong className="mr-auto" aria-live="polite">{selected.length} selected</strong>
      <button type="button" className={linkStyle} disabled={!visible.length}
        onClick={() => change([...new Set([...selected,...visible.flatMap(g => g.names)])])}>{term ? 'Select matches' : 'Select all'}</button>
      <button type="button" className={linkStyle} disabled={!selected.length} onClick={() => change([])}>Clear all</button>
    </div>
    {!!selected.length && <div className="flex max-h-28 flex-wrap gap-2 overflow-auto">
      {selected.map(name => <button key={name} type="button" aria-label={'Remove '+name} onClick={() => toggle(name)}
        className="inline-flex max-w-full items-center gap-2 rounded-full bg-sky-100 px-3 py-2 text-left text-xs font-medium text-sky-950">
        {name}<X size={14} className="shrink-0" aria-hidden/></button>)}
    </div>}
    {!visible.length && <p role="status">No matching departments. Try a shorter name.</p>}
    {visible.map(({group,names},index) => <details key={group+Boolean(term)} open={!!term || index === 0} className="group rounded-xl border border-slate-200">
      <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-2 px-3 text-sm font-semibold">
        {group}<ChevronDown size={18} className="shrink-0 group-open:rotate-180" aria-hidden/>
      </summary>
      <div className="grid gap-2 p-2 pt-0 sm:grid-cols-2">
        {names.map(name => <label key={name} className={'flex min-h-12 cursor-pointer items-center gap-2 rounded-lg border p-2 text-sm '+
          (selected.includes(name) ? 'border-sky-600 bg-sky-50 text-sky-950' : 'border-slate-200 hover:bg-slate-50')}>
          <input className="h-4 w-4 shrink-0 accent-sky-700" type="checkbox" checked={selected.includes(name)} onChange={() => toggle(name)}/>{name}
        </label>)}
      </div>
    </details>)}
  </div>;
}

function PasswordField({label,value,change}: {label:string;value:string;change:(value:string)=>void}) {
  const [shown, show] = useState(false);
  return <div>
    <label className="block text-sm font-medium">{label}
      <input className="clinical-field pr-12" type={shown?'text':'password'} required minLength={8} maxLength={72}
        autoComplete="new-password" value={value} onChange={e=>change(e.target.value)}/>
    </label>
    <button type="button" className="relative -mt-11 ml-auto flex h-11 w-11 items-center justify-center text-slate-600"
      aria-label={(shown?'Hide ':'Show ')+label.toLowerCase()} onClick={()=>show(!shown)}>
      {shown?<EyeOff size={19}/>:<Eye size={19}/>}
    </button>
  </div>;
}

export function HospitalRegistration() {
  const {login} = useAuth();
  const navigate = useNavigate();
  const heading = useRef<HTMLHeadingElement>(null);
  const [step, setStep] = useState(0);
  const [name, setName] = useState('');
  const [suffix] = useState(() => crypto.randomUUID().slice(0,8));
  const slug = identifier(name,suffix);
  const [pharmacy, setPharmacy] = useState<boolean>();
  const [departments, setDepartments] = useState<string[]>([]);
  const [admin, setAdmin] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [error, setError] = useState('');
  const [progress, setProgress] = useState('');
  const busy = useRef(false);
  const varied = new Set(password.toLowerCase()).size >= 8;
  const strength = password.trim().length < 8 ? 0 : !varied || password.length < 12 ? 1 : password.length < 16 ? 2 : 3;
  useEffect(() => { heading.current?.focus({preventScroll:true}); window.scrollTo(0,0); }, [step]);
  function go(next: number) { setError(''); setStep(next); }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy.current) return;
    if (name.trim().length < 2) return setError('Enter a hospital or clinic name with at least two characters.');
    if (pharmacy === undefined) return setError('Choose whether you have an in-house pharmacy.');
    if (step === 0) return go(1);
    if (!departments.some(n => n !== opd)) return setError('Choose at least one department other than OPD, such as General Medicine.');
    if (step === 1) return go(2);
    if (admin.trim().length < 2) return setError('Enter the administrator’s full name.');
    if (new TextEncoder().encode(password).length > 72 || password.trim().length < 8)
      return setError('Use at least 8 characters and no more than 72 bytes for your password.');
    if (password !== confirmation) return setError('The passwords do not match. Please confirm your password.');
    busy.current = true;
    setProgress('Creating your workspace…');
    setError('');
    try {
      await authApi.registerHospital({hospital_name:name.trim(),slug,departments,has_inhouse_pharmacy:pharmacy,
        admin_name:admin.trim(),admin_email:email.trim(),admin_password:password});
    } catch (failure) {
      const status = isAxiosError(failure) ? failure.response?.status : undefined;
      setError(status === 409 ? 'This workspace ID or email is already registered. Try signing in or check your details.'
        : status === 422 ? 'Check your facility name, departments, administrator name and work email.'
        : status === 429 ? 'Too many requests. Wait a few minutes before trying again.'
        : 'Registration could not be confirmed. Try administrator sign-in before submitting again.');
      setProgress('');
      busy.current = false;
      return;
    }
    setProgress('Hospital registered. Signing you in…');
    setPassword(''); setConfirmation('');
    try {
      await login(email.trim(),password,'hospital-admin');
      navigate('/',{replace:true});
    } catch {
      navigate('/login/hospital-admin',{replace:true,state:{registered:true}});
    }
  }
  return <main className="clinical-auth min-h-screen bg-slate-100 text-slate-900 sm:p-6 lg:grid lg:place-items-center lg:p-10">
    <div className="mx-auto grid w-full grid-cols-1 max-w-5xl overflow-clip bg-white sm:rounded-3xl sm:shadow-xl sm:shadow-slate-900/10 lg:grid-cols-[32%_1fr]">
      <aside className="relative isolate overflow-hidden bg-slate-950 px-5 py-5 text-white lg:p-8">
        <div className="flex items-center gap-3 font-semibold"><span className="rounded-xl bg-sky-800 p-2"><Stethoscope size={21} aria-hidden/></span>
          HMS Platform <span className="ml-auto text-xs text-sky-200">v{version}</span></div>
        <p className="mt-12 hidden text-2xl font-semibold tracking-tight lg:block">Set up your workspace</p>
        <ol aria-label="Registration progress" className="mt-5 grid grid-cols-3 gap-1 lg:mt-8 lg:grid-cols-1 lg:gap-6">
          {steps.map(([title],i)=><li key={title} aria-current={i===step?'step':undefined}
            className={'flex flex-col items-center gap-2 text-xs font-medium lg:flex-row lg:gap-3 lg:text-base '+(i===step?'text-white':'text-slate-300')}>
            <span className={'grid h-8 w-8 place-items-center rounded-full text-sm font-bold '+(i===step?'bg-sky-200 text-slate-950 ring-4 ring-sky-300/15':i<step?'bg-emerald-300 text-emerald-950':'border border-slate-500')}>
              {i<step?<Check size={17} aria-label="Complete"/>:i+1}
            </span>{title}
          </li>)}
        </ol>
        <svg viewBox="0 0 320 190" aria-hidden className="absolute inset-x-0 bottom-0 -z-10 hidden w-full text-sky-400/40 lg:block" fill="none" stroke="currentColor" strokeWidth="1.6">
          <circle cx="158" cy="143" r="135" fill="#082f49" stroke="none"/>
          <path d="M0 175h320M30 175V89h73V45h114v44h73v86M103 89v86m114-86v86M139 175v-36h42v36m-21 0v-36M126 45V26h68v19"/>
          <path d="M154 59h12v10h10v12h-10v10h-12V81h-10V69h10z" fill="#7dd3fc"/>
          {[46,74,122,151,180,230,258].map(x=><path key={x} d={`M${x} 104h15v13h-15z`}/>)}
          {[46,74,230,258].map(x=><path key={x} d={`M${x} 134h15v13h-15z`}/>)}
        </svg>
      </aside>
      <form onSubmit={submit} onChange={()=>setError('')} className="flex min-w-0 flex-col lg:min-h-[620px]">
        <div className="flex-1 space-y-6 px-5 py-6 sm:p-9">
          <header>
            <p className="text-xs font-bold uppercase tracking-widest text-sky-800">Step {step+1} of 3</p>
            <h1 ref={heading} tabIndex={-1} className="mt-2 text-2xl font-semibold tracking-tight outline-none sm:text-3xl">{steps[step][1]}</h1>
            <p className="mt-2 text-sm leading-6 text-slate-600">{steps[step][2]}</p>
          </header>
          {step===0 && <>
            <div><label className="text-sm font-medium">Hospital or clinic name
              <input className="clinical-field" autoComplete="organization" placeholder="e.g. Lakeside Family Clinic" required minLength={2} maxLength={255} value={name} onChange={e=>setName(e.target.value)}/>
            </label>
            <p className="mt-2 break-all text-xs text-slate-600">{name.trim()?'Workspace ID · '+slug:'We’ll generate a workspace ID from this name.'}</p></div>
            <fieldset>
              <legend className="text-sm font-medium">Do you have an in-house pharmacy?</legend>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                {[false,true].map(value=>{
                  const Icon=value?Pill: Hospital;
                  return <label key={String(value)} className={'cursor-pointer rounded-xl border p-4 transition-colors '+(pharmacy===value?'border-sky-600 bg-sky-50 ring-1 ring-sky-600':'border-slate-300 hover:border-sky-500')}>
                    <span className="flex items-center justify-between"><Icon className="text-sky-800" size={21} aria-hidden/>
                      <input type="radio" name="pharmacy" className="h-4 w-4 accent-sky-700" checked={pharmacy===value} onChange={()=>setPharmacy(value)}/></span>
                    <strong className="mt-3 block text-sm">{value?'Yes, in-house':'No, external'}</strong>
                    <span className="mt-1 block text-sm text-slate-600">{value?'Track stock and dispense medicines here.':'Write prescriptions without stock alerts.'}</span>
                  </label>;
                })}
              </div>
            </fieldset>
          </>}
          {step===1 && <DepartmentPicker selected={departments} change={next=>{setDepartments(next);setError('');}}/>}
          {step===2 && <fieldset disabled={!!progress} className="min-w-0 space-y-4">
            <div className="space-y-2 rounded-xl bg-slate-100 p-4 text-sm">
              {[name.trim()+' · '+(pharmacy?'In-house pharmacy':'External pharmacy'),departments.join(', ')].map((text,i)=>
                <div key={i} className="flex items-start justify-between gap-2"><span className="break-words [overflow-wrap:anywhere]">{text}</span>
                  <button type="button" className={linkStyle+' flex shrink-0 items-center gap-1'} aria-label={'Edit '+steps[i][0]} onClick={()=>go(i)}><Pencil size={14}/>Edit</button></div>)}
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="text-sm font-medium">Administrator name<input className="clinical-field" autoComplete="name" required minLength={2} maxLength={255} value={admin} onChange={e=>setAdmin(e.target.value)}/></label>
              <label className="text-sm font-medium">Work email<input className="clinical-field" type="email" autoComplete="email" required maxLength={254} value={email} onChange={e=>setEmail(e.target.value)}/></label>
              <PasswordField label="Password" value={password} change={setPassword}/>
              <PasswordField label="Confirm password" value={confirmation} change={setConfirmation}/>
            </div>
            <div className="flex gap-1" aria-hidden>{[1,2,3].map(i=><div key={i} className={'h-1 flex-1 rounded '+(strength<i?'bg-slate-200':strength===1?'bg-amber-500':'bg-emerald-600')}/>)}</div>
            <p className="text-xs text-slate-600" aria-live="polite">{['Use at least 8 characters.', 'Try a longer, more varied password.', 'Good password length and variety.', 'Strong length and variety.'][strength]} Choose a unique password.</p>
          </fieldset>}
        </div>
        <footer className="sticky bottom-0 border-t border-slate-200 bg-white px-5 py-4 sm:px-9">
          {error && <p role="alert" className="mb-3 text-sm text-rose-800">{error}</p>}
          {progress && <p role="status" className="mb-3 text-sm text-sky-800">{progress}</p>}
          <div className="flex items-center justify-between gap-2">
            {step>0?<button type="button" disabled={!!progress} className="clinical-button" onClick={()=>go(step-1)}><ArrowLeft size={16} aria-hidden/>Back</button>
              :<Link className={linkStyle+' text-sm'} to="/login">Sign in instead</Link>}
            <button className="clinical-primary" disabled={!!progress} type="submit">{step===2?'Create workspace':'Continue'}<ArrowRight size={17} aria-hidden/></button>
          </div>
          {step===2 && !progress && <Link to="/login/hospital-admin" className={linkStyle+' mt-3 block text-center text-sm'}>Already registered? Sign in</Link>}
        </footer>
      </form>
    </div>
  </main>;
}
