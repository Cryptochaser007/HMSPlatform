import { useState } from 'react';
import { Printer } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import api from '../../services/api';

type PrintProps = { doctorId?: string | null } & (
  { id: string; prepare?: never } |
  { id?: never; prepare: () => Promise<string> }
);

export function OpdCardPrint({ id, doctorId, prepare }: PrintProps) {
  const { user, verifySession } = useAuth();
  const [size, setSize] = useState(() => sessionStorage.getItem('opdPaper') === 'A5' ? 'A5' : 'A4');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!user || !(['HOSPITAL_ADMIN','BILLING_CLERK','FRONT_DESK'].includes(user.role)
      || (user.role === 'DOCTOR' && doctorId === user.id))) return null;

  async function openCard() {
    if (busy) return;
    const tab = window.open('', '_blank');
    if (!tab) {
      setError('Allow pop-ups to open the OPD card.');
      return;
    }
    tab.opener = null;
    tab.document.title = 'Preparing OPD card';
    tab.document.body.textContent = 'Preparing OPD card…';
    setBusy(true);
    setError('');
    try {
      if (!await verifySession()) throw new Error();
      const visit = prepare ? await prepare() : id;
      if (!visit || tab.closed) throw new Error();
      const { data } = await api.get<Blob>('/encounters/' + visit + '/opd-card.pdf', {
        params: { page_size: size }, responseType: 'blob',
      });
      if (data.type !== 'application/pdf' || tab.closed) throw new Error();
      const url = URL.createObjectURL(data);
      window.setTimeout(() => URL.revokeObjectURL(url), 120000);
      tab.location.replace(url);
    } catch {
      tab.close();
      setError('Could not open card. Check the visit and retry.');
    } finally {
      setBusy(false);
    }
  }

  return <span className="inline-flex flex-wrap items-center gap-1 align-middle">
    <span className="inline-flex overflow-hidden rounded-lg border border-sky-200 bg-white text-xs font-semibold text-sky-900">
      <button type="button" disabled={busy} onClick={openCard}
        title="Open the consultation sheet for printing or reprinting"
        className="inline-flex items-center gap-1 px-2 py-2 hover:bg-sky-50">
        <Printer size={15} aria-hidden />{busy ? 'Opening…' : prepare ? 'Check in & print' : 'Print OPD card'}
      </button>
      <select aria-label="OPD card paper size" disabled={busy} value={size}
        className="border-l border-sky-200 bg-sky-50 px-1" onChange={event => {
          setSize(event.target.value);
          sessionStorage.setItem('opdPaper', event.target.value);
        }}>
        <option>A4</option><option>A5</option>
      </select>
    </span>
    {error && <span className="text-xs text-rose-800" role="alert">{error}</span>}
  </span>;
}
