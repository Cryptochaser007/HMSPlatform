import { useState } from 'react';

export type Range = { date_from: string; date_to: string };
export function period(key = 'Today'): Range {
  const end = new Date(Date.now() + 19800000);
  const start = new Date(end);
  if (key === 'Yesterday') {
    start.setUTCDate(start.getUTCDate() - 1);
    end.setTime(start.getTime());
  }
  if (key === 'Last 7 Days') start.setUTCDate(start.getUTCDate() - 6);
  if (key === 'This Month') start.setUTCDate(1);
  return { date_from: start.toISOString().slice(0, 10), date_to: end.toISOString().slice(0, 10) };
}
export function BillingRange({
  value,
  onChange,
  initial,
}: {
  value: Range;
  onChange: (range: Range) => void;
  initial: string;
}) {
  const [preset, set] = useState(initial);
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <select
        aria-label="Reporting period in India"
        className="clinical-field"
        value={preset}
        onChange={(e) => {
          const key = e.target.value;
          set(key);
          if (key === 'All dates') onChange({ date_from: '', date_to: '' });
          else if (key !== 'Custom Range' || !value.date_from) onChange(period(key));
        }}
      >
        {[
          ...(initial === 'All dates' ? ['All dates'] : []),
          'Today',
          'Yesterday',
          'Last 7 Days',
          'This Month',
          'Custom Range',
        ].map((k) => (
          <option key={k}>{k}</option>
        ))}
      </select>
      {preset === 'Custom Range' ? (
        <>
          {(['date_from', 'date_to'] as const).map((key, i) => (
            <label key={key}>
              {i ? 'To' : 'From'}{' '}
              <input
                type="date"
                className="clinical-field"
                value={value[key]}
                min={i ? value.date_from : undefined}
                max={!i ? value.date_to : undefined}
                onChange={(e) => {
                  if (e.target.value) onChange({ ...value, [key]: e.target.value });
                }}
              />
            </label>
          ))}
        </>
      ) : (
        value.date_from && (
          <span className="text-slate-600">
            {value.date_from} – {value.date_to} IST
          </span>
        )
      )}
    </div>
  );
}
