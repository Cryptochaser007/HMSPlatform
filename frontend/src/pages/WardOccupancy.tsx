import { useEffect, useState } from 'react';
import { BedDouble, RefreshCw } from 'lucide-react';
import { Link } from 'react-router-dom';
import { ClinicalStatus, ClearSelection, EmptyState, Skeleton } from '../components/ui/ClinicalUI';
import { cardFocusState, FocusCard, useFocusGroup } from '../components/ui/FocusCard';
import { useAuth } from '../context/AuthContext';
import { wardsApi } from '../services/api';
import { wardLabels } from '../types';
import type { WardOccupancyStats, WardType } from '../types';

type InventoryState =
  | { status: 'loading' | 'error' }
  | { status: 'loaded'; inventory: WardOccupancyStats };

export function WardOccupancy() {
  const { user } = useAuth();
  const [state, setState] = useState<InventoryState>({ status: 'loading' });
  const [revision, setRevision] = useState(0);
  const [filter, setFilter] = useState<WardType | 'ALL'>('ALL');
  const wards = useFocusGroup();
  const beds = useFocusGroup();

  useEffect(() => {
    const controller = new AbortController();
    void wardsApi.getOccupancy(controller.signal).then(inventory => {
      if (controller.signal.aborted) return;
      setState(Array.isArray(inventory?.wards) ? { status: 'loaded', inventory } : { status: 'error' });
    }).catch(() => { if (!controller.signal.aborted) setState({ status: 'error' }); });
    return () => controller.abort();
  }, [revision]);

  function refreshInventory() {
    setState({ status: 'loading' });
    setRevision(previous => previous + 1);
  }

  function clear() { wards.clear(); beds.clear(); }

  const inventory = state.status === 'loaded' ? state.inventory : null;
  const wardTypes = [...new Set(inventory?.wards.map(ward => ward.ward_type))];
  const selectedType = filter !== 'ALL' && wardTypes.includes(filter) ? filter : 'ALL';
  const visibleWards = inventory?.wards.filter(ward => selectedType === 'ALL' || ward.ward_type === selectedType);
  const census = inventory ? [
    ['Total beds', inventory.total_beds], ['Available', inventory.available], ['Occupied', inventory.occupied],
    ['Maintenance', inventory.maintenance], ['Reserved', inventory.reserved],
  ] : [];

  return <div className="space-y-5">
    <header className="clinical-pagebar">
      <div className="flex items-center gap-3">
        <span className="rounded-xl bg-sky-100 p-3 text-sky-800"><BedDouble size={24} aria-hidden="true" /></span>
        <div><h1>Ward and bed inventory</h1>
          {inventory && <p className="mt-1 text-sm text-slate-600 tabular-nums">Hospital occupancy {inventory.occupancy_rate}%</p>}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {user?.role === 'HOSPITAL_ADMIN' && <Link to="/wards/setup" className="clinical-primary">Ward and bed setup</Link>}
        <button type="button" onClick={refreshInventory} disabled={state.status === 'loading'} className="clinical-button">
          <RefreshCw size={16} aria-hidden="true" /> Refresh beds
        </button>
      </div>
    </header>
    {state.status === 'loading' && <Skeleton label="Loading bed inventory" rows={4} />}
    {state.status === 'error' && <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
      Bed inventory could not be loaded. Use Refresh beds to try again.
    </p>}
    {inventory && <>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {census.map(([label,value]) => <div key={label} className="clinical-surface p-4">
          <dt className="text-sm font-medium text-slate-600">{label}</dt><dd className="mt-1 text-2xl font-semibold tabular-nums">{value}</dd>
        </div>)}
      </dl>
      {inventory.total_beds === 0 ? <EmptyState title="No beds configured">Set up wards to populate this inventory.</EmptyState> : <>
        <div className="clinical-surface flex flex-wrap items-end justify-between gap-3 p-3">
          <label className="text-sm font-medium">Ward type
            <select value={selectedType} className="clinical-field" onChange={event => { setFilter(event.target.value as WardType | 'ALL'); clear(); }}>
              <option value="ALL">All hospital wards</option>
              {wardTypes.map(type => <option key={type} value={type}>{wardLabels[type]}</option>)}
            </select>
          </label>
          {(beds.selected || wards.selected) && <ClearSelection onClick={clear} />}
        </div>
        {visibleWards?.map(ward => <section key={ward.id} {...cardFocusState(wards.selected,ward.id)} className="clinical-surface focus-surface space-y-3 p-4">
          <h2><FocusCard itemId={ward.id} visual="trigger" selectedId={wards.selected} onSelect={id => { beds.clear(); wards.toggle(id); }}
            className="flex w-full flex-wrap items-center justify-between gap-2 rounded-xl px-2">
            <span className="text-lg font-semibold">{ward.name}</span>
            <span className="text-sm font-medium text-slate-600">{wardLabels[ward.ward_type]} · Floor {ward.floor} · {ward.beds.length} beds</span>
          </FocusCard></h2>
          {!ward.beds.length && <EmptyState title="No beds in this ward" />}
          <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {ward.beds.map(bed => <li key={bed.id}>
              <FocusCard itemId={bed.id} selectedId={beds.selected} onSelect={id => { wards.clear(); beds.toggle(id); }}
                className="flex min-h-16 w-full flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
                <span className="inline-flex items-center gap-2 font-semibold tabular-nums"><BedDouble size={18} className="text-sky-800" aria-hidden="true" />{bed.bed_number}</span>
                <ClinicalStatus value={bed.status} />
              </FocusCard>
            </li>)}
          </ul>
        </section>)}
      </>}
    </>}
  </div>;
}
