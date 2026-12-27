import { PasswordRules, passwordPolicy } from '../components/PasswordRules';
import { EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { AppointmentSettings } from '../components/appointments/AppointmentSettings';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Navigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import api, { departmentApi } from '../services/api';

const categories = {
  DOCTOR: 'Doctor', NURSE: 'Nurse', WARD_ATTENDANT: 'Ward attendant', HOUSEKEEPING: 'Housekeeping',
  PHARMACIST: 'Pharmacist', LAB_TECHNICIAN: 'Lab technician', RADIOLOGIST: 'Radiologist',
  BILLING_CLERK: 'Billing clerk', FRONT_DESK: 'Front desk', OTHER: 'Other staff',
};
type Category = keyof typeof categories;
const assignments: Record<Exclude<Category,'DOCTOR'>, string[]> = {
  BILLING_CLERK: ['Billing','Cashier','Insurance & TPA'],
  FRONT_DESK: ['Reception','Registration','Appointments'],
  NURSE: ['OPD','IPD','ICU','Emergency','Operating theatre','Ward'],
  PHARMACIST: ['Pharmacy','IPD Pharmacy','OPD Pharmacy'],
  LAB_TECHNICIAN: ['Laboratory','Pathology','Biochemistry','Microbiology'],
  RADIOLOGIST: ['Radiology','Diagnostic imaging'],
  WARD_ATTENDANT: ['General ward','ICU','Private ward'],
  HOUSEKEEPING: ['Housekeeping','Facility management'],
  OTHER: ['Administration','HR','Maintenance'],
};

type Member = {
  archived_at?: string; archive_reason?: string; separation_date?: string; deactivation_reason?: string;
  id: string; full_name: string; staff_code: string | null; category: Category;
  department: string | null; desk_collect?: boolean; desk_print?: boolean; has_account: boolean; email?: string; last_login?: string; is_active: boolean;
};

function accountStatus(m: Member) {
  return m.archived_at ? 'Archived' : !m.has_account ? 'Directory only' : m.is_active ? 'Active' : 'Inactive';
}

export function StaffDirectory() {
  const { user } = useAuth();
  return user?.role === 'HOSPITAL_ADMIN' ? <Roster /> : <Navigate to="/" replace />;
}

function Roster() {
  const [rows, setRows] = useState<Member[]>([]);
  const [departments, setDepartments] = useState<string[]>([]);
  const [filter, setFilter] = useState('');
  const [search, setSearch] = useState('');
  const [unit, setUnit] = useState('');
  const [state, setState] = useState('current');
  const [editor, setEditor] = useState<Member | 'new' | null>(null);
  const [category, setCategory] = useState<Category>('DOCTOR');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  async function load() {
    setLoading(true);
    try {
      const [staff, choices] = await Promise.all([api.get<Member[]>('/staff'), departmentApi.specialties()]);
      setRows(staff.data);
      setDepartments(choices);
    }
    catch { setMessage('Could not load the staff directory.'); }
    finally { setLoading(false); }
  }
  useEffect(() => { void load(); }, []);

  const [enableLogin, setEnableLogin] = useState(true);
  const editing = editor && editor !== 'new' ? editor : null;
  const [activity,showActivity]=useState<Member|null>(null);
  const [employment,setEmployment]=useState<Member|null>(null);
  const [account, manage] = useState<Member | null>(null);
  const loginLabel = category === 'FRONT_DESK' ? 'Front Desk' : categories[category];
  const canProvision = ['NURSE','PHARMACIST','LAB_TECHNICIAN','RADIOLOGIST','BILLING_CLERK','FRONT_DESK'].includes(category) && !editing?.has_account;
  const showCredentials = (!editing && category === 'DOCTOR') || (canProvision && enableLogin);
  const [draftUnit, setDraftUnit] = useState('');
  const [customUnit,setCustomUnit] = useState(false);
  const [dirty, setDirty] = useState(false);
  function open(member: Member | 'new') {
    manage(null); setEnableLogin(member === 'new' && filter === 'FRONT_DESK');
    setCategory(member === 'new' ? (filter || 'DOCTOR') as Category : member.category);
    setCustomUnit(member !== 'new' && member.category !== 'DOCTOR' && !!member.department && !assignments[member.category].includes(member.department));
    setDirty(false);
    setDraftUnit(member === 'new' ? '' : member.department ?? '');
    setEditor(member);
    setMessage('');
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    if (showCredentials && !passwordPolicy(String(fields.get('password') || '')).valid) {
      setMessage('Check the initial password requirements.');
      return;
    }
    const details = {
      full_name: String(fields.get('full_name')).trim(), staff_code: String(fields.get('staff_code') || '').trim() || undefined,
      department: String(fields.get('department') || '').trim() || null,
    };
    setBusy(true);
    setMessage('');
    try {
      const payload = { ...details, ...(showCredentials
        ? { email: fields.get('email'), password: fields.get('password') } : {}) };
      const result = editing ? await api.put('/staff/' + editing.id, payload)
        : await api.post('/staff', { ...payload, category });
      setEditor(null);
      setMessage((canProvision && enableLogin ? loginLabel + ' account created. Use Staff sign-in.' : 'Staff details saved.') + (result.data?.staff_code ? ' Staff ID ' + result.data.staff_code : ''));
      await load();
    } catch (error: any) {
      const detail = error.response?.data?.detail;
      setMessage(typeof detail === 'string' ? detail : 'Could not save. Check the form and retry.');
    } finally { setBusy(false); }
  }

  const units = [...new Set(rows.flatMap(m=>m.department ? [m.department] : []))].sort();
  const query = search.trim().toLowerCase();
  const visible = rows.filter(m =>
    (!filter || m.category === filter) &&
    (state==='current' ? !m.archived_at && accountStatus(m)!=='Inactive' : !state || accountStatus(m) === state) &&
    (!unit || m.department === unit) &&
    (!query || [m.full_name, m.staff_code, m.email].some(v=>v?.toLowerCase().includes(query))));
  const review = (m: Member) => m.category !== 'DOCTOR' && !!m.department &&
    departments.includes(m.department) && !assignments[m.category]?.includes(m.department);
  const showSchedules = (editor ? category === 'DOCTOR' : filter === 'DOCTOR');
  const needsUnit = category === 'NURSE' || category === 'WARD_ATTENDANT';
  const options = Object.entries(categories).map(([key, label]) => <option key={key} value={key}>{label}</option>);
  const input = 'clinical-field';
  return <section className="space-y-4">
    <header className="clinical-pagebar">
      <h2 className="text-2xl font-bold">Doctors &amp; Staff</h2>
      <button className="clinical-primary" disabled={busy} onClick={() => open('new')}>Add staff member</button>
    </header>
    {!editor && <dl className="grid grid-cols-2 gap-3 lg:grid-cols-5" aria-label="All hospital staff">
      {['Total staff','Active','Inactive','Directory only','Archived'].map(label=>
        <div className="clinical-surface px-4 py-3" key={label}>
          <dt className="text-sm text-slate-600">{label}</dt>
          <dd className="text-xl font-semibold tabular-nums">{loading?'...':label==='Total staff'?rows.length:rows.filter(m=>accountStatus(m)===label).length}</dd>
        </div>)}
    </dl>}
    {!editor && !filter && <button className="clinical-button" onClick={()=>setFilter('DOCTOR')}>View doctors and schedules</button>}
    {showSchedules && <AppointmentSettings />}
    {message && <p role="status">{message}</p>}
    {activity && <StaffActivity member={activity} close={()=>showActivity(null)} refresh={()=>{
      showActivity(null);setMessage('Login email updated. Previous sessions ended.');void load();
    }}/>}
    {employment && <EmploymentDialog member={employment} close={()=>setEmployment(null)}
      saved={msg=>{setEmployment(null);setMessage(msg);void load()}}/>}
    {account && <AccountDrawer key={account.id} member={account} close={()=>manage(null)}
      saved={msg=>{manage(null);setMessage(msg);void load()}}/>}
    {editor && <form key={editing?.id || 'new'} onSubmit={save} onChange={e=>{
      const values = new FormData(e.currentTarget);
      const target = e.target as HTMLSelectElement;
      if (category !== 'DOCTOR' && target.id === 'staff-unit-choice') {
        values.set('department',target.value === '__custom' ? (editing?.department && !assignments[category].includes(editing.department) ? editing.department : '') : target.value);
      }
      setDraftUnit(String(values.get('department') || ''));
      setDirty(!editing || ['department','staff_code','full_name'].some(k=>
        String(values.get(k) || '').trim() !== (editing[k as 'department'|'staff_code'|'full_name'] ?? '')) ||
        !!values.get('email') || !!values.get('password'));
    }} className="clinical-surface grid gap-3 p-4 sm:grid-cols-2">
      <label>Category<select className={input} disabled={!!editing} value={category} onChange={e => { setCustomUnit(false); setCategory(e.target.value as Category); setEnableLogin(e.target.value === 'FRONT_DESK'); setMessage(''); }}>{options}</select></label>
      <label>Hospital staff ID<input className={input} name="staff_code" placeholder={editing?.staff_code || "Auto-generated on save"} maxLength={64} defaultValue={editing?.staff_code ?? ''} />
        <small>{editing?.staff_code?'Leave blank to keep the saved ID.':'Leave blank for an automatic ID or enter an existing employee ID.'}</small></label>
      <label>Full name<input className={input} name="full_name" required minLength={2} maxLength={255} defaultValue={editing?.full_name} /></label>
      {category === 'DOCTOR' ? <label>Department (required)<select key={editing?.id || 'doctor'} className={input} name="department" required
        defaultValue={departments.includes(editing?.department ?? '') ? editing?.department ?? '' : ''}>
        <option value="">Choose a department</option>{departments.map(name => <option key={name}>{name}</option>)}
      </select></label> : <div key={"unit-"+category}>
        <label>{category==='WARD_ATTENDANT'?'Ward assignment':category==='NURSE'?'Care unit':'Operational department'} {needsUnit?'(required)':'(optional)'}
          <select id="staff-unit-choice" className={input} name={customUnit?undefined:'department'}
            required={needsUnit} onChange={e=>setCustomUnit(e.target.value==='__custom')}
            defaultValue={customUnit?'__custom':editing ? editing.department ?? '' : needsUnit || category==='OTHER' ? '' : assignments[category][0]}>
            <option value="">{needsUnit?'Choose a unit':'Unassigned'}</option>
            {assignments[category].map(v=><option key={v} value={v}>{v}</option>)}
            <option value="__custom">Custom assignment</option>
          </select>
        </label>
        {customUnit && <label className="mt-2 block">Custom assignment
          <input className={input} name="department" required pattern={'.*\\S.*'} maxLength={100}
            autoComplete="off" defaultValue={editing?.department && !assignments[category].includes(editing.department) ? editing.department : ''}/>
        </label>}
        <p className="text-sm text-slate-600">Choose a listed unit or select Custom assignment. Access follows the staff category.</p>
        {editing && review({...editing,department:draftUnit.trim()}) && <p className="text-sm text-amber-800">Review this clinical assignment. Keep it if intentional.</p>}
      </div>}
      {canProvision && <div className="rounded-xl border border-sky-200 bg-sky-50 p-4 sm:col-span-2">
        <label className="flex items-center gap-2 font-semibold text-sky-900">
          <input type="checkbox" className="h-5 w-5 accent-sky-700" checked={enableLogin}
            onChange={e=>{setEnableLogin(e.target.checked);setMessage('');}}/>
          Enable {loginLabel} login
        </label>
        <p className="mt-1 text-sm text-slate-700">{enableLogin
          ? 'This person will use Staff sign-in with ' + loginLabel + ' permissions.'
          : 'Directory only. You can enable sign-in later by editing this entry.'}</p>
      </div>}
      {showCredentials && <fieldset key={category} className="min-w-0 space-y-3 sm:col-span-2">
        <label className="block">{canProvision ? 'Staff' : 'Doctor'} sign-in email
          <input className={input} type="email" name="email" autoComplete="off" required />
        </label>
        <InitialPassword />
      </fieldset>}
      {dirty && <p className="sm:col-span-2 text-sm font-semibold text-amber-800" role="status">Unsaved changes</p>}
      <div className="flex gap-4"><button className="clinical-primary" disabled={busy}>{canProvision && enableLogin ? 'Save & create account' : 'Save'}</button>
        <button type="button" disabled={busy} onClick={() => setEditor(null)}>Cancel</button></div>
    </form>}
    <div className="clinical-surface grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-4">
    <label>Search staff<input type="search" className={input} placeholder="Name, email or staff ID" value={search} onChange={e=>setSearch(e.target.value)}/></label>
    <label>View category<select className={input} value={filter} onChange={e => setFilter(e.target.value)}>
      <option value="">All staff</option>{options}</select></label>
    <label>Department or unit<select className={input} value={unit} onChange={e=>setUnit(e.target.value)}>
      <option value="">All assignments</option>{units.map(v=><option key={v}>{v}</option>)}</select></label>
    <label>Account status<select className={input} value={state} onChange={e=>setState(e.target.value)}>
      <option value="current">Current staff</option><option value="">All accounts</option>{['Active','Inactive','Directory only','Archived'].map(v=><option key={v}>{v}</option>)}</select></label>
    <div className="col-span-full flex items-center justify-between text-sm">
      <span aria-live="polite">{visible.length} of {rows.length} staff</span>
      <button className="font-semibold text-sky-800" onClick={()=>{setSearch('');setFilter('');setUnit('');setState('')}}>Clear filters</button>
    </div>
    </div>
    <div className="clinical-surface overflow-x-auto"><table className="clinical-table min-w-[38rem]">
      <thead className="bg-slate-50"><tr>{['Name','Category','Hospital staff ID','Department or unit','Account','Last sign-in (IST)','Actions'].map(h => <th className="p-3" key={h}>{h}</th>)}</tr></thead>
      <tbody>{visible.map(m => <tr key={m.id} className="border-t">
        <td className="p-3">{m.full_name}</td><td>{categories[m.category]}</td><td>{m.staff_code ?? 'Awaiting ID'}</td>
        <td>{m.department ?? 'Unassigned'}{review(m) && <small className="block text-amber-800">Review assignment</small>}</td><td><StatusPill tone={m.has_account && m.is_active ? 'positive' : 'neutral'}>{accountStatus(m)}</StatusPill>
          {m.archived_at && <small className="block">{m.archive_reason} · {m.separation_date}</small>}
          {m.category==='FRONT_DESK' && m.has_account && m.is_active && <div className="text-xs font-medium text-sky-800">{[m.desk_collect && 'Collect',m.desk_print && 'Print'].filter(Boolean).join(' · ') || 'Reception only'}</div>}
          {m.has_account && <div className="max-w-56 break-words text-sm text-slate-600">{m.email}</div>}
        </td>
        <td>{!m.has_account ? 'N/A' : m.last_login ? new Date(m.last_login).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'short'}) : 'Never signed in'}</td>
        <td>{!m.archived_at && <><button disabled={busy} className="min-h-11 rounded-lg px-2 text-sky-800 hover:bg-sky-50" onClick={() => open(m)}>Edit</button>{m.has_account && <button className="clinical-button" disabled={busy} onClick={()=>{setEditor(null);manage(m);setMessage('')}}>Manage login</button>}</>}
          <button disabled={busy} className="clinical-button" onClick={()=>showActivity(m)}>Activity</button>
          <button disabled={busy} className="min-h-11 px-3 font-semibold text-sky-800" onClick={()=>{setEditor(null);setEmployment(m)}}>{m.archived_at?'Restore':'Archive'}</button></td>
      </tr>)}</tbody>
    </table></div>
    {loading ? <Skeleton label="Loading staff" /> : !visible.length && <EmptyState title="No staff listed in this view" />}
  </section>;
}

