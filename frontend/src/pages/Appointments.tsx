import { OpdCardPrint } from '../components/common/OpdCardPrint';
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { DeskCashier, useDeskAccess } from '../components/appointments/DeskCashier';
import { CalendarDays, Check, Clock3, Plus, Printer } from 'lucide-react';
import { Link, Navigate, useSearchParams } from 'react-router-dom';
import {
  appointmentApi, billingApi, patientError, registrationApi,
  type Appointment, type AppointmentDoctor, type AppointmentFilters, type AppointmentSlot, type AppointmentStatus,
  type AppointmentTariff, type BookableDoctor, type Referrer, type RegisteredPatient,
} from '../api';
import { BookingPatient, PatientLookup, SelectedPatient, blankPatient } from '../components/appointments/BookingPatient';
import { EmptyState, Skeleton, StatusPill, statusText } from '../components/ui/ClinicalUI';
import { FocusCard, useFocusGroup } from '../components/ui/FocusCard';
import { useAbdmEnabled } from '../context/AbdmAvailability';
import { useAuth } from '../context/AuthContext';

const appointmentRoles = ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'FRONT_DESK', 'NURSE'];
const bookingRoles = appointmentRoles.filter(role => role !== 'NURSE');
const statuses: AppointmentStatus[] = ['BOOKED','CHECKED_IN','IN_PROGRESS','COMPLETED','CANCELLED','NO_SHOW'];
const tabs = ['Appointment Booking List', 'Book Appointment', 'Manage Visits', 'Online Appointment'];
const timeFormat = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' });
const moneyFormat = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const currency = (value: number | string | null) => moneyFormat.format(Number(value ?? 0));
const dayFormat = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' });
const opdDate = () => dayFormat.format(new Date());
const slotTime = (value: string) => timeFormat.format(new Date(value));

function AppointmentDialog({ label, children, onClose, wide = false }: {
  label: string; children: ReactNode; onClose: () => void; wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => { if (dialog?.open) dialog.close(); };
  }, []);
  return <dialog ref={ref} aria-label={label} onCancel={event => { event.preventDefault(); onClose(); }}
    className={`max-h-[85vh] w-[92vw] space-y-4 overflow-auto rounded-xl border border-slate-300 bg-white p-5 shadow-2xl backdrop:bg-slate-950/50 ${wide ? 'max-w-xl' : 'max-w-md'}`}>
    {children}
  </dialog>;
}

function useSlots(doctor: string, day: string) {
  const [slots, setSlots] = useState<AppointmentSlot[]>([]);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [version, update] = useState(0);
  useEffect(() => {
    setSlots([]);
    setError('');
    setPending(!!doctor && !!day);
    if (!doctor || !day) return;
    const controller = new AbortController();
    void appointmentApi.read<{ slots: AppointmentSlot[] }>('/doctors/' + doctor + '/slots', { date: day }, controller.signal)
      .then(result => { if (!controller.signal.aborted) setSlots(result.slots); })
      .catch(failure => { if (!controller.signal.aborted) setError(patientError(failure)); })
      .finally(() => { if (!controller.signal.aborted) setPending(false); });
    return () => controller.abort();
  }, [doctor, day, version]);
  return { slots, pending, error, reload: () => update(value => value + 1) };
}

function SlotPicker({ doctor, day, choice, select, state }: {
  doctor: string; day: string; choice: string | null; select: (value: string) => void;
  state: ReturnType<typeof useSlots>;
}) {
  if (!doctor || !day) return <p className="text-sm text-slate-600">Select a doctor and date to see slots.</p>;
  if (state.pending) return <Skeleton label="Loading consultation slots" rows={2} />;
  if (state.error) return <p role="alert" className="text-sm text-rose-700">{state.error}</p>;
  if (!state.slots.length) return <EmptyState title="No consultation hours on this date">Choose another date or ask an administrator to set the doctor’s hours.</EmptyState>;
  return <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4" aria-label="Consultation slots">
    {state.slots.map(slot => <FocusCard key={slot.start_time} itemId={slot.start_time} selectedId={choice}
      title={slotTime(slot.start_time) + ' to ' + slotTime(slot.end_time) + ' IST'}
      onSelect={select} disabled={slot.status !== 'AVAILABLE'} className="min-h-14 px-2 py-1 text-center text-xs">
      <span className="block font-semibold tabular-nums">{slotTime(slot.start_time)}</span>
      <span className={slot.status === 'AVAILABLE' ? 'text-sky-800' : 'text-slate-600'}>
        {slot.status === 'AVAILABLE' ? slot.remaining_capacity + ' available' : statusText(slot.status)}
      </span>
    </FocusCard>)}
  </div>;
}

