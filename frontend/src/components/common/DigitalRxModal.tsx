import { Skeleton } from '../ui/ClinicalUI';
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { Printer, X } from 'lucide-react';
import api, { patientsApi } from '../../services/api';
import type { PrescriptionItem, RecordedVitals } from '../../types';

interface DigitalRxModalProps {
  onClose: () => void;
  patientId: string;
  doctorName?: string;
  department: string;
  diagnosis: string;
  prescriptions: PrescriptionItem[];
  signed?: boolean;
  vitals?: RecordedVitals;
  issuedAt?: string | null;
}

type PatientLookup =
  | { status: 'loading' | 'unavailable' }
  | { status: 'verified'; name: string; uhid: string; details: string; header: string | null };

export const DigitalRxModal = ({
  onClose, patientId, doctorName, department, diagnosis, prescriptions, signed, vitals, issuedAt,
}: DigitalRxModalProps) => {
  const [lookup, setLookup] = useState<PatientLookup>({ status: 'loading' });

  const readings: [string, string][] = [];
  const systolic = vitals?.bp_systolic, diastolic = vitals?.bp_diastolic;
  if (systolic != null && diastolic != null) readings.push(['Blood pressure', systolic+'/'+diastolic+' mmHg']);
  else if (systolic != null) readings.push(['Systolic', systolic+' mmHg']);
  else if (diastolic != null) readings.push(['Diastolic', diastolic+' mmHg']);
  for (const [key,label,unit] of [
    ['pulse','Pulse',' bpm'], ['spo2','SpO₂','%'], ['temperature','Temperature',' °C'],
    ['respiratory_rate','Resp. rate','/min'], ['weight','Weight',' kg'], ['height','Height',' cm'], ['bmi','BMI',''],
  ] as const) {
    if (vitals?.[key] != null) readings.push([label, vitals[key]+unit]);
  }
  useEffect(() => {
    setLookup({status:'loading'});
    let open = true;

    async function verifyPatient() {
      try {
        const [patient, response] = await Promise.all([
          patientsApi.get(patientId), api.get('/tenants/document-header'),
        ]);
        const header = response.data.image;
        if (header) {
          const image = new Image();
          image.src = header;
          await image.decode();
        }
        const firstName = patient?.first_name?.trim();
        const lastName = patient?.last_name?.trim();
        const uhid = patient?.registration_number?.trim();
        if (!open) return;
        if (patient?.id === patientId && firstName && lastName && uhid) {
          const date = new Date(issuedAt || Date.now());
          const today = new Date(date.getTime() + 330 * 60000).toISOString().slice(0,10);
          const dob = patient.date_of_birth;
          const years = Number(today.slice(0,4)) - Number(dob.slice(0,4)) - Number(today.slice(5) < dob.slice(5));
          const age = years ? years+' yr' : (Date.parse(today)-Date.parse(dob))/86400000+' days';
          setLookup({ status: 'verified', name: firstName + ' ' + lastName, uhid, header,
            details: 'Age '+age+' · '+patient.gender });
          return;
        }
      } catch {
        // Keep printing blocked if the patient cannot be retrieved.
      }
      if (open) setLookup({ status: 'unavailable' });
    }

    void verifyPatient();
    return () => { open = false; };
  }, [patientId, issuedAt]);

  function printPrescription() {
    if (lookup.status === 'verified') window.print();
  }

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="rx-preview-title"
      className="rx-preview fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-slate-900/60 p-4 print:static print:block print:overflow-visible print:bg-white print:p-0"
    >
      <style media="print">{'body > :not(.rx-preview) { display: none !important; }'}</style>
      <div className="clinical-surface w-full max-w-3xl overflow-hidden shadow-xl print:max-w-none print:overflow-visible print:rounded-none print:shadow-none">
        <div className="flex items-center justify-between bg-slate-950 px-5 py-3 text-white print:hidden">
          <h2 id="rx-preview-title" className="text-sm font-bold">Prescription Preview</h2>
          <button type="button" onClick={onClose} className="grid h-11 w-11 place-items-center rounded-xl hover:bg-white/10" aria-label="Close prescription preview">
            <X className="h-4 w-4" />
          </button>
        </div>

        {lookup.status === 'loading' && (
          <div className="p-5 print:hidden"><Skeleton label="Verifying the selected patient" rows={2} /></div>
        )}
        {lookup.status === 'unavailable' && (
          <p role="alert" className="p-6 text-sm text-rose-700 print:hidden">
            The selected patient could not be verified. Printing is unavailable.
          </p>
        )}
        {lookup.status === 'verified' && (
          <article id="printable-rx" className="max-h-[65vh] space-y-6 overflow-y-auto p-6 print:max-h-none print:overflow-visible">
            {lookup.header && <img src={lookup.header} alt="Hospital letterhead" className="mx-auto max-h-32 w-full object-contain" />}
            <header className="border-b border-slate-800 pb-4">
              <h3 className="text-xl font-bold text-slate-900">{signed ? 'Signed Prescription' : 'Draft Prescription'}</h3>
              <p className="text-sm text-slate-600">{department}</p>
              {doctorName && <p className="text-sm text-slate-600">Prepared by {doctorName}</p>}
            </header>

            <dl className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 p-3 text-sm">
              <div>
                <dt className="text-slate-600">Patient Name</dt>
                <dd className="font-bold text-slate-900">{lookup.name}</dd>
                <dd>{lookup.details}</dd>
              </div>
              <div>
                <dt className="text-slate-600">UHID</dt>
                <dd className="font-mono font-bold text-slate-900">{lookup.uhid}</dd>
              </div>
            </dl>

            {(diagnosis || readings.length > 0) && (
              <section className="space-y-3">
                <h4 className="font-bold text-slate-900">Clinical details</h4>
                {diagnosis && <div>
                  <p className="text-xs font-semibold text-slate-600">Provisional clinical diagnosis</p>
                  <p className="mt-1 whitespace-pre-wrap break-words font-semibold">{diagnosis}</p>
                </div>}
                {readings.length > 0 && <div className="break-inside-avoid">
                  <p className="mb-1 text-xs font-semibold text-slate-600">Vitals</p>
                  <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-slate-200 sm:grid-cols-4 print:grid-cols-4">
                    {readings.map(([label,value]) => <div key={label} className="bg-slate-50 px-3 py-2">
                      <dt className="text-xs font-semibold text-slate-600">{label}</dt>
                      <dd className="mt-1 text-sm font-bold tabular-nums text-slate-950">{value}</dd>
                    </div>)}
                  </dl>
                </div>}
              </section>
            )}

            <section>
              <h4 className="mb-2 text-sm font-bold text-slate-700">Prescribed Medications (Rx)</h4>
              <table className="w-full border-collapse text-left text-xs">
                <thead className="border-b border-slate-200">
                  <tr>
                    <th className="p-2">Drug &amp; Formulation</th>
                    <th className="p-2">Dosage</th>
                    <th className="p-2">Frequency / Timing</th>
                    <th className="p-2">Duration / Qty</th>
                    <th className="p-2">Instructions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {prescriptions.map((item, index) => (
                    <tr key={index} className="print:break-inside-avoid">
                      <td className="p-2 font-bold">{item.drug_name}
                        {item.snomed_ct_code && <span className="block font-normal">SNOMED CT {item.snomed_ct_code}</span>}
                      </td>
                      <td className="p-2">{item.dosage}</td>
                      <td className="p-2">{[item.frequency, ...(item.meal_timing ?? [])].join(' · ')}</td>
                      <td className="p-2 tabular-nums">
                        {item.duration_days} {item.duration_days === 1 ? 'day' : 'days'}
                        {item.quantity != null && <span className="block">Qty {item.quantity}</span>}
                      </td>
                      <td className="p-2">{item.instructions}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </article>
        )}

        <div className="flex justify-end gap-2 border-t border-slate-200 bg-slate-50 p-4 print:hidden">
          <button
            type="button"
            onClick={printPrescription}
            disabled={lookup.status !== 'verified'}
            className="flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-bold disabled:opacity-50"
          >
            <Printer className="h-4 w-4" /> Print Prescription
          </button>
          <button type="button" onClick={onClose} className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-bold text-white">
            Close
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
};