function InitialPassword({label='Initial password'}:{label?:string}) {
  const [password, setPassword] = useState('');
  return <div className="space-y-2 sm:col-span-2">
    <label>{label}<input className="clinical-field" type="password" name="password"
      value={password} onChange={e=>setPassword(e.target.value)} aria-describedby="password-rules"
      autoComplete="new-password" required /></label>
    <PasswordRules password={password}/>
  </div>;
}

function AccountDrawer({member:m,close,saved}:{member:Member;close:()=>void;saved:(message:string)=>void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [mode,setMode] = useState<'main'|'reset'|'review'|'disable'>('main');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const desk = m.category==='FRONT_DESK';
  const review = mode==='review';
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  function back(){setMode('main');setError('')}
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const action=(e.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
    if(!action || busy)return;
    const fields=new FormData(e.currentTarget);
    const password=String(fields.get('password')||'');
    if(action==='reset' && (!passwordPolicy(password).valid || password!==fields.get('confirm'))){
      setError('Enter matching passwords that meet all requirements.');return;
    }
    const rights={desk_collect:fields.has('collect'),desk_print:fields.has('print')};
    const titles:Record<string,string>={cashier:'Save cashier permissions',reset:'Reset password',deactivate:'Deactivate login and end active sessions',reactivate:'Reactivate login'};
    const details=desk && action==='reactivate' ? '\nCollect payments: '+(rights.desk_collect?'Yes':'No')+' · Print: '+(rights.desk_print?'Yes':'No') : '';
    if(!window.confirm(titles[action]+' for '+m.full_name+' ('+m.email+')?'+details))return;
    setBusy(true);setError('');
    try{
      const path='/staff/'+m.id;
      if(action==='cashier') await api.put(path+'/cashier',rights);
      else await api.put(path+'/account',{action,...(action==='reset'?{password}:{}),...(action==='deactivate'?{reason:fields.get('reason')}:{}),...(desk && action==='reactivate'?{cashier_review:rights}:{})});
      const messages:Record<string,string>={cashier:'Cashier permissions saved. Refresh Appointments & Visits.',reset:'Password reset. Previous sessions ended.',deactivate:'Login deactivated. Find this account under Inactive.',reactivate:'Login reactivated. The employee can sign in again.'};
      saved(messages[action]);
    }catch{setError('Update failed. Close this panel and refresh the directory before retrying.')}
    finally{setBusy(false)}
  }
  return <dialog ref={dialog} aria-labelledby="login-title" onCancel={e=>{e.preventDefault();if(!busy)close()}}
    className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-md overflow-y-auto bg-white text-slate-900 shadow-2xl backdrop:bg-slate-950/40">
    <header className="flex items-center justify-between border-b p-5">
      <h2 id="login-title" className="text-xl font-bold">Manage login</h2>
      <button disabled={busy} className="clinical-button" onClick={close}>Close</button>
    </header>
    <div className="space-y-5 p-5">
      <div className="space-y-1 rounded-xl bg-slate-50 p-4 text-sm">
        <StatusPill tone={m.is_active?'positive':'neutral'}>{accountStatus(m)}</StatusPill>
        <h3 className="text-lg font-semibold">{m.full_name}</h3>
        <p>{categories[m.category]} · {m.department || 'Unassigned'} · {m.staff_code || 'Awaiting ID'}</p>
        <p className="break-all">{m.email}</p>
        <p className="text-slate-600">{m.last_login?'Last sign-in '+new Date(m.last_login).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})+' IST':'Never signed in'}</p>
      </div>
      {!m.is_active && <div className="rounded-xl bg-amber-50 p-4 text-sm text-amber-900">
        Sign-in is disabled. {m.deactivation_reason && <strong>{m.deactivation_reason}. </strong>}Resetting the password leaves this account inactive.
        {desk && <p className="mt-2">Suspended permissions · Collection {m.desk_collect?'on':'off'} · Printing {m.desk_print?'on':'off'}</p>}
      </div>}
      {mode==='disable' ? <form onSubmit={submit} className="space-y-3">
        <p>Disable sign-in and end active sessions. The employee remains in the directory.</p>
        <label className="block">Deactivation reason<select required className="clinical-field" name="reason">
          <option value="">Choose a reason</option>{['Leave','Access suspended','Role change','Other'].map(v=><option key={v}>{v}</option>)}
        </select></label>
        <button className="clinical-primary" value="deactivate" disabled={busy}>Confirm deactivation</button>
        <button type="button" disabled={busy} className="ml-3" onClick={back}>Cancel</button>
      </form> : mode==='reset' ? <form className="space-y-3" onSubmit={submit}>
        <InitialPassword label="New password"/>
        <label className="block">Confirm password<input required type="password" name="confirm" autoComplete="new-password" className="clinical-field"/></label>
        <button disabled={busy} className="clinical-primary" value="reset">Save new password</button>
        <button disabled={busy} type="button" className="ml-3" onClick={back}>Cancel</button>
      </form> : <>
        {desk && (m.is_active || review) && <form className="space-y-4 rounded-xl border border-sky-100 bg-sky-50 p-4" onSubmit={submit}>
          <h3 className="font-semibold">{review?'Review cashier permissions':'OPD cashier access'}</h3>
          <p className="text-sm">{review?'Choose which permissions to restore. Leave both unchecked for reception only.':'Refunds, discounts, settings and financial reports stay restricted.'}</p>
          <label className="flex items-center gap-3"><input type="checkbox" name="collect" defaultChecked={!review && m.desk_collect}/>Collect payments and see own daily receipts total</label>
          <label className="flex items-center gap-3"><input type="checkbox" name="print" defaultChecked={!review && m.desk_print}/>Print invoices and receipts</label>
          {review && <label className="flex gap-3 border-t pt-3"><input type="checkbox" required/>I reviewed access for this employee</label>}
          <button className="clinical-primary" disabled={busy} value={review?'reactivate':'cashier'}>{review?'Confirm reactivation':'Save cashier permissions'}</button>
          {review && <button disabled={busy} className="ml-3" type="button" onClick={back}>Cancel</button>}
        </form>}
        {!review && <form className="flex flex-wrap gap-3 border-t pt-4" onSubmit={submit}>
          <button type="button" disabled={busy} className="clinical-button" onClick={()=>{setError('');setMode('reset')}}>Reset password</button>
          {m.is_active ? <button type="button" className="clinical-button" disabled={busy} onClick={()=>setMode('disable')}>Deactivate</button> : desk ? <button type="button" disabled={busy} className="clinical-primary" onClick={()=>{setError('');setMode('review')}}>Review & reactivate</button>
            : <button disabled={busy} className="clinical-button" value="reactivate">Reactivate</button>}
        </form>}
      </>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </div>
  </dialog>
}

