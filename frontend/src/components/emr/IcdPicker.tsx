import { useEffect, useId, useMemo, useState } from 'react';
import catalogue from '../../data/icd102019syst_codes.txt?url';

type Entry = { code: string; name: string; search: string };
let pending: Promise<Entry[]> | undefined;

function loadCodes() {
  return pending ??= fetch(catalogue).then(async response => {
    if (!response.ok) throw Error();
    const rows = (await response.text()).trim().split(/\r?\n/).map(line => {
      const fields = line.split(';');
      const code = fields[6], name = fields[8];
      return { code, name, search: (code + ' ' + code.replace('.', '') + ' ' + name).toLowerCase() };
    });
    if (rows.length !== 12221) throw Error();
    return rows;
  }).catch(error => { pending = undefined; throw error; });
}

export function IcdPicker({ code, select, disabled }: {
  code: string; select: (code: string, name: string) => void; disabled: boolean;
}) {
  const id = useId();
  const [rows, setRows] = useState<Entry[]>([]);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const [limit, setLimit] = useState(40);
  const [recent, setRecent] = useState<Entry[]>([]);
  const [query, setQuery] = useState('');
  useEffect(() => {
    if (!open || rows.length) return;
    let live = true;
    setFailed(false);
    loadCodes().then(data => { if (live) setRows(data); }, () => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [open, rows.length]);
  const matches = useMemo(() => {
    const terms = query.trim().toLowerCase().split(/\s+/);
    if (!terms[0]) return [...recent, ...rows.filter(row => !recent.includes(row))];
    const found = rows.filter(row => terms.every(term => row.search.includes(term)));
    const first = found.find(row => row.code.replace('.', '') === query.trim().toUpperCase().replace('.', ''));
    return first ? [first, ...found.filter(row => row !== first)] : found;
  }, [rows, query, recent]);
  const visible = matches.slice(0, limit);
  useEffect(() => {
    if (open) document.getElementById(id + '-' + index)?.scrollIntoView({ block: 'nearest' });
  }, [open, index, id]);
  function close() { setOpen(false); setQuery(''); setIndex(0); setLimit(40); }
  function choose(row: Entry) {
    select(row.code, row.name);
    setRecent(old => [row, ...old.filter(item => item !== row)].slice(0, 5));
    close();
  }
  return <div className="relative min-w-0 text-sm" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) close();
  }}>
    <label htmlFor={id} className="font-medium">ICD-10 code</label>
    <div className="flex gap-2">
      <input id={id} type="text" role="combobox" aria-autocomplete="list" autoComplete="off"
        disabled={disabled} aria-expanded={open} aria-controls={id+'-list'}
        aria-activedescendant={open && visible[index] ? id+'-'+index : undefined}
        className="clinical-field w-full min-w-0" placeholder={code || 'Search code or diagnosis'}
        value={open ? query : code} onFocus={() => setOpen(true)} onClick={() => setOpen(true)}
        onChange={e => { setQuery(e.target.value); setOpen(true); setIndex(0); setLimit(40); }}
        onKeyDown={e => {
          if (e.key === 'Escape') { e.stopPropagation(); close(); }
          if (e.key === 'Enter' && open) {
            e.preventDefault();
            if (visible[index]) choose(visible[index]);
          }
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault(); setOpen(true);
            const next = Math.max(0, Math.min(matches.length-1,index+(e.key==='ArrowDown'?1:-1)));
            if (next >= limit) setLimit(limit+40);
            setIndex(next);
          }
        }}/>
      {code && !disabled && <button type="button" className="clinical-button"
        onClick={() => { select('', ''); close(); }}>Clear</button>}
    </div>
    {open && <div className="absolute z-30 mt-1 w-full rounded-xl border bg-white shadow-xl">
      <div role="status" className="p-2 text-xs text-slate-600">
        {failed ? 'Catalogue unavailable. Enter a diagnosis manually or reopen to retry.' :
          !rows.length ? 'Loading ICD-10…' : !matches.length ? 'No match. Use the diagnosis field for free text.' :
          (query ? matches.length+' matches' : recent.length ? 'Recent selections first' : 'All codes')+' · Select a result to apply'}
      </div>
      <ul id={id+'-list'} role="listbox" aria-label="ICD-10 diagnoses" className="max-h-64 overflow-auto"
        onScroll={e => {
          const list=e.currentTarget;
          if (list.scrollTop+list.clientHeight >= list.scrollHeight-20 && limit<matches.length) setLimit(limit+40);
        }}>
        {visible.map((row,i) => <li id={id+'-'+i} key={row.code} role="option" aria-selected={index===i}
          onMouseDown={e => e.preventDefault()} onClick={() => choose(row)}
          className={'flex min-h-11 cursor-pointer gap-3 px-3 py-2 hover:bg-sky-50 '+(index===i?'bg-sky-100':'')}>
          <strong className="min-w-14 text-sky-900">{row.code}</strong><span>{row.name}</span>
        </li>)}
      </ul>
    </div>}
    <small className="text-slate-600">WHO ICD-10 · 2019 · © WHO · CC BY-ND 3.0 IGO</small>
  </div>;
}
