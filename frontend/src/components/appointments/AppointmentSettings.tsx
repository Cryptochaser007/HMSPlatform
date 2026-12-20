import { useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { appointmentApi, patientError } from '../../api';
import { Skeleton, StatusPill } from '../ui/ClinicalUI';

type Department = { id: string; name: string; is_active: boolean; is_appointment_applicable: boolean };
type Doctor = {
  id: string; full_name: string; department: string | null; is_active: boolean;
  is_appointment_applicable: boolean; tariff_id: string | null; followup_tariff_id: string | null;
};
type Schedule = {
  id: string; doctor_id: string; day_of_week: number; start_time: string; end_time: string;
  slot_duration_minutes: number; max_patients_per_slot: number; is_active: boolean;
};
type Settings = {
  departments: Department[]; doctors: Doctor[];
  tariffs: { id: string; service_name: string; unit_price: number }[];
  schedules: Schedule[];
  leaves: { id: string; doctor_id: string; starts_at: string; ends_at: string }[];
  followup: { appointment_followup_days: number; appointment_free_followup: boolean };
};
const days = ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
const istTime = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' });

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="block space-y-1 text-sm font-medium"><span className="block">{label}</span>{children}</label>;
}
const input = 'clinical-field w-full';

export function AppointmentSettings() {
  const [data, setData] = useState<Settings | null>(null);
  const [departmentId, setDepartmentId] = useState('');
  const [doctorId, setDoctorId] = useState('');
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);

  async function load() { setData(await appointmentApi.read<Settings>('/settings')); }
  async function run(action?: () => Promise<unknown>) {
    setBusy(true); setError(false); setMessage('');
    try {
      if (action) await action();
      await load();
      if (action) setMessage('Appointment settings saved.');
    } catch (failure) { setError(true); setMessage(patientError(failure)); }
    finally { setBusy(false); }
  }
  function action(event: FormEvent<HTMLFormElement>, callback: (form: FormData) => Promise<unknown>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void run(() => callback(form));
  }
  const department = data?.departments.find(item => item.id === departmentId);
  const doctor = data?.doctors.find(item => item.id === doctorId);

  return <details className="space-y-4 rounded-xl border border-slate-200 bg-white p-4"
    onToggle={event => { if (event.currentTarget.open && !data && !busy) void run(); }}>
    <summary className="cursor-pointer text-base font-semibold">Appointment eligibility &amp; schedules</summary>
    {message && <p className="sticky top-16 z-10 rounded-xl bg-white p-3 shadow" role={error ? 'alert' : 'status'}><span className={error ? 'text-sm text-rose-700' : 'text-sm text-emerald-800'}>{message}</span></p>}
    {busy && !data && <Skeleton label="Loading appointment settings" rows={2} />}
    {data && <div className="space-y-4">
      <button type="button" className="clinical-button" disabled={busy} onClick={() => void run()}>Refresh appointment settings</button>
      <div className="grid gap-4 lg:grid-cols-2">
        <section className="space-y-3 rounded-xl border border-slate-200 p-3">
          <h3 className="font-semibold">Department eligibility</h3>
          <Field label="Department"><select className={input} value={departmentId} onChange={event => setDepartmentId(event.target.value)}>
            <option value="">Choose department</option>
            {data.departments.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></Field>
          {department && <form key={department.id} className="space-y-2" onSubmit={event => action(event, fields =>
            appointmentApi.write('put', '/departments/' + department.id, {
              is_active: fields.has('active'), is_appointment_applicable: fields.has('enabled'),
            }))}>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="active" defaultChecked={department.is_active} /> Active</label>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="enabled"
              defaultChecked={department.is_appointment_applicable} /> Allow appointment booking</label>
            <button className="clinical-button" disabled={busy}>Save department</button>
          </form>}
        </section>
        <section className="space-y-3 rounded-xl border border-slate-200 p-3">
          <h3 className="font-semibold">Follow-up policy</h3>
          <form className="space-y-2" onSubmit={event => action(event, fields => appointmentApi.write('put', '/settings', {
            appointment_followup_days: Number(fields.get('days')), appointment_free_followup: fields.has('free'),
          }))}>
            <Field label="Follow-up window in days (0 disables)">
              <input className={input} type="number" min="0" max="90" required name="days"
                defaultValue={data.followup.appointment_followup_days} />
            </Field>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="free"
              defaultChecked={data.followup.appointment_free_followup} /> Waive the fee for eligible follow-ups</label>
            <button className="clinical-button" disabled={busy}>Save follow-up policy</button>
          </form>
        </section>
      </div>
      <section className="space-y-3 rounded-xl border border-slate-200 p-3">
        <h3 className="font-semibold">Doctor eligibility</h3>
        <Field label="Doctor"><select className={input} value={doctorId} onChange={event => {
          setDoctorId(event.target.value); setSchedule(null);
        }}><option value="">Choose doctor</option>{data.doctors.map(item =>
          <option key={item.id} value={item.id}>{item.full_name} · {item.department || 'Department needed'}</option>)}</select></Field>
        {doctor && <form key={doctor.id} className="space-y-3" onSubmit={event => action(event, fields =>
          appointmentApi.write('put', '/doctors/' + doctor.id + '/eligibility', {
            is_appointment_applicable: fields.has('enabled'),
            tariff_id: fields.get('tariff') || null, followup_tariff_id: fields.get('followup') || null,
          }))}>
          <StatusPill tone={doctor.is_active ? 'positive' : 'neutral'}>{doctor.is_active ? 'Active account' : 'Inactive account'}</StatusPill>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="enabled"
            defaultChecked={doctor.is_appointment_applicable} /> Allow appointment booking</label>
          <div className="grid gap-2 sm:grid-cols-2">
            {([['tariff', 'Consultation tariff', doctor.tariff_id], ['followup', 'Follow-up tariff (optional)', doctor.followup_tariff_id]] as const)
              .map(([key, label, value]) => <Field key={key} label={label}>
                <select className={input} name={key} defaultValue={value ?? ''}><option value="">Choose tariff</option>
                  {data.tariffs.map(item => <option key={item.id} value={item.id}>{item.service_name} · ₹{item.unit_price}</option>)}</select>
              </Field>)}
          </div>
          <p className="text-sm text-slate-600">Create or update OPD consultation tariffs in <Link className="font-semibold text-sky-800 underline" to="/billing">Billing</Link>.</p>
          <button className="clinical-primary" disabled={busy}>Save doctor</button>
        </form>}
      </section>
      {doctor && <>
        <section className="space-y-3 rounded-xl border border-slate-200 p-3">
          <h3 className="font-semibold">Consultation hours · IST</h3>
          <ul className="space-y-2">
            {data.schedules.filter(item => item.doctor_id === doctorId).map(item => <li key={item.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 px-3 py-2 text-sm">
              <span>{days[item.day_of_week]} · {item.start_time.slice(0,5)}–{item.end_time.slice(0,5)} · {item.slot_duration_minutes} min · {item.max_patients_per_slot} per slot</span>
              <button type="button" className="clinical-button" disabled={busy} onClick={() => setSchedule(item)}>Edit session</button>
            </li>)}
          </ul>
          <form key={doctor.id + (schedule?.id ?? 'new')} className="space-y-3" onSubmit={event => action(event, async fields => {
            await appointmentApi.write('post', '/doctors/' + doctor.id + '/schedules', {
              day_of_week: schedule?.day_of_week ?? Number(fields.get('day')),
              start_time: schedule?.start_time ?? fields.get('start'), end_time: fields.get('end'),
              slot_duration_minutes: Number(fields.get('duration')), max_patients_per_slot: Number(fields.get('capacity')),
              is_active: fields.has('active'),
            });
            setSchedule(null);
          })}>
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
              <Field label="Day"><select className={input} disabled={!!schedule} name="day" defaultValue={schedule?.day_of_week ?? 0}>
                {days.map((name, index) => <option key={name} value={index}>{name}</option>)}
              </select></Field>
              <Field label="Start"><input className={input} type="time" name="start" required disabled={!!schedule}
                defaultValue={schedule?.start_time.slice(0,5) ?? '09:00'} /></Field>
              <Field label="End"><input className={input} type="time" name="end" required defaultValue={schedule?.end_time.slice(0,5) ?? '17:00'} /></Field>
              <Field label="Minutes per slot"><input className={input} type="number" name="duration" required min="5" max="120"
                defaultValue={schedule?.slot_duration_minutes ?? 15} /></Field>
              <Field label="Patients per slot"><input className={input} type="number" name="capacity" required min="1" max="20"
                defaultValue={schedule?.max_patients_per_slot ?? 1} /></Field>
            </div>
            <label className="flex items-center gap-2 text-sm"><input name="active" type="checkbox" defaultChecked /> Active session</label>
            <div className="flex gap-2">
              <button className="clinical-button" disabled={busy}>{schedule ? 'Save session' : 'Add session'}</button>
              {schedule && <button type="button" className="clinical-button" onClick={() => setSchedule(null)}>Cancel edit</button>}
            </div>
          </form>
        </section>
        <section className="space-y-3 rounded-xl border border-slate-200 p-3">
          <h3 className="font-semibold">Leave and blocked time · IST</h3>
          <ul className="space-y-2">
            {data.leaves.filter(item => item.doctor_id === doctorId).map(item => <li key={item.id}
              className="flex flex-wrap justify-between gap-2 rounded-lg bg-slate-50 px-3 py-2 text-sm">
              <span>{istTime.format(new Date(item.starts_at))} to {istTime.format(new Date(item.ends_at))}</span>
              <button type="button" className="clinical-button" disabled={busy}
                onClick={() => void run(() => appointmentApi.write('delete', '/doctors/' + doctor.id + '/leaves/' + item.id))}>Remove block</button>
            </li>)}
          </ul>
          <form className="grid items-end gap-2 sm:grid-cols-[1fr_1fr_auto]" onSubmit={event => action(event, fields =>
            appointmentApi.write('post', '/doctors/' + doctor.id + '/leaves', {
              starts_at: String(fields.get('start')) + ':00+05:30', ends_at: String(fields.get('end')) + ':00+05:30',
            }))}>
            <Field label="From"><input name="start" className={input} type="datetime-local" required /></Field>
            <Field label="Until"><input name="end" className={input} type="datetime-local" required /></Field>
            <button className="clinical-button" disabled={busy}>Block time</button>
          </form>
        </section>
      </>}
    </div>}
  </details>;
}