function EmploymentDialog({member,close,saved}:{member:Member;close:()=>void;saved:(message:string)=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const restore=!!member.archived_at;
  const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Kolkata'}).format(new Date());
  useEffect(()=>{
    const el=ref.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  async function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(busy)return;
    const fields=new FormData(event.currentTarget);
    setBusy(true);
    try{
      await api.put('/staff/'+member.id+'/employment',restore?{action:'restore'}:{
        action:'archive',reason:fields.get('reason'),separation_date:fields.get('day')
      });
      saved(restore?(member.has_account?'Employee restored. Select Inactive to review and reactivate login.':'Directory entry restored.'):'Employee archived. Select Archived to review or restore.');
    }catch{setError('Unable to update employment. Check the date and refresh the staff directory.')}
    finally{setBusy(false)}
  }
  return <dialog ref={ref} aria-labelledby="employment-heading" onCancel={e=>{e.preventDefault();if(!busy)close()}}
    className="m-auto w-[94vw] max-w-md rounded-2xl p-6 text-slate-900 shadow-xl backdrop:bg-slate-950/40">
    <form onSubmit={submit} className="space-y-4">
      <h3 id="employment-heading" className="text-xl font-bold">{restore?'Restore employee':'Archive employee'}</h3>
      <div className="rounded-xl bg-slate-50 p-3"><strong>{member.full_name}</strong>
        <p>{categories[member.category]} · {member.staff_code || 'Awaiting ID'}</p>
        <p className="break-all text-sm">{member.email || 'Directory only'}</p>
      </div>
      {restore ? <>
        <p>{member.archive_reason} · Separated {member.separation_date}</p>
        <p>{member.has_account?'The login will remain inactive. Cashier access stays off until separately approved.':'This restores the directory entry without creating a login.'}</p>
      </> : <>
        <p className="rounded-lg bg-amber-50 p-3 text-amber-950">Archiving takes effect immediately. {member.has_account?'Sign-in, active sessions and cashier access will be disabled. ':''}Historical records stay linked. Check outstanding work and reassign scheduled appointments first.</p>
        <label className="block">Separation reason<select className="clinical-field" name="reason" required>
          <option value="">Choose a reason</option>{['Resigned','Retired','Contract ended','Transferred','Other'].map(v=><option key={v}>{v}</option>)}
        </select></label>
        <label className="block">Separation date (IST)<input className="clinical-field" type="date" name="day" max={today} defaultValue={today} required/></label>
      </>}
      {error && <p role="alert">{error}</p>}
      <div className="flex gap-2">
        <button type="button" className="clinical-button" disabled={busy} onClick={close}>Cancel</button>
        <button className="clinical-primary" disabled={busy}>{restore?'Confirm restoration':'Confirm archive'}</button>
      </div>
    </form>
  </dialog>
}

type ActivityPage = {
  items: {at:string; actor:string; label:string; detail:string}[];
  more:boolean; last_failure:string|null; email_enabled:boolean;
};

function activityTime(value:string) {
  return new Date(value).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'medium'})+' IST';
}

