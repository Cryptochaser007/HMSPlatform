import type { ReactNode } from 'react';

type Tone = 'neutral' | 'info' | 'positive' | 'warning' | 'danger' | 'purple';

export function StatusPill({ children, tone = 'neutral' }: { children: ReactNode; tone?: Tone }) {
  return <span className="status-pill" data-tone={tone}>{children}</span>;
}

const tones: Record<string, Tone> = {
  AVAILABLE: 'positive', OCCUPIED: 'info', MAINTENANCE: 'warning', RESERVED: 'purple',
  HOUSEKEEPING: 'warning', CLEANING: 'purple', COMPLETE: 'positive', COMPLETED: 'positive',
  SIGNED: 'positive', APPROVED: 'info', GIVEN: 'positive', DUE: 'info', STAT: 'danger',
  IN_PROGRESS: 'info', CHECKED_IN: 'warning', SCHEDULED: 'neutral', HELD: 'warning',
  REFUSED: 'danger', MISSED: 'danger', DISCHARGED: 'positive', CANCELLED: 'neutral',
};

export const statusText = (value: string) => value.toLowerCase().replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());

export function ClinicalStatus({ value, label }: { value: string; label?: string }) {
  return <StatusPill tone={tones[value]}>{label ?? statusText(value)}</StatusPill>;
}

export function ClearSelection({ onClick, disabled }: { onClick: () => void; disabled?: boolean }) {
  return <button type="button" className="clinical-button" onClick={onClick} disabled={disabled}>Clear selection</button>;
}

export function Skeleton({ label, rows = 3 }: { label: string; rows?: number }) {
  return <div className="clinical-skeleton" role="status">
    <span className="text-sm font-semibold text-slate-700">{label}</span>
    <div className="space-y-3" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => <span key={i} className="skeleton-line" />)}
    </div>
  </div>;
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="clinical-empty">
    <p className="font-semibold text-slate-800">{title}</p>
    {children && <p className="mt-1 text-sm text-slate-600">{children}</p>}
  </div>;
}
