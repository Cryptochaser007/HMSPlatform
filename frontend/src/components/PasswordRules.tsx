import { Check } from 'lucide-react';

export function passwordPolicy(password: string) {
  const rules = [
    ['At least 10 characters', Array.from(password).length >= 10],
    ['Uppercase letter (A-Z)', /[A-Z]/.test(password)],
    ['Lowercase letter (a-z)', /[a-z]/.test(password)],
    ['Number (0-9)', /[0-9]/.test(password)],
    ['Symbol such as ! @ # $ %', /[\x21-\x2f\x3a-\x40\x5b-\x60\x7b-\x7e]/.test(password)],
  ] as const;
  const tooLong = new TextEncoder().encode(password).length > 72;
  return {rules, tooLong, valid: !tooLong && rules.every(([,met]) => met)};
}

export function PasswordRules({password}: {password: string}) {
  const {rules, tooLong} = passwordPolicy(password);
  return <>
    <ul id="password-rules" className="grid gap-2 text-sm sm:grid-cols-2">
      {rules.map(([label,met])=><li key={label} className={'flex items-center gap-2 '+(met?'text-emerald-800':'text-slate-600')}>
        <span className={'grid h-4 w-4 place-items-center rounded-full border '+(met?'bg-emerald-700 text-white':'border-slate-400')}>
          {met && <Check size={12} aria-hidden/>}
        </span><span className="sr-only">{met?'Met':'Required'}</span>{label}
      </li>)}
    </ul>
    <p aria-live="polite" className={tooLong?'text-sm text-red-700':'sr-only'}>
      {tooLong?'Shorten your password to 72 UTF-8 bytes or fewer.':rules.filter(([,met])=>met).length+' of 5 requirements met'}
    </p>
  </>;
}
