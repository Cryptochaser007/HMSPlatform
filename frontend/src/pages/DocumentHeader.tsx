import { useEffect, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { ImagePlus, Upload } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import api from '../services/api';

const endpoint = '/tenants/document-header';

export default function DocumentHeader() {
  const { user } = useAuth();
  if (!user || !['HOSPITAL_ADMIN', 'FRONT_DESK', 'BILLING_CLERK'].includes(user.role)) return <Navigate to="/" replace />;
  return <HeaderEditor key={user.id} />;
}

function HeaderEditor() {
  const [saved, setSaved] = useState<string | null>();
  const [draft, setDraft] = useState<{ file: File; image: string }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api.get(endpoint, { signal: controller.signal }).then(r => setSaved(r.data.image))
      .catch(() => { if (!controller.signal.aborted) setError('Could not load your header. Refresh to try again.'); });
    return () => controller.abort();
  }, []);

  async function choose(file: File) {
    setError(''); setNotice(''); setDraft(undefined);
    if (!['image/png', 'image/jpeg'].includes(file.type) || file.size > 2 * 1024 * 1024) {
      setError('Choose a PNG or JPEG up to 2 MB.'); return;
    }
    setBusy(true);
    try {
      const image = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      const photo = new Image();
      photo.src = image;
      await photo.decode();
      const ratio = photo.naturalWidth / photo.naturalHeight;
      if (ratio < 3 || ratio > 12 || photo.naturalWidth * photo.naturalHeight > 8000000) {
        setError('Crop to just the banner, between 3:1 and 12:1, up to 8 megapixels.'); return;
      }
      setDraft({ file, image });
    } catch { setError('Cannot read this image. Choose another file.'); }
    finally { setBusy(false); }
  }

  async function apply(file?: File) {
    if (!file && !window.confirm('Remove the header from all future prints for this hospital?')) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const response = file ? await api.put(endpoint, file, { headers: { 'Content-Type': file.type } }) : await api.delete(endpoint);
      setSaved(response.data.image); setDraft(undefined);
      setNotice(file ? 'Header saved for your hospital.' : 'Standard layout restored.');
    } catch { setError('Could not confirm the change. Refresh and check your header.'); }
    finally { setBusy(false); }
  }

  const image = draft?.image || saved;
  return <main className="mx-auto max-w-5xl space-y-5">
    <div><h1 className="text-2xl font-bold">Document header</h1>
      <p className="mt-1 text-sm text-slate-600">Applies to prescriptions, invoices, receipts, credit notes and IPD statements, including reprints.</p>
    </div>
    <div className="grid items-start gap-5 lg:grid-cols-[19rem_1fr]">
      <section className="clinical-surface space-y-4 p-5">
        <h2 className="font-semibold">Hospital letterhead</h2>
        <p className="text-sm">Upload just the top banner with your logo, hospital name and contact details. Leave patient details out of the image.</p>
        <p className="text-sm text-slate-600">Recommended 1800 × 320 px<br/>PNG or JPEG · Up to 2 MB</p>
        <label className="clinical-button flex cursor-pointer items-center justify-center gap-2 focus-within:ring-2">
          <Upload size={16}/>{image ? 'Choose another image' : 'Choose image'}
          <input type="file" className="sr-only" accept="image/png,image/jpeg" disabled={busy || saved === undefined}
            onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void choose(file); }}/>
        </label>
        {draft && <p className="break-all text-sm">{draft.file.name}</p>}
        {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
        <p role="status" className="text-sm text-teal-800">{busy ? 'Working…' : notice}</p>
        <button className="w-full rounded-xl bg-sky-800 p-3 text-sm font-semibold text-white disabled:opacity-50"
          disabled={busy || !draft} onClick={() => draft && apply(draft.file)}>Save header</button>
        {draft ? <button disabled={busy} onClick={() => {setDraft(undefined); setError('');}}>Discard changes</button>
          : saved && <button className="text-sm text-red-800" disabled={busy} onClick={() => apply()}>Remove header</button>}
      </section>
      <section className="clinical-surface min-w-0 space-y-4 p-5">
        <div className="flex justify-between gap-2"><h2 className="font-semibold">Prescription preview</h2>
          <span className="text-sm text-sky-800">{draft ? 'Unsaved' : saved === undefined ? '' : saved ? 'Current' : 'Standard layout'}</span></div>
        <div className="rounded-lg border bg-white p-5 text-slate-800 shadow-sm">
          {image ? <img src={image} alt="Hospital letterhead" className="mx-auto max-h-32 w-full object-contain"/>
            : <div className="flex items-center justify-center gap-2 rounded border border-dashed py-7 text-sm text-slate-500">
              <ImagePlus size={18}/>{saved === undefined ? 'Header unavailable' : 'No image selected'}</div>}
          <h3 className="mt-5 border-b pb-2 font-bold">Clinical prescription</h3>
          <p className="mt-3 text-sm font-semibold">Sample patient · UHID-DEMO</p>
          <p className="text-sm">Age 35 yr · Female</p>
          <p className="mt-4 rounded bg-sky-50 p-3 text-sm">Pulse 72 bpm · SpO₂ 98%</p>
        </div>
        <p className="text-sm text-slate-600">Sample data only. Recorded vitals appear on clinical documents only.</p>
      </section>
    </div>
  </main>;
}
