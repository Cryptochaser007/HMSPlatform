import { useRef, useState, type FormEvent } from 'react';
import { PackagePlus } from 'lucide-react';
import { patientError, pharmacyApi, type MedicineMatch } from '../api';
import { MedicineCatalog, MedicineStock } from '../components/emr/MedicineCatalog';
import { ModulePortal } from './ModulePortal';
import { useAuth } from '../context/AuthContext';

const batchFields = [
  { name: 'batch_number', label: 'Batch number', type: 'text', maxLength: 100 },
  { name: 'expiry_date', label: 'Expiry date', type: 'date' },
  { name: 'quantity_in_stock', label: 'Quantity', type: 'number', min: '1', step: '1' },
  { name: 'unit_price', label: 'Unit price (INR)', type: 'number', min: '0', step: '0.01' },
  { name: 'mrp', label: 'MRP (INR)', type: 'number', min: '0', step: '0.01' },
  { name: 'gst_percentage', label: 'GST (%)', type: 'number', min: '0', max: '100', step: '0.01' },
];

export function Pharmacy() {
  const { user, refreshProfile } = useAuth();
  const [mode, setMode] = useState<boolean>();
  const inhouse = mode ?? !!user?.has_inhouse_pharmacy;
  const isAdmin = user?.role === 'HOSPITAL_ADMIN';
  const canReceive = inhouse && (isAdmin || user?.role === 'PHARMACIST');
  const canReadCatalog = isAdmin || ['PHARMACIST', 'DOCTOR', 'SUPER_ADMIN'].includes(user?.role ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [batchError, setBatchError] = useState('');
  const [query, setQuery] = useState('');
  const [medicine, setMedicine] = useState<MedicineMatch>();
  const [catalogQuery, setCatalogQuery] = useState('');
  const [catalogMedicine, setCatalogMedicine] = useState<MedicineMatch>();
  const dialog = useRef<HTMLDialogElement>(null);
  const form = useRef<HTMLFormElement>(null);

  async function updateMode() {
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await pharmacyApi.setMode(!inhouse);
      setMode(result.has_inhouse_pharmacy);
      setCatalogMedicine(undefined); setCatalogQuery('');
      await refreshProfile();
      setNotice('Pharmacy mode saved.');
    } catch (failure) { setError(patientError(failure)); }
    finally { setBusy(false); }
  }

  function openStockIn() {
    setQuery(''); setMedicine(undefined); setBatchError(''); setNotice('');
    form.current?.reset();
    dialog.current?.showModal();
  }

  async function receive(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!medicine || !canReceive || busy) return;
    const fields = new FormData(event.currentTarget);
    const value = (key: string) => String(fields.get(key) ?? '').trim();
    setBusy(true); setBatchError('');
    try {
      await pharmacyApi.stockIn({
        drug_id: medicine.id, batch_number: value('batch_number'), expiry_date: value('expiry_date'),
        quantity_in_stock: Number(value('quantity_in_stock')), unit_price: value('unit_price'),
        mrp: value('mrp'), gst_percentage: value('gst_percentage'),
      });
      dialog.current?.close();
      setCatalogMedicine(undefined); setCatalogQuery('');
      setNotice('Batch added to your hospital inventory.');
    } catch (failure) { setBatchError(patientError(failure)); }
    finally { setBusy(false); }
  }

  return <div className="space-y-5">
    {(isAdmin || canReadCatalog) && <section className="clinical-surface space-y-4 p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold text-slate-900">Pharmacy mode</h2>
          <p className="text-sm text-slate-700">{inhouse ? 'In-house pharmacy · Hospital stock appears in medicine search.' : 'Clinic · Prescribe from the full catalog.'}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {isAdmin && <button className="clinical-button" type="button" disabled={busy} onClick={() => void updateMode()}>
            {inhouse ? 'Switch to clinic mode' : 'Enable in-house pharmacy'}
          </button>}
          {canReceive && <button className="clinical-primary" type="button" onClick={openStockIn}>
            <PackagePlus className="h-4 w-4" aria-hidden /> Stock in
          </button>}
        </div>
      </div>
      {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
      <MedicineCatalog value={catalogQuery} selected={catalogMedicine?.id} inhouse={inhouse}
        onChange={value => { setCatalogQuery(value); setCatalogMedicine(undefined); }}
        onPick={item => { setCatalogQuery(item.name); setCatalogMedicine(item); }} />
      {inhouse && catalogMedicine && <MedicineStock medicine={catalogMedicine} />}
    </section>}
    <ModulePortal title="Pharmacy" description="Medication dispensing and pharmacy operations." endpoint="/pharmacy/drugs" />
    <dialog className="w-[min(42rem,calc(100%-2rem))] rounded-xl p-0 backdrop:bg-slate-950/50" ref={dialog}
      aria-labelledby="stock-in-title" onCancel={event => { if (busy) event.preventDefault(); }}>
      <form ref={form} onSubmit={receive} className="space-y-4 p-5 sm:p-6">
        <h2 id="stock-in-title" className="text-lg font-semibold text-slate-900">Receive medicine batch</h2>
        <MedicineCatalog value={query} selected={medicine?.id} inhouse={inhouse} allowStockFilter={false}
          onChange={value => { setQuery(value); setMedicine(undefined); }}
          onPick={item => { setQuery(item.name); setMedicine(item); }} />
        <div className="grid gap-3 sm:grid-cols-2">
          {batchFields.map(({ name, label, ...input }) => <label key={name} className="text-sm font-semibold">{label}
            <input name={name} {...input} required className="clinical-field mt-1 w-full" />
          </label>)}
        </div>
        {batchError && <p role="alert" className="text-sm text-rose-700">{batchError}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="clinical-button" disabled={busy} onClick={() => dialog.current?.close()}>Cancel</button>
          <button className="clinical-primary" disabled={!medicine || busy} type="submit">Add stock</button>
        </div>
      </form>
    </dialog>
  </div>;
}
