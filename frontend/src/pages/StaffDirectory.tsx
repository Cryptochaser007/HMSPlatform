import { PasswordRules, passwordPolicy } from '../components/PasswordRules';
import { EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { AppointmentSettings } from '../components/appointments/AppointmentSettings';
import { useEffect, useState, type FormEvent } from 'react';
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
  id: string; full_name: string; staff_code: string | null; category: Category;
  department: string | null; desk_collect?: boolean; desk_print?: boolean; has_account: boolean; email?: string; last_login?: string; is_active: boolean;
};

function accountStatus(m: Member) {
  return !m.has_account ? 'Directory only' : m.is_active ? 'Active' : 'Inactive';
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
  const [state, setState] = useState('');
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
  const [account, manage] = useState<Member | null>(null);
  const loginLabel = category === 'FRONT_DESK' ? 'Front Desk' : categories[category];
  const canProvision = ['NURSE','PHARMACIST','LAB_TECHNICIAN','RADIOLOGIST','BILLING_CLERK','FRONT_DESK'].includes(category) && !editing?.has_account;
  const showCredentials = (!editing && category === 'DOCTOR') || (canProvision && enableLogin);
  const [draftUnit, setDraftUnit] = useState('');
  const [dirty, setDirty] = useState(false);
  function open(member: Member | 'new') {
    manage(null); setEnableLogin(member === 'new' && filter === 'FRONT_DESK');
    setCategory(member === 'new' ? (filter || 'DOCTOR') as Category : member.category);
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
    (!state || accountStatus(m) === state) &&
    (!unit || m.department === unit) &&
    (!query || [m.full_name, m.staff_code, m.email].some(v=>v?.toLowerCase().includes(query))));
  const review = (m: Member) => m.category !== 'DOCTOR' && !!m.department &&
    departments.includes(m.department) && !assignments[m.category]?.includes(m.department);
  const showSchedules = !account && (editor ? category === 'DOCTOR' : filter === 'DOCTOR');
  const needsUnit = category === 'NURSE' || category === 'WARD_ATTENDANT';
  const options = Object.entries(categories).map(([key, label]) => <option key={key} value={key}>{label}</option>);
  const input = 'clinical-field';
  return <section className="space-y-4">
    <header className="clinical-pagebar">
      <h2 className="text-2xl font-bold">Doctors &amp; Staff</h2>
      <button className="clinical-primary" disabled={busy} onClick={() => open('new')}>Add staff member</button>
    </header>
    {!editor && !account && <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label="All hospital staff">
      {['Total staff','Active','Inactive','Directory only'].map(label=>
        <div className="clinical-surface px-4 py-3" key={label}>
          <dt className="text-sm text-slate-600">{label}</dt>
          <dd className="text-xl font-semibold tabular-nums">{loading?'...':label==='Total staff'?rows.length:rows.filter(m=>accountStatus(m)===label).length}</dd>
        </div>)}
    </dl>}
    {!editor && !account && !filter && <button className="clinical-button" onClick={()=>setFilter('DOCTOR')}>View doctors and schedules</button>}
    {showSchedules && <AppointmentSettings />}
    {message && <p role="status">{message}</p>}
    {account?.category==='FRONT_DESK' && <form key={'access-'+account.id} className="clinical-surface space-y-3 p-4" onSubmit={async event=>{
      event.preventDefault();
      const values=new FormData(event.currentTarget);
      if (busy || !window.confirm('Save cashier permissions for '+account.full_name+' ('+account.email+')?')) return;
      setBusy(true);
      try {
        await api.put('/staff/'+account.id+'/cashier',{desk_collect:values.has('collect'),desk_print:values.has('print')});
        manage(null); setMessage('Cashier permissions saved. Refresh Appointments & Visits to update the controls.'); await load();
      } catch {setMessage('Unable to change cashier permissions. Refresh and retry.');}
      finally {setBusy(false);}
    }}>
      <h3>Front Desk cashier access · {account.full_name}</h3>
      <p>OPD only. Refunds, discounts, settings and financial reports stay restricted.</p>
      <label className="flex items-center gap-2"><input type="checkbox" name="collect" defaultChecked={account.desk_collect}/>Collect payments and see own daily receipts total</label>
      <label className="flex items-center gap-2"><input type="checkbox" name="print" defaultChecked={account.desk_print}/>Print invoices and receipts</label>
      <button className="clinical-primary" disabled={busy}>Save cashier permissions</button>
    </form>}
    {account && <form key={account.id} className="clinical-surface space-y-3 p-4" onSubmit={async e=>{
      e.preventDefault();
      const data = new FormData(e.currentTarget);
      const action = (e.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
      if (!action || busy) return;
      const password = String(data.get('password') || '');
      if (action==='reset' && (!passwordPolicy(password).valid || password!==data.get('confirm'))) {
        setMessage('Enter matching passwords that meet the requirements.'); return;
      }
      if (!window.confirm(action+' login for '+account.full_name+' ('+account.email+')?')) return;
      setBusy(true);
      try {
        await api.put('/staff/'+account.id+'/account',{action,...(action==='reset'?{password}:{})});
        manage(null); setMessage('Login updated.'); await load();
      } catch { setMessage('Could not update login. Refresh the directory and retry.'); }
      finally { setBusy(false); }
    }}>
      <h3>Manage login · {account.full_name} · {account.email}</h3>
      <InitialPassword label="New password"/>
      <label>Confirm password<input type="password" name="confirm" autoComplete="new-password" className={input}/></label>
      <div className="flex flex-wrap gap-2">
        <button disabled={busy} value="reset" className="clinical-primary">Reset password</button>
        <button disabled={busy} formNoValidate value={account.is_active?'deactivate':'reactivate'} className="clinical-button">{account.is_active?'Deactivate':'Reactivate'}</button>
        <button disabled={busy} type="button" onClick={()=>manage(null)}>Cancel</button>
      </div>
    </form>}
    {editor && <form key={editing?.id || 'new'} onSubmit={save} onChange={e=>{
      const values = new FormData(e.currentTarget);
      setDraftUnit(String(values.get('department') || ''));
      setDirty(!editing || ['department','staff_code','full_name'].some(k=>
        String(values.get(k) || '').trim() !== (editing[k as 'department'|'staff_code'|'full_name'] ?? '')) ||
        !!values.get('email') || !!values.get('password'));
    }} className="clinical-surface grid gap-3 p-4 sm:grid-cols-2">
      <label>Category<select className={input} disabled={!!editing} value={category} onChange={e => { setCategory(e.target.value as Category); setEnableLogin(e.target.value === 'FRONT_DESK'); setMessage(''); }}>{options}</select></label>
      <label>Hospital staff ID<input className={input} name="staff_code" placeholder={editing?.staff_code || "Auto-generated on save"} maxLength={64} defaultValue={editing?.staff_code ?? ''} />
        <small>{editing?.staff_code?'Leave blank to keep the saved ID.':'Leave blank for an automatic ID or enter an existing employee ID.'}</small></label>
      <label>Full name<input className={input} name="full_name" required minLength={2} maxLength={255} defaultValue={editing?.full_name} /></label>
      {category === 'DOCTOR' ? <label>Department (required)<select key={editing?.id || 'doctor'} className={input} name="department" required
        defaultValue={departments.includes(editing?.department ?? '') ? editing?.department ?? '' : ''}>
        <option value="">Choose a department</option>{departments.map(name => <option key={name}>{name}</option>)}
      </select></label> : <div key={"unit-"+category}>
        <label>{category==='WARD_ATTENDANT'?'Ward assignment':category==='NURSE'?'Care unit':'Operational department'} {needsUnit?'(required)':'(optional)'}
          <input className={input} name="department" list="staff-units" autoComplete="off"
            required={needsUnit} pattern={needsUnit?'.*\\S.*':undefined} maxLength={100}
            placeholder="Choose or type a unit"
            defaultValue={editing ? editing.department ?? '' : needsUnit || category==='OTHER' ? '' : assignments[category][0]} />
        </label>
        <datalist id="staff-units">{assignments[category].map(v=><option key={v} value={v}/>)}</datalist>
        <p className="text-sm text-slate-600">Choose a suggestion or enter a custom assignment. Access follows the staff category.</p>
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
      <option value="">All accounts</option>{['Active','Inactive','Directory only'].map(v=><option key={v}>{v}</option>)}</select></label>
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
          {m.has_account && <div className="max-w-56 break-words text-sm text-slate-600">{m.email}</div>}
        </td>
        <td>{!m.has_account ? 'N/A' : m.last_login ? new Date(m.last_login).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'short'}) : 'Never signed in'}</td>
        <td><button disabled={busy} className="min-h-11 rounded-lg px-2 text-sky-800 hover:bg-sky-50" onClick={() => open(m)}>Edit</button>{m.has_account && <button className="clinical-button" disabled={busy} onClick={()=>{setEditor(null);manage(m);setMessage('')}}>Manage login</button>}</td>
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