async function openInvoice(id: string, popover: Window | null) {
  const url = URL.createObjectURL(await billingApi.pdf(id));
  if (popover && !popover.closed) popover.location.replace(url);
  else {
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'consultation-invoice.pdf';
    anchor.click();
  }
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function invoiceWindow() {
  const view = window.open('', '_blank');
  if (view) {
    view.opener = null;
    view.document.title = 'Preparing invoice';
    view.document.body.textContent = 'Preparing invoice…';
  }
  return view;
}

export function Appointments() {
  const { user } = useAuth();
  if (!appointmentRoles.includes(user?.role ?? '')) return <Navigate to="/" replace />;
  return <Workspace role={user!.role} />;
}

function Workspace({ role }: { role: string }) {
  const [params, setParams] = useSearchParams();
  const requested = params.get('patient');
  const [tab, setTab] = useState(requested ? 1 : 0);
  const [settings, setSettings] = useState<BookableDoctor[]>([]);
  const [history, setHistory] = useState<AppointmentDoctor[]>([]);
  const [settingsError, setSettingsError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [noticeError, setNoticeError] = useState(false);
  const [pending, setPending] = useState<Appointment | null>(null);
  const [version, bump] = useState(0);
  const [deskAccess, reloadDesk] = useDeskAccess(role);
  const canBook = bookingRoles.includes(role);
  const [day, setDay] = useState(() => opdDate());
  const [department, setDepartment] = useState('');
  const [doctor, setDoctor] = useState('');
  const [status, setStatus] = useState<AppointmentStatus | ''>('');
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<Appointment[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [moving, setMoving] = useState<Appointment | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [reason, setReason] = useState('');
  const [confirmAction, setConfirmAction] = useState<{ item: Appointment; action: 'cancel' | 'no-show' } | null>(null);
  const choices = [...new Map([...history, ...settings].map(item => [item.id + ':' + item.department_id, item])).values()];
  const departments = [...new Map(choices.map(item => [item.department_id, item.department]))];
  const doctorChoices = [...new Map(choices.filter(item => !department || item.department_id === department)
    .map(item => [item.id, item])).values()];
  useEffect(() => {
    const controller = new AbortController();
    void appointmentApi.read<BookableDoctor[]>('/eligible-doctors', undefined, controller.signal).then(setSettings)
      .catch(failure => { if (!controller.signal.aborted) setSettingsError(patientError(failure)); });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void appointmentApi.read<{ options: AppointmentDoctor[] }>('/filters', undefined, controller.signal)
      .then(data => setHistory(data.options))
      .catch(failure => { if (!controller.signal.aborted) setSettingsError(patientError(failure)); });
    return () => controller.abort();
  }, [version]);
  useEffect(() => {
    if (tab === 1) return;
    const controller = new AbortController();
    setLoading(true);
    const filters: AppointmentFilters = {
      day: tab !== 3 && day ? day : undefined, department_id: tab !== 3 && department || undefined,
      doctor_id: tab !== 3 && doctor || undefined, status: tab === 3 ? 'PENDING' : status || undefined,
      visits_only: tab === 2 || undefined, page,
    };
    const run = window.setTimeout(() => {
      void appointmentApi.list(filters, query, controller.signal).then(answer => {
        if (!controller.signal.aborted) { setCounts(answer.counts ?? {}); setItems(answer.items); setMore(answer.has_more); setError(''); }
      }).catch(failure => {
        if (!controller.signal.aborted) { setItems([]); setMore(false); setError(patientError(failure)); }
      }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    }, query ? 225 : 0);
    return () => { clearTimeout(run); controller.abort(); };
  }, [tab, day, department, doctor, status, page, query, version]);

  function switchTab(index: number) {
    setTab(index);
    setPage(1);
    setStatus('');
    setError('');
    setQuery('');
    setNotice('');
    setPending(null);
    if (requested) setParams({}, { replace: true });
  }

  async function perform(item: Appointment, action: string, value?: object) {
    setBusy(true);
    setNotice('');
    setNoticeError(false);
    try {
      const saved = await appointmentApi.write('post', '/' + item.id + '/' + action, value);
      setMoving(null);
      setConfirmAction(null);
      setNotice(action === 'check-in' ? 'Checked in with OPD token ' + saved.token_number + '.'
        : action === 'reschedule' ? 'Appointment rescheduled.' : action === 'cancel'
          ? 'Appointment cancelled. Any recorded payments remain on the bill for Finance.' : 'Appointment marked as no-show.');
      bump(v => v + 1);
    } catch (failure) {
      setNoticeError(true);
      setNotice(patientError(failure));
    } finally { setBusy(false); }
  }

  return <section className="space-y-5">
    <header className="clinical-pagebar">
      <div><h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
        <CalendarDays className="h-6 w-6 text-sky-700" aria-hidden /> Appointments &amp; Visits
      </h1><p className="mt-1 text-sm text-slate-600">Book consultations, check in arrivals, and track visit payments.</p></div>
      <Link className="clinical-button" to="/queue">Open OPD queue</Link>
    </header>
    <nav aria-label="Appointment views" className="flex flex-wrap gap-2 rounded-xl border border-slate-200 bg-white p-2">
      {tabs.map((name, index) => (index !== 1 || canBook) && <button type="button" key={name}
        className={tab === index ? 'clinical-primary' : 'clinical-button'}
        aria-current={tab === index ? 'page' : undefined} onClick={() => switchTab(index)}>{name}</button>)}
    </nav>
    {error && <p role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}
    {settingsError && <p role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{settingsError}</p>}
    {notice && <p role={noticeError ? 'alert' : 'status'}
      className={noticeError ? 'rounded-lg bg-rose-50 p-3 text-sm text-rose-800' : 'rounded-lg bg-emerald-50 p-3 text-sm text-emerald-800'}>{notice}</p>}
    {role==='FRONT_DESK' && (deskAccess.desk_collect || deskAccess.desk_print) &&
      <DeskCashier access={deskAccess} refresh={reloadDesk} key={tab}/>}
    {tab === 1 && canBook ? <BookingForm key={pending?.id || requested || 'new'} doctors={settings} source={pending}
      requested={requested} role={role} deskPay={!!deskAccess.desk_collect} onBooked={(item, printError) => {
        reloadDesk();
        switchTab(0); setDay(item.preferred_date); setDepartment(''); setDoctor(''); bump(v => v + 1);
        setNoticeError(printError);
        setNotice('Booked for ' + item.patient_name + (item.slot_start ? ' at ' + slotTime(item.slot_start) : '')
          + (Number(item.cash_change) > 0 ? '. Cash change ' + currency(item.cash_change!) : '')
          + (printError ? '. Invoice could not open. Use Print invoice in the booking list.' : '.'));
      }} /> : <>
      {tab === 3 && canBook && <InvitationPanel />}
      <div className="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-2 lg:grid-cols-5">
        <label className="text-sm font-medium lg:col-span-1">Search patient
          <input className="clinical-field mt-1 w-full" placeholder="UHID, name or phone" maxLength={150}
            value={query} onChange={e => { setPage(1); setQuery(e.target.value); }} />
        </label>
        {tab !== 3 && <>
          <label className="text-sm font-medium">Visit date
            <input type="date" className="clinical-field mt-1 w-full" value={day} onChange={e => { setPage(1); setDay(e.target.value); }} />
          </label>
          <label className="text-sm font-medium">Department
            <select className="clinical-field mt-1 w-full" value={department} onChange={e => {
              setPage(1); setDepartment(e.target.value); setDoctor('');
            }}><option value="">All departments</option>{departments.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
          </label>
          <label className="text-sm font-medium">Doctor
            <select className="clinical-field mt-1 w-full" value={doctor} onChange={e => { setPage(1); setDoctor(e.target.value); }}>
              <option value="">All doctors</option>{doctorChoices.map(item => <option key={item.id} value={item.id}>{item.doctor_name}</option>)}
            </select>
          </label>
          <label className="text-sm font-medium">Status
            <select className="clinical-field mt-1 w-full" value={status} onChange={e => { setPage(1); setStatus(e.target.value as AppointmentStatus | ''); }}>
              <option value="">All statuses</option>{(tab === 2 ? statuses.filter(s => ['CHECKED_IN','IN_PROGRESS','COMPLETED'].includes(s)) : statuses)
                .map(item => <option key={item} value={item}>{statusText(item)}</option>)}
            </select>
          </label>
        </>}
      </div>
      {tab === 0 && !loading && !error && <section aria-label="Appointment counts" className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold">{day ? 'Day total' : 'All dates'} · {Object.values(counts).reduce((sum,n) => sum+n,0)}</span>
        {statuses.map(key => <button key={key} type="button" aria-pressed={status === key}
          className={status === key ? 'clinical-primary' : 'clinical-button'}
          onClick={() => { setPage(1); setStatus(status === key ? '' : key); }}>
          {statusText(key)} · {counts[key] ?? 0}
        </button>)}
      </section>}
      {loading ? <Skeleton label="Loading appointments" /> : !items.length ? <EmptyState title={tab === 3 ? 'No pending requests' : 'No matching visits'} />
        : <div className="grid gap-3 xl:grid-cols-2">
          {items.map(item => <article key={item.id} className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex flex-wrap justify-between gap-2">
              <div><h2 className="font-semibold text-slate-900">{item.patient_name}</h2>
                <p className="text-sm tabular-nums text-slate-600">{item.uhid} · {new Date(item.preferred_date+'T00:00:00+05:30').toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'Asia/Kolkata'})}</p></div>
              <div className="flex flex-wrap items-start gap-1">
                <StatusPill tone={item.status==='COMPLETED'?'positive':item.status==='CANCELLED'?'neutral':'info'}>Appointment · {statusText(item.status)}</StatusPill>
                {item.payment_status && <StatusPill tone={item.payment_status === 'PAID' ? 'positive' : ['PENDING','PARTIAL'].includes(item.payment_status)?'warning':'neutral'}>Payment · {statusText(item.payment_status)}{item.balance_due != null && Number(item.balance_due)>0 && ` · ${currency(item.balance_due)} due`}</StatusPill>}
              </div>
            </div>
            {item.slot_start && <p className="mt-2 text-sm text-slate-700 tabular-nums"><Clock3 className="mr-1 inline h-4 w-4" aria-hidden />
              {slotTime(item.slot_start)}{item.slot_end && '–' + slotTime(item.slot_end)} IST</p>}
            <p className="text-sm font-medium">{item.doctor_name} · {item.department}</p>
            {item.status==='BOOKED' && item.preferred_date>opdDate() && <p className="text-sm text-sky-800">Check-in opens on the visit date (IST).</p>}
            {item.status==='BOOKED' && item.preferred_date<opdDate() && <p className="text-sm text-amber-900">Visit date passed. Review before rescheduling or marking a no-show.</p>}
            {item.request_note && <p className="mt-2 whitespace-pre-wrap break-words text-sm text-slate-700">{item.request_note}</p>}
            <div className="mt-2 flex flex-wrap gap-2">
              <StatusPill>Visit type · {item.visit_type==='FOLLOW_UP'?'Follow-up':statusText(item.visit_type)}</StatusPill>
              {item.followup_eligible && item.visit_type !== 'FOLLOW_UP' && <StatusPill tone="info">Follow-up eligible</StatusPill>}
              {item.free_visit && <StatusPill tone="positive">Free visit</StatusPill>}
              {item.token_number != null && <StatusPill tone="info">Token {item.token_number}</StatusPill>}
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              {item.status === 'PENDING' && canBook && <button className="clinical-primary" type="button" onClick={() => {
                switchTab(1); setPending(item);
              }}>Confirm a slot</button>}
              {item.status === 'BOOKED' && <>
                <button className="clinical-primary" type="button" disabled={busy || item.preferred_date !== opdDate()}
                  onClick={() => void perform(item, 'check-in')}>Check in · issue token</button>
                {canBook && <button className="clinical-button" type="button" onClick={() => setMoving(item)}>Reschedule</button>}
                {item.slot_end && Date.parse(item.slot_end) < Date.now() && <button className="clinical-button" type="button"
                  onClick={() => setConfirmAction({ item, action: 'no-show' })}>Mark no-show</button>}
              </>}
              {['PENDING','BOOKED'].includes(item.status) && <button className="clinical-button" type="button"
                onClick={() => { setReason(''); setConfirmAction({ item, action: 'cancel' }); }}>Cancel</button>}
              {item.bill_id && ['SUPER_ADMIN','HOSPITAL_ADMIN'].includes(role) && <button className="clinical-button" type="button" onClick={() => {
                const popup = invoiceWindow();
                void openInvoice(item.bill_id!, popup).catch(() => {
                  popup?.close(); setNoticeError(true); setNotice('Could not open the invoice.');
                });
              }}><Printer className="h-4 w-4" aria-hidden /> Print invoice</button>}
              {item.encounter_id && ['CHECKED_IN','IN_PROGRESS','COMPLETED'].includes(item.status) && <OpdCardPrint id={item.encounter_id} doctorId={item.doctor_id} />}
              {item.encounter_id && ['CHECKED_IN','IN_PROGRESS','COMPLETED'].includes(item.status)
                && ['DOCTOR','HOSPITAL_ADMIN','SUPER_ADMIN'].includes(role)
                && <Link className="clinical-button" to={'/emr?encounter_id=' + item.encounter_id}>Open EMR</Link>}
            </div>
          </article>)}
        </div>}
      {(page > 1 || more) && <div className="flex justify-end gap-2">
        <button type="button" className="clinical-button" disabled={page === 1 || loading} onClick={() => setPage(p => p - 1)}>Previous page</button>
        <button type="button" className="clinical-button" disabled={!more || loading} onClick={() => setPage(p => p + 1)}>Next page</button>
      </div>}
    </>}
    {moving && <AppointmentDialog label="Reschedule appointment" wide onClose={() => { if (!busy) setMoving(null); }}>
      <Reschedule item={moving} disabled={busy} onClose={() => setMoving(null)}
        onSave={value => void perform(moving, 'reschedule', { slot_start: value })} />
      {noticeError && <p role="alert" className="mt-2 text-sm text-rose-700">{notice}</p>}
    </AppointmentDialog>}
    {confirmAction && <AppointmentDialog label="Confirm appointment status change" onClose={() => { if (!busy) setConfirmAction(null); }}>
      <h2 className="font-semibold">{confirmAction.action === 'cancel' ? 'Cancel appointment?' : 'Mark as no-show?'}</h2>
      <p className="text-sm text-slate-700">{confirmAction.item.patient_name} · {confirmAction.item.preferred_date}. The slot will be released.</p>
      {confirmAction.action === 'cancel' && <label className="block text-sm font-medium">Cancellation reason *
        <select required disabled={busy} value={reason} onChange={e => setReason(e.target.value)} className="clinical-field mt-1 w-full">
          <option value="">Select a reason</option><option value="PATIENT_REQUEST">Patient request</option>
          <option value="DOCTOR_UNAVAILABLE">Doctor unavailable</option><option value="DUPLICATE">Duplicate booking</option>
          <option value="SCHEDULING_ERROR">Scheduling error</option><option value="OTHER">Other</option>
        </select>
      </label>}
      <div className="flex justify-end gap-2">
        <button className="clinical-button" type="button" disabled={busy} onClick={() => setConfirmAction(null)}>Go back</button>
        <button className="clinical-primary" type="button" disabled={busy || (confirmAction.action === 'cancel' && !reason)}
          onClick={() => void perform(confirmAction.item, confirmAction.action, confirmAction.action === 'cancel' ? {reason} : undefined)}>Confirm</button>
      </div>
      {noticeError && <p role="alert" className="text-sm text-rose-700">{notice}</p>}
    </AppointmentDialog>}
  </section>;
}

function Reschedule({ item, onSave, onClose, disabled }: {
  item: Appointment; onSave: (value: string) => void; onClose: () => void; disabled: boolean;
}) {
  const [day, setDay] = useState(item.preferred_date);
  const focus = useFocusGroup();
  const state = useSlots(item.doctor_id ?? '', day);
  return <div className="space-y-3">
    <h2 className="text-lg font-bold">Reschedule with {item.doctor_name}</h2>
    <label className="block text-sm font-medium">New date<input type="date" className="clinical-field mt-1 w-full"
      min={opdDate()} value={day} onChange={e => { setDay(e.target.value); focus.clear(); }} /></label>
    <SlotPicker doctor={item.doctor_id ?? ''} day={day} choice={focus.selected} select={focus.toggle} state={state} />
    <div className="flex justify-end gap-2">
      <button type="button" className="clinical-button" disabled={disabled} onClick={onClose}>Close</button>
      <button type="button" className="clinical-primary" disabled={disabled || !focus.selected} onClick={() => onSave(focus.selected!)}>Save slot</button>
    </div>
  </div>;
}

function InvitationPanel() {
  const abdm = useAbdmEnabled();
  const [patient, setPatient] = useState<RegisteredPatient | null>(null);
  const [link, setLink] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  async function invite() {
    if (!patient) return;
    setBusy(true); setStatus('');
    try {
      const response = await appointmentApi.write<{ invitation: string }>('post', '/invitations', { patient_id: patient.id });
      setLink(window.location.origin + '/appointment-request#' + response.invitation);
    } catch (failure) { setStatus(patientError(failure)); }
    finally { setBusy(false); }
  }
  return <details className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
    <summary className="cursor-pointer font-semibold">Create a private booking link</summary>
    <p className="text-sm text-slate-700">Send the link directly to the patient. It expires after 24 hours and accepts one visit request.</p>
    <PatientLookup abdmEnabled={abdm} onSelect={value => { setPatient(value); setLink(''); setStatus(''); }} />
    {patient && <SelectedPatient name={patient.first_name + ' ' + patient.last_name} uhid={patient.uhid} />}
    <button className="clinical-button" type="button" disabled={!patient || busy} onClick={() => void invite()}>Generate link</button>
    {link && <label className="block text-sm font-medium">Patient booking link
      <input className="clinical-field mt-1 w-full" readOnly value={link} onFocus={e => e.currentTarget.select()} autoComplete="off" />
    </label>}
    {status && <p role="status" className="text-sm text-slate-700">{status}</p>}
  </details>;
}

function BookingForm({ deskPay, doctors, source, requested, role, onBooked }: {
  doctors: BookableDoctor[]; source: Appointment | null; requested: string | null;
  deskPay: boolean; role: string; onBooked: (item: Appointment, printError: boolean) => void;
}) {
  const abdmEnabled = useAbdmEnabled();
  const focus = useFocusGroup();
  const [patient, setPatient] = useState<RegisteredPatient | null>(null);
  const [draft, setDraft] = useState(blankPatient);
  const [consent, setConsent] = useState(false);
  const [day, setDay] = useState(source?.preferred_date && source.preferred_date >= opdDate() ? source.preferred_date : opdDate());
  const [department, setDepartment] = useState('');
  const [doctor, setDoctor] = useState('');
  const [free, setFree] = useState(false);
  const [card, setCard] = useState(false);
  const [discountType, setDiscountType] = useState<'percent' | 'amount'>('percent');
  const [discount, setDiscount] = useState('');
  const [method, setMethod] = useState('');
  const [tender, setTender] = useState('');
  const [remarks, setRemarks] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [external, setExternal] = useState(false);
  const [referrer, setReferrer] = useState('');
  const [referrers, setReferrers] = useState<{ external: Referrer[]; internal: Referrer[] }>({ external: [], internal: [] });
  const [addReferrer, setAddReferrer] = useState(false);
  const [retry, setRetry] = useState(0);
  const [quoteError, setQuoteError] = useState(false);
  const [preview, setPreview] = useState<{
    selection: string; expires_on: string | null; preview_key: string;
    eligible: boolean; free: boolean; tariff: AppointmentTariff | null; membership_discount_percent: string | number;
  } | null>(null);
  const requestId = useRef<string | null>(null);
  const item = doctors.find(value => value.id === doctor);
  const state = useSlots(doctor, day);
  const canDiscount = ['HOSPITAL_ADMIN','SUPER_ADMIN'].includes(role);
  const canPay = canDiscount || deskPay;
  const departments = [...new Map(doctors.map(value => [value.department_id, value.department]))];
  const existingId = source?.patient_id || patient?.id;
  const selection = JSON.stringify([existingId, doctor, day, retry]);
  const followup = preview?.selection === selection ? preview : null;
  const waiting = !!existingId && !followup;
  useEffect(() => {
    setFree(false); setDiscount(''); setTender(''); setMethod('');
  }, [existingId, doctor, day]);
  useEffect(() => {
    const controller = new AbortController();
    appointmentApi.read<{ external: Referrer[]; internal: Referrer[] }>('/referrers', undefined, controller.signal).then(setReferrers)
      .catch(failure => { if (!controller.signal.aborted) setError(patientError(failure)); });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!requested || source) return;
    const controller = new AbortController();
    registrationApi.detail(requested, controller.signal).then(value => { if (!controller.signal.aborted) setPatient(value); })
      .catch(failure => { if (!controller.signal.aborted) setError(patientError(failure)); });
    return () => controller.abort();
  }, [requested, source]);
  const selectedPatientId = patient?.id;
  useEffect(() => {
    if (!selectedPatientId || selectedPatientId === requested) return;
    const controller = new AbortController();
    void registrationApi.detail(selectedPatientId, controller.signal).then(value => {
      if (!controller.signal.aborted) setPatient(current => current?.id === value.id ? value : current);
    }).catch(failure => { if (!controller.signal.aborted) setError(patientError(failure)); });
    return () => controller.abort();
  }, [selectedPatientId, requested]);
  useEffect(() => {
    setPreview(null); setQuoteError(false);
    if (!existingId || !doctor || !day) return;
    const controller = new AbortController();
    appointmentApi.read<Omit<NonNullable<typeof preview>, "selection">>('/follow-up',
      { patient_id: existingId, doctor_id: doctor, visit_date: day }, controller.signal).then(result => {
        if (!controller.signal.aborted) setPreview({ ...result, selection });
      }).catch(() => { if (!controller.signal.aborted) setQuoteError(true); });
    return () => controller.abort();
  }, [existingId, doctor, day, selection]);
  // Scheduled slots always use the doctor tariff selected and verified by the server.
  const tariff = followup?.tariff ?? item;
  const waived = free || !!followup?.free;
  const price = waived ? 0 : Number(tariff?.unit_price ?? 0);
  const rawDiscount = discount ? discountType === 'percent' ? price * Number(discount) / 100 : Number(discount)
    : price * Number(followup?.membership_discount_percent ?? patient?.membership_discount_percent ?? 0) / 100;
  const discountAmount = Math.min(price, Math.round(rawDiscount * 100) / 100);
  const net = Math.max(0, price - discountAmount);
  const tax = Math.round(net * Number(tariff?.gst_percentage ?? 0)) / 100;
  const total = Math.round((net + tax) * 100) / 100;
  const change = method === 'CASH' && Number(tender) > total && total > 0 ? Number(tender) - total : 0;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (waiting) return;
    if (saving || !item || !focus.selected) { setError('Select an available consultation slot.'); return; }
    if (discount && !waived && rawDiscount > price) { setError('Discount exceeds the consultation fee.'); return; }
    setSaving(true); setError('');
    const print = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'print';
    const popup = print ? invoiceWindow() : null;
    const entered = new FormData(event.currentTarget);
    const request = requestId.current ??= crypto.randomUUID();
    const patientPayload = Object.fromEntries(Object.entries(draft).filter(([key, value]) =>
      key !== 'relationship' && key !== 'age' && key !== 'date_of_birth' && value.trim().length));
    try {
      const saved = await appointmentApi.write('post', '/', {
        request_id: request, doctor_id: doctor, department_id: department, slot_start: focus.selected,
        ...(source ? { pending_id: source.id } : patient ? { patient_id: patient.id } : { patient: {
          ...patientPayload, age: Number(draft.age), privacy_consent: consent,
          ...(entered.get('exact_dob') === 'true' ? { date_of_birth: draft.date_of_birth } : {}),
          ...(draft.relationship ? { emergency_details: { relationship: draft.relationship } } : {}),
        } }),
        preview_key: followup?.preview_key, free_visit: free, health_card: card,
        ...(remarks.trim() ? { remarks: remarks.trim() } : {}),
        ...(discount && !waived ? { ['discount_' + discountType]: Number(discount) } : {}),
        ...(referrer ? { [external ? 'external_referrer_id' : 'internal_referrer_id']: referrer } : {}),
        ...(canPay && method && total > 0 ? { payment_method: method, tender: Number(tender) } : {}),
      });
      if (print && saved.bill_id) {
        try { await openInvoice(saved.bill_id, popup); }
        catch { popup?.close(); onBooked(saved, true); return; }
      } else popup?.close();
      onBooked(saved, false);
    } catch (failure) {
      popup?.close();
      if (existingId) setRetry(n => n + 1);
      setError(patientError(failure));
      state.reload();
    } finally { setSaving(false); }
  }

  return <form className="space-y-4" onSubmit={submit}>
    {!source && <section className="rounded-xl border border-slate-200 bg-white p-4">
      <PatientLookup abdmEnabled={abdmEnabled} onSelect={value => { setPatient(value); setError(''); }} />
    </section>}
    <div className="grid items-start gap-4 xl:grid-cols-2">
      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
        <h2 className="text-lg font-bold">Patient information</h2>
        {source || patient ? <>
          <SelectedPatient name={source?.patient_name ?? (patient!.first_name + ' ' + patient!.last_name)} uhid={source?.uhid ?? patient!.uhid} />
          {!source && patient && <>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <div><dt className="text-slate-600">Date of birth</dt><dd className="font-medium">{patient.date_of_birth || '—'}</dd></div>
              <div><dt className="text-slate-600">Gender</dt><dd className="font-medium">{patient.gender ? statusText(patient.gender) : '—'}</dd></div>
              <div><dt className="text-slate-600">Mobile</dt><dd className="font-medium tabular-nums">{patient.phone || '—'}</dd></div>
              <div><dt className="text-slate-600">Address</dt><dd className="font-medium">{[patient.address_line1, patient.district, patient.state].filter(Boolean).join(', ') || '—'}</dd></div>
            </dl>
            <button type="button" onClick={() => { setPatient(null); setConsent(false); }} className="clinical-button">Register a different patient</button></>}
        </> : <BookingPatient draft={draft} setDraft={setDraft} today={opdDate()} consent={consent}
          setConsent={setConsent} abdmEnabled={abdmEnabled} />}
      </section>
      <div className="space-y-4">
        <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <h2 className="text-lg font-bold">Visit information</h2>
            {waiting && doctor && day && (quoteError
              ? <button type="button" className="clinical-button" onClick={() => setRetry(n => n+1)}>Eligibility unavailable · Retry</button>
              : <span role="status">Checking follow-up…</span>)}
            {followup && !followup.eligible && <StatusPill>New visit</StatusPill>}
            {followup?.eligible && <div role="status" className="flex flex-wrap items-center gap-2 text-sm">
              <StatusPill tone={waived ? 'positive' : 'info'}>{waived ? 'Free follow-up' : 'Paid follow-up'}</StatusPill>
              {followup.expires_on && <span>Eligible through {new Date(followup.expires_on+'T00:00:00+05:30').toLocaleDateString('en-GB',
                {day:'numeric',month:'short',year:'numeric',timeZone:'Asia/Kolkata'})} IST</span>}
              <strong>Fee {currency(total)}</strong>
            </div>}
          </div>
          {!doctors.length && <EmptyState title="No eligible doctors">
            Ask an administrator to enable appointments and assign a consultation tariff in Doctors &amp; Staff.
          </EmptyState>}
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-sm font-medium">Department *
              <select className="clinical-field mt-1 w-full" required value={department} onChange={e => {
                setDepartment(e.target.value); setDoctor(''); focus.clear();
              }}>
                <option value="">Select department</option>{departments.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
              </select>
            </label>
            <label className="text-sm font-medium">Doctor *
              <select className="clinical-field mt-1 w-full" required disabled={!department} value={doctor}
                onChange={e => { setDoctor(e.target.value); focus.clear(); }}>
                <option value="">Select doctor</option>{doctors.filter(value => value.department_id === department).map(value =>
                  <option key={value.id} value={value.id}>{value.doctor_name}</option>)}
              </select>
            </label>
            <label className="text-sm font-medium">Visit date *
              <input type="date" className="clinical-field mt-1 w-full" min={opdDate()} required value={day}
                onChange={e => { setDay(e.target.value); focus.clear(); }} />
            </label>
            {canDiscount && <label className="flex items-center gap-2 text-sm font-medium">
              <input type="checkbox" checked={waived} disabled={followup?.free} onChange={e => setFree(e.target.checked)} /> Enable free visit
            </label>}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-semibold">Consultation slots · IST</h3>
            <button type="button" className="clinical-button" disabled={!doctor || state.pending} onClick={() => { focus.clear(); state.reload(); }}>Refresh slots</button>
          </div>
          <SlotPicker choice={focus.selected} select={focus.toggle} state={state} doctor={doctor} day={day} />
          <div className="grid gap-2 sm:grid-cols-[1fr_auto] sm:items-end">
            <label className="text-sm font-medium">Referred by
              <select className="clinical-field mt-1 w-full" value={referrer} onChange={e => setReferrer(e.target.value)}>
                <option value="">No referral</option>{(external ? referrers.external : referrers.internal)
                  .map(value => <option key={value.id} value={value.id}>{value.name}</option>)}
              </select>
            </label>
            <div className="flex items-center gap-2">
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={external} onChange={e => {
                setExternal(e.target.checked); setReferrer('');
              }} /> External</label>
              {external && <button className="clinical-button" type="button" onClick={() => setAddReferrer(true)}>
                <Plus className="h-4 w-4" aria-hidden /> Add referrer</button>}
            </div>
          </div>
        </section>
        <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
          <h2 className="text-lg font-bold">Billing information</h2>
          {waiting && <p role="status" className="text-sm">Fees will appear once the visit details are verified.</p>}
          <fieldset hidden={waiting} disabled={waiting} className="space-y-3">
          <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={card} onChange={e => setCard(e.target.checked)} /> Health card presented</label>
          <div className="overflow-x-auto">
            <table className="w-full min-w-64 text-left text-sm tabular-nums">
              <thead className="bg-slate-50 text-slate-700"><tr>
                <th className="p-2">Particulars</th><th className="p-2 text-right">Price</th><th className="p-2 text-right">Discount</th><th className="p-2 text-right">Amount</th>
              </tr></thead>
              <tbody><tr className="border-b border-slate-200">
                <td className="p-2 font-medium">{tariff?.service_name || 'OPD consultation'}</td>
                <td className="p-2 text-right">{currency(price)}</td><td className="p-2 text-right">{currency(discountAmount)}</td>
                <td className="p-2 text-right">{currency(net)}</td>
              </tr></tbody>
            </table>
          </div>
          {canDiscount && <div className="grid grid-cols-2 gap-2">
            <label className="text-sm font-medium">Discount type
              <select className="clinical-field mt-1 w-full" value={discountType} disabled={waived} onChange={e => {
                setDiscountType(e.target.value as typeof discountType); setDiscount('');
              }}><option value="percent">Percent</option><option value="amount">Amount</option></select>
            </label>
            <label className="text-sm font-medium">{discountType === 'percent' ? 'Discount %' : 'Discount amount'}
              <input className="clinical-field mt-1 w-full tabular-nums" type="number" step="0.01" min="0" disabled={waived}
                max={discountType === 'percent' ? 100 : price} value={discount} onChange={e => setDiscount(e.target.value)} />
            </label>
          </div>}
          <label className="block text-sm font-medium">Remarks<textarea className="clinical-field mt-1 w-full" rows={2}
            value={remarks} maxLength={1000} onChange={e => setRemarks(e.target.value)} /></label>
          <dl className="space-y-1 rounded-lg bg-slate-50 p-3 text-sm tabular-nums">
            <div className="flex justify-between"><dt>Subtotal</dt><dd>{currency(price)}</dd></div>
            <div className="flex justify-between"><dt>Tax</dt><dd>{currency(tax)}</dd></div>
            <div className="flex justify-between font-bold text-slate-900"><dt>Total amount</dt><dd>{currency(total)}</dd></div>
          </dl>
          {canPay && <div className="grid sm:grid-cols-2 gap-2">
            <label className="text-sm font-medium">Payment option
              <select className="clinical-field mt-1 w-full" value={method} disabled={total <= 0} onChange={e => setMethod(e.target.value)}>
                <option value="">Pay later</option>{(deskPay?['CASH','UPI','CARD']:['CASH','UPI','CARD','NEFT','INSURANCE']).map(value => <option key={value}>{value}</option>)}
              </select>
            </label>
            <label className="text-sm font-medium">Tender
              <input className="clinical-field mt-1 w-full tabular-nums" type="number" min=".01" step=".01" required={!!method && total > 0}
                max={method === 'CASH' ? 99999999.99 : total} disabled={!method || total <= 0} value={tender}
                onChange={e => setTender(e.target.value)} />
            </label>
            <p className="text-sm font-medium tabular-nums text-slate-800 sm:col-span-2">Change / return {currency(change)}</p>
          </div>}
          </fieldset>
        </section>
      </div>
    </div>
    <footer className="sticky bottom-2 z-20 flex flex-wrap items-center justify-end gap-2 rounded-xl border border-slate-200 bg-white p-3 shadow-lg">
      {error && <p role="alert" className="mr-auto text-sm font-medium text-rose-700">{error}</p>}
      {canDiscount && <button type="submit" className="clinical-button" value="print" disabled={saving || waiting || !focus.selected}>
        <Printer className="h-4 w-4" aria-hidden /> Book &amp; print invoice
      </button>}
      <button type="submit" className="clinical-primary" disabled={saving || waiting || !focus.selected}>
        <Check className="h-4 w-4" aria-hidden /> {saving ? 'Booking…' : 'Book appointment'}
      </button>
    </footer>
    {addReferrer && <ReferrerDialog onClose={() => setAddReferrer(false)} onSave={value => {
      setReferrers(list => ({ ...list, external: [...list.external, value] })); setReferrer(value.id); setAddReferrer(false);
    }} />}
  </form>;
}

function ReferrerDialog({ onClose, onSave }: { onClose: () => void; onSave: (value: Referrer) => void }) {
  const [name, setName] = useState('');
  const [contact, setContact] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  async function add() {
    if (!name.trim() || busy) return;
    setBusy(true); setMessage('');
    try {
      onSave(await appointmentApi.write<Referrer>('post', '/referrers', { name: name.trim(), contact: contact.trim() || undefined }));
    } catch (failure) { setMessage(patientError(failure)); }
    finally { setBusy(false); }
  }
  return <AppointmentDialog label="Add external referrer" onClose={() => { if (!busy) onClose(); }}>
    <div className="space-y-3" onKeyDown={event => {
      if (event.key === 'Enter' && event.target instanceof HTMLInputElement) {
        event.preventDefault();
        void add();
      }
    }}>
    <h2 className="text-lg font-bold">Add external referrer</h2>
    <label className="block text-sm font-medium">Name<input autoFocus className="clinical-field mt-1 w-full" maxLength={200}
      value={name} onChange={e => setName(e.target.value)} /></label>
    <label className="block text-sm font-medium">Contact (optional)<input className="clinical-field mt-1 w-full"
      value={contact} maxLength={200} onChange={e => setContact(e.target.value)} /></label>
    {message && <p role="alert" className="text-sm text-rose-700">{message}</p>}
    <div className="flex justify-end gap-2">
      <button type="button" className="clinical-button" onClick={onClose}>Close</button>
      <button type="button" className="clinical-primary" disabled={busy || !name.trim()} onClick={() => void add()}>Save referrer</button>
    </div>
    </div>
  </AppointmentDialog>;
}