function StaffActivity({member,close,refresh}:{member:Member;close:()=>void;refresh:()=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  const [history,setHistory]=useState<ActivityPage>();
  const [page,setPage]=useState(1);
  const [revision,reload]=useState(0);
  const [busy,setBusy]=useState(false);
  const [failed,setFailed]=useState(false);
  const [notice,setNotice]=useState('');
  const [emailMode,setEmailMode]=useState(false);
  const [address,setAddress]=useState('');
  const root='/staff/'+member.id;
  const active=member.has_account && member.is_active && !member.archived_at;
  useEffect(()=>{
    const el=ref.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  useEffect(()=>{
    let current=true;
    setHistory(undefined);setFailed(false);
    api.get<ActivityPage>(root+'/activity',{params:{page}}).then(({data})=>{
      if(current)setHistory(data);
    }).catch(()=>{if(current)setFailed(true)});
    return ()=>{current=false};
  },[page,revision,root]);
  async function revoke(){
    if(busy || !window.confirm('End all sessions for '+member.full_name+'? Unsaved changes may be lost. They can sign in again.'))return;
    setBusy(true);setNotice('');
    try{
      await api.put(root+'/account',{action:'revoke'});
      setPage(1);reload(n=>n+1);setNotice('Sessions ended. Login remains active.');
    }catch{setNotice('Could not end sessions. Refresh and check the employee status.')}
    finally{setBusy(false)}
  }
  async function changeEmail(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    const form=event.currentTarget;
    const values=new FormData(form);
    if(busy)return;
    const email=address || String(values.get('email')).trim();
    if(address && !window.confirm('Change the login email for '+member.full_name+' and end all sessions?'))return;
    setBusy(true);setNotice('');
    try{
      await api.put(root+'/email',{email,password:values.get('password'),...(address?{code:values.get('code')}:{})});
      form.reset();
      if(address){refresh();return}
      setAddress(email);setNotice('Code sent to the new address. It expires in 10 minutes. Re-enter your administrator password to confirm.');
    }catch(err:any){
      const detail=err.response?.data?.detail;
      setNotice(typeof detail==='string'?detail:'Unable to update email. Check your details and retry.');
    }finally{setBusy(false)}
  }
  return <dialog ref={ref} aria-labelledby="activity-heading" onCancel={e=>{e.preventDefault();if(!busy)close()}}
    className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-lg overflow-y-auto bg-white text-slate-900 shadow-2xl backdrop:bg-slate-950/40">
    <header className="sticky top-0 flex items-center justify-between gap-3 border-b bg-white p-5">
      <div><h3 id="activity-heading" className="text-xl font-bold">Account activity</h3>
        <p className="text-sm">{member.full_name} · {categories[member.category]}</p></div>
      <button className="clinical-button" disabled={busy} onClick={close}>Close</button>
    </header>
    <div className="space-y-4 p-5">
      <div className="space-y-2 rounded-xl bg-slate-50 p-4 text-sm">
        <strong>{accountStatus(member)}</strong> · {member.staff_code || 'Awaiting ID'}
        {member.has_account && <p>{member.last_login?'Last sign-in '+activityTime(member.last_login):'Never signed in'}</p>}
        {history?.last_failure && <p className="rounded-lg bg-amber-50 p-2 text-amber-900">Latest failed sign-in within 24 hours · {activityTime(history.last_failure)}</p>}
        {active && !emailMode && <div className="flex flex-wrap gap-2">
          <button disabled={busy} className="clinical-button" onClick={revoke}>End all sessions</button>
          {history?.email_enabled && <button className="clinical-button" disabled={busy} onClick={()=>{setEmailMode(true);setNotice('')}}>Change login email</button>}
        </div>}
        {active && history?.email_enabled && emailMode && <form key={address} onSubmit={changeEmail} className="space-y-3">
          {address ? <><p className="break-all">{address}</p><label>Verification code<input required name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} className="clinical-field"/></label></> :
            <label>New work email<input name="email" type="email" autoComplete="off" required className="clinical-field"/></label>}
          <label>Your administrator password<input required name="password" type="password" autoComplete="current-password" className="clinical-field"/></label>
          <button disabled={busy} className="clinical-primary">{address?'Verify and change':'Send verification code'}</button>
          <button type="button" className="ml-3" disabled={busy} onClick={()=>{setEmailMode(false);setAddress('');setNotice('')}}>Cancel</button>
        </form>}
      </div>
      {notice && <p role="status" className="text-sm text-sky-900">{notice}</p>}
      <div className="flex items-center justify-between"><h4 className="font-semibold">History · newest first</h4>
        <button className="clinical-button" disabled={busy} onClick={()=>{setPage(1);reload(n=>n+1)}}>Refresh</button>
      </div>
      {failed ? <p role="alert">History unavailable. Try Refresh.</p> : !history ? <Skeleton label="Loading activity"/> : <>
        {!history.items.length && <EmptyState title="No recorded activity"/>}
        <ol className="ml-2 border-l border-sky-200">
          {history.items.map((item,i)=><li key={item.at+i} className="relative pb-5 pl-5 text-sm">
            <span aria-hidden="true" className="absolute -left-1.5 top-1 h-3 w-3 rounded-full border-2 border-white bg-sky-700"/>
            <p className="font-semibold">{item.label}</p>
            {item.detail && <p className="text-sky-900">{item.detail}</p>}
            <p className="text-slate-600">{item.actor} · {activityTime(item.at)}</p>
          </li>)}
        </ol>
        {(page>1 || history.more) && <div className="flex items-center justify-between">
          <button className="clinical-button" disabled={page===1} onClick={()=>setPage(page-1)}>Newer</button>
          Page {page}
          <button className="clinical-button" disabled={!history.more} onClick={()=>setPage(page+1)}>Older</button>
        </div>}
      </>}
    </div>
  </dialog>
}
