import { OpdCardPrint } from '../components/common/OpdCardPrint';
import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { appointmentApi, patientError, type Appointment } from '../api';
import { ClinicalStatus, ClearSelection, EmptyState, Skeleton, StatusPill } from '../components/ui/ClinicalUI';
import { cardFocusState, useFocusGroup } from '../components/ui/FocusCard';
import { useAuth } from '../context/AuthContext';
import { departmentApi, encountersApi, patientsApi, type AssignableDoctor } from '../services/api';
import { Encounter, Patient } from '../types';
import {
  Clock,
  PlusCircle,
  Stethoscope,
  X,
  AlertCircle,
  CheckCircle,
} from 'lucide-react';

const istDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' });
const istTime = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' });
const slotLabel = (value: string | null) => value ? istTime.format(new Date(value)) : '—';

function QueueAssignment({ encounter, appointment }: { encounter: Encounter; appointment?: Appointment }) {
  const name = encounter.doctor_name?.trim();
  return (
    <td role="cell" data-label="Assigned doctor / Department" className="py-3 px-4 [overflow-wrap:anywhere]">
      <div className={name ? 'font-semibold text-slate-900' : 'text-sm text-slate-500'}>
        {name || 'Doctor name unavailable'}
      </div>
      <div className="mt-1 text-xs font-medium text-sky-800">{encounter.department}</div>
      {appointment && <div className="mt-1 text-xs tabular-nums text-slate-600">
        {slotLabel(appointment.slot_start)}–{slotLabel(appointment.slot_end)}
        {' · ' + appointment.visit_type.replace(/_/g, ' ').toLowerCase()}
        {' · ' + (appointment.payment_status ?? 'unbilled').toLowerCase()}
      </div>}
    </td>
  );
}

