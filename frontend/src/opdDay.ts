import { useEffect, useState } from 'react';
import type { Encounter } from './types';

const zone = 'Asia/Kolkata';
const day = new Intl.DateTimeFormat('sv-SE', { timeZone: zone });
export const opdDay = (value = Date.now()) => day.format(value);
export const arrival = (v: Encounter) => Date.parse(v.check_in_time || v.appointment_time || v.created_at);
export const visitDay = (v: Encounter) => opdDay(arrival(v));
export const displayTime = (v: Encounter, date = false) =>
  new Date(arrival(v)).toLocaleString('en-IN', {
    timeZone: zone, ...(date ? {dateStyle: 'medium' as const} : {}), timeStyle: 'short',
  });
export const isEarlierWait = (v: Encounter, today: string) =>
  v.encounter_type === 'OPD' && v.status === 'CHECKED_IN' && visitDay(v) < today;

export function useOpdDay() {
  const [today, setToday] = useState(() => opdDay());
  useEffect(() => {
    const sync = () => setToday(opdDay());
    const timer = window.setInterval(sync, 15000);
    document.addEventListener('visibilitychange', sync);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', sync);
    };
  }, []);
  return today;
}
