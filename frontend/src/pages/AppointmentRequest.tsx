import { useEffect, useState, type FormEvent } from 'react';
import { CalendarDays } from 'lucide-react';
import { appointmentApi } from '../api';

export function AppointmentRequest() {
  const [invitation] = useState(() => window.location.hash.slice(1));
  const [day, setDay] = useState('');
  const [message, setMessage] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [busy, setBusy] = useState(false);
  const today = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date());
  useEffect(() => {
    if (window.location.hash) window.history.replaceState(window.history.state, '', window.location.pathname);
  }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setMessage('');
    try {
      await appointmentApi.publicRequest({ invitation, preferred_date: day });
      setAccepted(true);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'The request could not be sent.');
    } finally { setBusy(false); }
  }
  return <main className="grid min-h-screen place-items-center bg-slate-50 p-4">
    <section className="w-full max-w-md space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
        <CalendarDays className="h-6 w-6 text-sky-700" aria-hidden /> Request a visit
      </h1>
      {accepted ? <p role="status" className="rounded-lg bg-emerald-50 p-3 text-sm text-emerald-900">
        Request received. The hospital will confirm your consultation slot.
      </p> : !invitation ? <p role="alert" className="text-sm text-slate-700">Open the private link provided by your hospital.</p>
      : <form className="space-y-4" onSubmit={submit}>
        <label className="block text-sm font-semibold">Preferred visit date
          <input type="date" className="clinical-field mt-1 w-full" required min={today} value={day} onChange={e => setDay(e.target.value)} />
        </label>
        <p className="text-sm text-slate-600">Your hospital will use your existing registration to arrange the visit.</p>
        {message && <p role="alert" className="text-sm text-rose-700">{message}</p>}
        <button className="clinical-primary w-full justify-center" disabled={busy}>{busy ? 'Sending…' : 'Request appointment'}</button>
      </form>}
    </section>
  </main>;
}