export const Queue: React.FC = () => {
  const focus = useFocusGroup();
  const [loadError, setLoadError] = useState('');
  const [encounters, setEncounters] = useState<Encounter[]>([]);
  const [patients, setPatients] = useState<Patient[]>([]);
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [appointmentId, setAppointmentId] = useState('');
  const [appointmentError, setAppointmentError] = useState('');
  const [doctors, setDoctors] = useState<AssignableDoctor[]>([]);
  const [departments, setDepartments] = useState<string[]>([]);
  const [departmentFilter, setDepartmentFilter] = useState('');
  const visibleDoctors = departmentFilter ? doctors.filter(d => d.department === departmentFilter) : doctors;
  const [loadingDoctors, setLoadingDoctors] = useState(false);
  const [loading, setLoading] = useState(true);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fetching = useRef(false);
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requestedPatient = params.get('new') === '1' ? params.get('patient') : null;
  const { user } = useAuth();
  const canAdmit = ['HOSPITAL_ADMIN','SUPER_ADMIN','DOCTOR','FRONT_DESK'].includes(user?.role ?? '');
  const canCheckIn = canAdmit || user?.role === 'NURSE';
  const [scope, setScope] = useState('Active');
  const [unit, setUnit] = useState('');
  const [clinician, setClinician] = useState('');
  const [updated, setUpdated] = useState<Date>();
  const [details, setDetails] = useState('');
  const choices = [...encounters, ...appointments.filter(a => a.status === 'BOOKED')];
  const units = [...new Set(choices.map(v => v.department).filter((v): v is string => !!v))].sort();
  const names = new Map<string,string>();
  for (const visit of choices) {
    if (visit.doctor_id && visit.doctor_name) names.set(visit.doctor_id, visit.doctor_name);
  }
  const matches = (v: Encounter | Appointment) =>
    (!unit || unit === v.department) && (!clinician || clinician === v.doctor_id);
  const filtered = encounters.filter(matches);
  const scopes = [
    ['Waiting', 'CHECKED_IN'], ['In consultation', 'IN_PROGRESS'], ['Completed', 'COMPLETED'],
  ] as const;
  const visible = filtered.filter(v => scope === 'Active' ? v.status !== 'COMPLETED' : v.status === scope);
  const scheduled = appointments.filter(appointment => appointment.status === 'BOOKED');
  const bookings = scheduled.filter(matches);
  const selectedAppointment = scheduled.find(appointment => appointment.id === appointmentId);
  const appointmentByEncounter = new Map(appointments.map(appointment => [appointment.encounter_id, appointment]));

  // Form State
  const [formData, setFormData] = useState({
    patient_id: '',
    doctor_id: '',
    encounter_type: 'OPD',
    chief_complaint: '',
    priority: 'NORMAL',
  });

  const fetchData = async (quiet = false) => {
    if (fetching.current) return;
    fetching.current = true;
    try {
      if (!quiet) setLoading(true);
      setLoadError('');
      const day = istDate.format(new Date());
      const [encountersRes, patientsRes] = await Promise.all([
        (async () => {
          const items: Encounter[] = [];
          for (let page = 1; ; page++) {
            const result = await encountersApi.list({ encounter_type: 'OPD', target_date: day, page_size: 100, page });
            items.push(...result.items);
            if (!result.items.length || items.length >= result.total) return { items };
          }
        })(),
        patientsApi.list(),
        (async () => {
          setAppointmentError('');
          try {
            const list: Appointment[] = [];
            for (let page = 1; ; page++) {
              const result = await appointmentApi.list({ day, page });
              list.push(...result.items);
              if (!result.has_more) break;
            }
            setAppointments(list);
          } catch (failure) { setAppointments([]); setAppointmentError(patientError(failure)); }
        })(),
      ]);
      setUpdated(new Date());
      setEncounters(encountersRes.items.filter(enc => ['CHECKED_IN','IN_PROGRESS','COMPLETED'].includes(enc.status)));
      setPatients(current => {
        const listed = patientsRes.items || [];
        const verified = current.find(p => p.id === requestedPatient);
        return verified ? [verified, ...listed.filter(p => p.id !== verified.id)] : listed;
      });
      if (patientsRes.items?.length && !requestedPatient) {
        setFormData(prev => prev.patient_id ? prev : { ...prev, patient_id: patientsRes.items[0].id });
      }
    } catch (err: any) {
      console.error(err);
      setLoadError('Could not load the OPD queue.');
    } finally {
      fetching.current = false;
      setLoading(false);
    }
  };

  useEffect(() => {
    void fetchData();
  }, []);
  useEffect(() => {
    if (isModalOpen) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void fetchData(true);
    }, 15_000);
    return () => window.clearInterval(timer);
  }, [isModalOpen, requestedPatient]);

  const openTokenForm = async (patientId?: string) => {
    setIsModalOpen(true);
    setError(null);
    setAppointmentId('');
    if (!canAdmit) { setLoadingDoctors(false); return; }
    setLoadingDoctors(true);
    setDoctors([]);
    setDepartments([]);
    setDepartmentFilter('');
    setFormData(prev => ({ ...prev, patient_id: patientId ? '' : prev.patient_id, doctor_id: '', chief_complaint: '' }));
    try {
      const [staff, choices, patient] = await Promise.all([
        encountersApi.listAssignableDoctors(), departmentApi.specialties(),
        patientId ? patientsApi.get(patientId) : Promise.resolve(null),
      ]);
      setDoctors(staff);
      setDepartments(choices);
      if (patient) {
        setPatients(current => [patient, ...current.filter(p => p.id !== patient.id)]);
        setFormData(current => ({ ...current, patient_id: patient.id }));
      }
    } catch {
      setError('Could not load doctors for this hospital. Close this form and try again.');
    } finally {
      setLoadingDoctors(false);
    }
  };
  useEffect(() => {
    if (requestedPatient && canAdmit) void openTokenForm(requestedPatient);
  }, [requestedPatient, canAdmit]);

  function closeTokenForm() {
    setIsModalOpen(false);
    if (requestedPatient) setParams({}, {replace:true});
  }

  const handleCreateEncounter = async (e: React.FormEvent) => {
    e.preventDefault();
    if (selectedAppointment) {
      setSubmitting(true);
      setError(null);
      try {
        await appointmentApi.write('post', '/' + selectedAppointment.id + '/check-in');
        closeTokenForm();
        await fetchData();
      } catch (failure) { setError(patientError(failure)); }
      finally { setSubmitting(false); }
      return;
    }
    if (!formData.patient_id) {
      setError('Please select or register a patient first.');
      return;
    }
    const doctor = visibleDoctors.find(item => item.id === formData.doctor_id);
    if (!doctor?.department) {
      setError('Select an active doctor from this hospital.');
      return;
    }
    setSubmitting(true);
    setError(null);

    try {
      await encountersApi.create({ ...formData, department: doctor.department });
      closeTokenForm();
      fetchData();
    } catch (err: any) {
      console.error(err);
      setError(err.response?.data?.detail || 'Failed to issue token');
    } finally {
      setSubmitting(false);
    }
  };

  const getPriorityBadge = (priority: string) => {
    switch (priority) {
      case 'EMERGENCY':
        return <span className="px-2 py-0.5 text-[10px] font-bold bg-rose-100 text-rose-800 rounded-full">EMERGENCY</span>;
      case 'URGENT':
        return <span className="px-2 py-0.5 text-[10px] font-bold bg-amber-100 text-amber-800 rounded-full">URGENT</span>;
      default:
        return <span className="px-2 py-0.5 text-[10px] font-medium bg-slate-100 text-slate-700 rounded-full">Normal</span>;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <header className="clinical-pagebar">
        <div>
          <h2 className="text-2xl font-bold text-slate-900 flex items-center gap-2">
            <Clock className="w-6 h-6 text-sky-700" /> OPD Live Queue
          </h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Real-time outpatient tokens, triage priorities, and doctor consultation routing.
          </p>
        </div>
        {canCheckIn && <button
          onClick={() => void openTokenForm()}
          className="clinical-primary"
        >
          <PlusCircle className="w-4 h-4" />
          Issue OPD Token
        </button>}
      </header>

      <div className="clinical-surface flex flex-wrap items-center justify-between gap-3 p-3">
        <div className="flex flex-wrap gap-2 tabular-nums">
          {([...scopes, ['Booked', 'BOOKED']] as const).map(([label, status]) =>
            <button key={status} type="button" aria-pressed={scope === status}
              className="clinical-button aria-pressed:bg-sky-100 aria-pressed:ring-2 aria-pressed:ring-sky-600"
              onClick={() => { setScope(scope === status ? 'Active' : status); setDetails(''); focus.clear(); }}>
              <strong>{status === 'BOOKED' ? (appointmentError ? '—' : bookings.length) : filtered.filter(e => e.status === status).length}</strong> {label}
            </button>)}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select aria-label="Filter department" className="clinical-button max-w-full" value={unit} onChange={e=>setUnit(e.target.value)}>
            <option value="">All departments</option>
            {[...new Set([...units, unit].filter(Boolean))].map(u=><option key={u}>{u}</option>)}
          </select>
          <select aria-label="Filter doctor" className="clinical-button max-w-full" value={clinician} onChange={e=>setClinician(e.target.value)}>
            <option value="">All doctors</option>
            {clinician && !names.has(clinician) && <option value={clinician}>Selected doctor</option>}
            {[...names].map(([id,name])=><option key={id} value={id}>{name}</option>)}
          </select>
          <button className="clinical-button" onClick={()=>{setScope('Active');setUnit('');setClinician('');setDetails('');focus.clear();}}>Reset filters</button>
          {updated && <span>Updated {istTime.format(updated)} IST</span>}
          <button className="clinical-button" disabled={loading} onClick={()=>void fetchData()}>Refresh</button>
        </div>
        {focus.selected && <ClearSelection onClick={focus.clear} />}
      </div>

      {appointmentError && <p className="text-sm text-rose-700" role="alert">{appointmentError}</p>}
      {(scope === 'Active' || scope === 'BOOKED') && !!bookings.length && <section className="clinical-surface space-y-2 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">Scheduled visits · Today</h3>
          <Link to="/appointments" className="clinical-button">View appointments</Link>
        </div>
        <ul className="divide-y divide-slate-200">
          {bookings.map(item => <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
            <span><strong>{item.patient_name}</strong> · {item.uhid} · <span className="tabular-nums">{slotLabel(item.slot_start)}–{slotLabel(item.slot_end)}</span></span>
            <span>{item.doctor_name} · {item.department}</span>
            <span>{item.visit_type.replace(/_/g, ' ').toLowerCase()} · {item.payment_status?.toLowerCase() ?? 'unbilled'} · No token yet</span>
            {canCheckIn && <button type="button" className="clinical-button" onClick={() => {
              void openTokenForm(); setAppointmentId(item.id);
            }}>Check in</button>}
          </li>)}
        </ul>
      </section>}

      <div className="clinical-surface overflow-hidden">
        {loading ? <Skeleton label="Loading the OPD queue" rows={5} /> :
         loadError ? <div role="alert" className="flex flex-wrap items-center gap-3 p-5 text-sm text-rose-900">
           {loadError}<button type="button" className="clinical-button" onClick={()=>void fetchData()}>Retry</button>
         </div> : scope === 'BOOKED' && (bookings.length || appointmentError) ? null : visible.length === 0 ? (
          <EmptyState title="No matching visits">Reset filters or choose another status to review today's visits.</EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table aria-label="OPD encounters" role="table" className="clinical-table clinical-table-stack">
              <thead role="rowgroup">
                <tr role="row" className="bg-slate-50 text-[11px] font-semibold text-slate-500 uppercase tracking-wider border-b border-slate-200">
                  <th scope="col" className="py-3 px-4">Token #</th>
                  <th scope="col" className="py-3 px-4">Patient (UHID)</th>
                  <th scope="col" className="py-3 px-4">Assigned doctor / Department</th>
                  <th scope="col" className="py-3 px-4">Chief Complaint</th>
                  <th scope="col" className="py-3 px-4">Priority</th>
                  <th scope="col" className="py-3 px-4">Status</th>
                  <th scope="col" className="py-3 px-4 text-right">Action</th>
                </tr>
              </thead>
              <tbody role="rowgroup" className="text-slate-800">
                {visible.map((enc) => (
                  <tr role="row" key={enc.id} {...cardFocusState(focus.selected,enc.id)} data-current={enc.status==='IN_PROGRESS' || undefined} className="focus-row">
                    <td role="cell" data-label="Token" className="py-3 px-4">
                      <button type="button" aria-pressed={focus.selected===enc.id}
                        aria-label={`Inspect token ${enc.token_number ?? 'unassigned'}`} onClick={()=>focus.toggle(enc.id)}
                        className={`min-h-11 min-w-12 text-lg rounded-lg border px-2 font-semibold tabular-nums ${enc.status==='IN_PROGRESS' ? 'border-sky-200 bg-sky-50 text-sky-900' : 'border-slate-200 bg-slate-50 text-slate-900'}`}>
                        #{enc.token_number ?? '—'}
                      </button>
                    </td>
                    <td role="cell" data-label="Patient and UHID" className="py-3 px-4">
                      <div className="font-semibold text-slate-900">
                        {enc.patient_name || appointmentByEncounter.get(enc.id)?.patient_name || 'Name unavailable'}
                      </div>
                      <div className="text-sm tabular-nums text-slate-700">
                        {enc.uhid || appointmentByEncounter.get(enc.id)?.uhid || 'UHID unavailable'}
                      </div>
                    </td>
                    <QueueAssignment encounter={enc} appointment={appointmentByEncounter.get(enc.id)} />
                    <td role="cell" data-label="Chief complaint" className="py-3 px-4 text-xs text-slate-600 sm:max-w-xs sm:truncate">
                      {enc.chief_complaint || 'General Checkup'}
                    </td>
                    <td role="cell" data-label="Priority" className="py-3 px-4">{getPriorityBadge(enc.priority)}</td>
                    <td role="cell" data-label="Status" className="space-y-1 py-3 px-4">
                      <ClinicalStatus value={enc.status} label={enc.status==='IN_PROGRESS' ? 'In consultation' : enc.status==='CHECKED_IN' ? 'Waiting' : undefined} />
                      {enc.opd_wait_minutes != null && <p className="text-xs tabular-nums text-slate-600">{enc.status === 'CHECKED_IN' ? `Waiting ${enc.opd_wait_minutes} min` : `Waited ${enc.opd_wait_minutes} min`}</p>}
                      {enc.status === 'IN_PROGRESS' && enc.start_time && updated &&
                        <p className="text-xs tabular-nums">Consulting for {Math.max(0, Math.floor((updated.getTime()-Date.parse(enc.start_time))/60000))} min</p>}
                      {enc.opd_tat_breached && <StatusPill tone="warning">OPD wait target exceeded</StatusPill>}
                    </td>
                    <td role="cell" data-label="Actions" className="space-x-2 py-3 px-4 text-right">
                      {enc.encounter_type === 'OPD' && ['CHECKED_IN','IN_PROGRESS','COMPLETED'].includes(enc.status) &&
                        <OpdCardPrint id={enc.id} doctorId={enc.doctor_id} />}
                      {canAdmit && ['CHECKED_IN','IN_PROGRESS'].includes(enc.status) &&
                        ['OPD','EMERGENCY'].includes(enc.encounter_type) &&
                        <Link className="text-xs font-semibold text-brand-700" to={'/ipd?encounter='+enc.id}>Admit to IPD</Link>}
                      {enc.status !== 'COMPLETED' ? user?.role === 'NURSE' ? (
                        <Link to="/" className="clinical-button">Review vitals</Link>
                      ) : user?.role === 'DOCTOR' && user.id === enc.doctor_id ? (
                        <button
                          onClick={() => navigate(`/emr?encounter_id=${enc.id}`)}
                          className="px-3 py-1.5 bg-brand-50 hover:bg-brand-100 text-brand-700 font-semibold rounded-lg text-xs transition-colors inline-flex items-center gap-1.5"
                        >
                          <Stethoscope className="w-3.5 h-3.5" />
                          {enc.status === 'IN_PROGRESS' ? 'Resume consultation' : 'Consult'}
                        </button>
                      ) : (
                        <div className="inline-block align-top">
                          <button className="clinical-button" aria-expanded={details === enc.id}
                            onClick={()=>setDetails(details === enc.id ? '' : enc.id)}>
                            {user?.role === 'FRONT_DESK' ? 'View status' : 'View visit'}
                          </button>
                          {details === enc.id && <div className="mt-2 text-xs text-slate-700">
                            <p>Checked in {slotLabel(enc.check_in_time ?? null)} IST</p>
                            <p>{enc.start_time ? 'Started ' + slotLabel(enc.start_time) + ' IST' : 'Awaiting consultation'}</p>
                          </div>}
                        </div>
                      ) : (
                        <span className="text-xs text-slate-400 font-medium inline-flex items-center gap-1">
                          <CheckCircle className="w-3.5 h-3.5 text-emerald-500" /> Done
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* New OPD Token Modal */}
      {isModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-sm flex justify-center items-center p-4"
          onKeyDown={event => { if (event.key === 'Escape' && !submitting) closeTokenForm(); }}>
          <div role="dialog" aria-modal="true" aria-labelledby="opd-token-title" className="max-h-[90vh] overflow-y-auto bg-white rounded-2xl shadow-2xl max-w-lg w-full border border-slate-200">
            <div className="flex items-center justify-between border-b border-sky-100 bg-sky-50 p-5 text-slate-900">
              <div>
                <h3 id="opd-token-title" className="text-lg font-bold">Issue New OPD Token</h3>
                <p className="text-sm text-slate-600">Check in a booked patient or issue a walk-in token.</p>
              </div>
              <button
                onClick={closeTokenForm}
                type="button"
                aria-label="Close token form"
                className="clinical-button"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleCreateEncounter} className="p-6 space-y-4">
              {error && (
                <div className="p-3 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-xs flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <label className="block text-sm font-semibold">
                Today’s booked appointments
                <select autoFocus className="clinical-field mt-1 w-full" value={appointmentId} onChange={e => setAppointmentId(e.target.value)}>
                  <option value="">{canAdmit ? 'Walk-in · choose patient and doctor' : 'Select a booked appointment'}</option>
                  {scheduled.map(item => <option key={item.id} value={item.id}>
                    {slotLabel(item.slot_start)} · {item.patient_name} · {item.doctor_name}
                  </option>)}
                </select>
              </label>
              {selectedAppointment ? <div className="space-y-1 rounded-xl border border-sky-200 bg-sky-50 p-3">
                <p className="font-semibold">{selectedAppointment.patient_name} · {selectedAppointment.uhid}</p>
                <p className="text-sm text-slate-700">{selectedAppointment.doctor_name} · {selectedAppointment.department}</p>
                <p className="text-sm text-slate-700">{slotLabel(selectedAppointment.slot_start)}–{slotLabel(selectedAppointment.slot_end)} IST</p>
              </div> : canAdmit && <>
              <div>
                <label className="block text-xs font-semibold text-slate-700 uppercase mb-1">
                  Select Registered Patient *
                </label>
                {patients.length === 0 ? (
                  <div className="text-xs text-rose-600 p-2 bg-rose-50 rounded border border-rose-200">
                    No registered patients found. Please register a patient first in Patient Registry.
                  </div>
                ) : (
                  <select
                    required
                    value={formData.patient_id}
                    onChange={(e) => setFormData({ ...formData, patient_id: e.target.value })}
                    className="clinical-field w-full"
                  >
                    {patients.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.first_name} {p.last_name} ({p.registration_number}) — {p.gender}, {p.phone}
                      </option>
                    ))}
                  </select>
                )}
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-semibold text-slate-700 uppercase mb-1">
                    Filter by department
                  </label>
                  <select
                    aria-label="Filter by department" value={departmentFilter}
                    onChange={e => { setDepartmentFilter(e.target.value); setFormData(prev => ({ ...prev, doctor_id: '' })); }}
                    className="clinical-field w-full"
                  >
                    <option value="">All</option>
                    {departments.map(name => <option key={name}>{name}</option>)}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700 uppercase mb-1">
                    Assigned Doctor *
                  </label>
                  <select
                    aria-label="Assigned doctor" value={formData.doctor_id}
                    onChange={(e) => setFormData({ ...formData, doctor_id: e.target.value })}
                    required
                    disabled={loadingDoctors || visibleDoctors.length === 0}
                    className="clinical-field w-full"
                  >
                    <option value="">{loadingDoctors ? 'Loading doctors…' : 'Choose a doctor'}</option>
                    {visibleDoctors.map(doctor => <option key={doctor.id} value={doctor.id} disabled={!doctor.department}>{doctor.full_name}{!doctor.department && ' — department needed'}</option>)}
                  </select>
                  {!loadingDoctors && visibleDoctors.length === 0 && (
                    <p className="mt-1 text-xs text-slate-600">No active doctors in this view. Choose another department or update Doctors &amp; Staff.</p>
                  )}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 uppercase mb-1">
                  Chief Complaint / Reason for Visit
                </label>
                <textarea
                  rows={2}
                  value={formData.chief_complaint}
                  onChange={(e) => setFormData({ ...formData, chief_complaint: e.target.value })}
                  placeholder="e.g. Acute chest pain, persistent dry cough, headache..."
                  className="clinical-field w-full"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 uppercase mb-1">
                  Triage Priority
                </label>
                <select
                  value={formData.priority}
                  onChange={(e) => setFormData({ ...formData, priority: e.target.value })}
                  className="clinical-field w-full"
                >
                  <option value="NORMAL">Normal (Standard Queue)</option>
                  <option value="URGENT">Urgent (Priority Evaluation)</option>
                  <option value="EMERGENCY">Emergency (Immediate Intervention)</option>
                </select>
              </div>
              </>}

              <div className="pt-4 border-t border-slate-200 flex justify-end gap-3">
                <button
                  type="button"
                  onClick={closeTokenForm}
                  className="clinical-button"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting || !selectedAppointment && (!canAdmit || loadingDoctors || !formData.doctor_id || patients.length === 0)}
                  className="clinical-primary"
                >
                  {submitting ? 'Generating Token...' : 'Issue OPD Token'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

