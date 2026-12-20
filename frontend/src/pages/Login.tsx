import React, { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { version } from '../../package.json';
import { useAuth } from '../context/AuthContext';
import { authApi, departmentApi, type LoginPortal } from '../services/api';
import {
  Lock,
  Mail,
  ShieldAlert,
  ArrowRight,
  Stethoscope,
  Building2,
  Users,
  ChevronRight,
  CheckCircle2,
} from 'lucide-react';

export const Login = ({ portal, signup = false }: { portal?: LoginPortal; signup?: boolean }) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const { state } = useLocation();
  const [successMsg, setSuccessMsg] = useState<string | null>(state?.registered === true ? 'Hospital registered. Sign in with your administrator account.' : null);
  const [loading, setLoading] = useState(false);

  // Signup fields
  const [fullName, setFullName] = useState('');
  const [hospitalName, setHospitalName] = useState('');
  const [hospitalSlug, setHospitalSlug] = useState('');
  const [signupEmail, setSignupEmail] = useState('');
  const [signupPassword, setSignupPassword] = useState('');

  const [catalog, setCatalog] = useState<Record<string, string[]>>({});
  const [departments, setDepartments] = useState<string[]>([]);
  useEffect(() => {
    if (signup) departmentApi.catalog().then(setCatalog).catch(() => setError('Could not load departments. Refresh to try again.'));
  }, [signup]);

  const { login } = useAuth();
  const navigate = useNavigate();

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      await login(email.trim(), password, portal);
      navigate('/', { replace: true });
    } catch (err: any) {
      setPassword('');
      setError(err.response?.status === 401 ? 'Invalid username and/or password'
        : err.response?.status === 429 ? 'Too many attempts. Please try again later.'
        : 'Sign-in is temporarily unavailable. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  const handleSignupSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      if (!departments.some(name => name !== "Outpatient Department (OPD)")) {
        setError("Select at least one clinical department.");
        return;
      }
      await authApi.registerHospital({
        hospital_name: hospitalName,
        slug: hospitalSlug,
        admin_email: signupEmail,
        admin_password: signupPassword,
        admin_name: fullName,
        departments,
      });

      setSuccessMsg(`Hospital registered for ${fullName}. Signing you in…`);
      // Auto login with new credentials
      try {
        await login(signupEmail, signupPassword, 'hospital-admin');
        navigate('/');
      } catch {
        setSignupPassword('');
        navigate('/login/hospital-admin', { replace: true, state: { registered: true } });
      }
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      if (typeof detail === 'string') {
        setError(detail);
      } else if (Array.isArray(detail)) {
        setError(detail.map((d: any) => d.msg || 'Validation failed').join(', '));
      } else {
        setError(err.message || 'Failed to create account. Please check inputs.');
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="clinical-canvas clinical-auth grid min-h-screen items-center px-4 py-4 sm:py-10">
      <div className="clinical-surface mx-auto w-full max-w-[36rem] overflow-hidden">
        <header className="relative isolate overflow-hidden bg-slate-950 p-6 text-white sm:p-8">
          <div aria-hidden="true" className="absolute -right-14 -top-24 -z-10 h-64 w-64 rounded-full border-[32px] border-sky-400/15 bg-sky-400/5" />
          <div className="mb-6 flex items-center gap-3 text-sm font-semibold text-sky-200"><span className="rounded-lg bg-white/10 p-2"><Stethoscope size={19} aria-hidden="true" /></span>HMS Platform
            <span className="ml-auto rounded-full border border-sky-200/30 bg-white/10 px-2.5 py-1 text-xs font-medium tabular-nums text-sky-100">v{version}</span>
          </div>
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{signup ? 'Register your hospital' : portal === 'doctor' ? 'Doctor sign-in' : portal === 'staff' ? 'Staff sign-in' : portal === 'hospital-admin' ? 'Hospital administrator sign-in' : 'Choose your sign-in'}</h1>
          {portal && <p className="mt-2 text-sm text-slate-300">Use your individual hospital account.</p>}
        </header>
        {/* Alerts */}
        <div className="px-6 empty:hidden pt-4" aria-live="polite">
          {error && (
            <div className="p-3 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-xs flex items-center gap-2 mb-3">
              <ShieldAlert className="w-4 h-4 shrink-0" />
              <span role="alert">{error}</span>
            </div>
          )}
          {successMsg && (
            <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-lg text-emerald-700 text-xs flex items-center gap-2 mb-3">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>{successMsg}</span>
            </div>
          )}
        </div>

        {/* Sign In Form */}
        {portal && (
          <form onSubmit={handleLoginSubmit} className="space-y-5 p-6 pt-2 sm:px-8" aria-busy={loading}>
            <div>
              <label htmlFor="login-email" className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1">
                Work email
              </label>
              <div className="relative">
                <Mail className="absolute left-3 top-[.95rem] h-4 w-4 text-slate-500" />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  autoComplete="username" id="login-email"
                  className="clinical-field !pl-10"
                />
              </div>
            </div>

            <div>
              <label htmlFor="login-password" className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1">
                Password
              </label>
              <div className="relative">
                <Lock className="absolute left-3 top-[.95rem] h-4 w-4 text-slate-500" />
                <input
                  type="password"
                  required
                  autoComplete="current-password" id="login-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  className="clinical-field !pl-10"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="clinical-primary w-full"
            >
              {loading ? (
                <span>Signing in…</span>
              ) : (
                <>
                  Sign in
                  <ArrowRight className="w-4 h-4" />
                </>
              )}
            </button>
          </form>
        )}

        {signup && (
          <form onSubmit={handleSignupSubmit} className="space-y-5 p-6 pt-2 sm:px-8" aria-busy={loading}>
            <label className="block text-sm font-medium">
              Hospital name
              <input required minLength={2} maxLength={255} value={hospitalName}
                onChange={(e) => setHospitalName(e.target.value)}
                className="clinical-field" />
            </label>
            <label className="block text-sm font-medium">
              Hospital slug
              <input required minLength={2} maxLength={80} pattern="[a-z0-9]+(-[a-z0-9]+)*"
                placeholder="city-general-hospital" value={hospitalSlug}
                onChange={(e) => setHospitalSlug(e.target.value)}
                className="clinical-field" />
            </label>
            <fieldset className="space-y-2">
              <legend className="font-semibold">Hospital departments and services</legend>
              <p className="text-xs text-slate-600">Select the departments your hospital offers. Include at least one clinical department for doctor assignments.</p>
              {Object.entries(catalog).map(([group, names]) => <details key={group} open={group.startsWith('Core')} className="rounded border p-2">
                <summary className="cursor-pointer text-sm font-medium">{group}</summary>
                {names.map(name => <label key={name} className="mt-2 flex items-start gap-2 text-sm">
                  <input type="checkbox" checked={departments.includes(name)} onChange={e => {
                    const checked = e.target.checked;
                    setDepartments(prev => checked ? [...prev, name] : prev.filter(item => item !== name));
                  }} />{name}
                </label>)}
              </details>)}
            </fieldset>
            <label className="block text-sm font-medium">
              Administrator name
              <input required minLength={2} maxLength={255} value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="clinical-field" />
            </label>
            <label className="block text-sm font-medium">
              Administrator email
              <input required type="email" autoComplete="email" value={signupEmail}
                onChange={(e) => setSignupEmail(e.target.value)}
                className="clinical-field" />
            </label>
            <label className="block text-sm font-medium">
              Password
              <input required type="password" autoComplete="new-password" minLength={8} maxLength={72}
                value={signupPassword} onChange={(e) => setSignupPassword(e.target.value)}
                className="clinical-field" />
            </label>

            <button type="submit" disabled={loading}
              className="clinical-primary w-full">
              {loading ? 'Registering hospital…' : 'Register Hospital'}
            </button>
          </form>
        )}

        <nav aria-label="Account access" className="grid gap-2 border-t border-slate-200 p-6">
          {([
            ['hospital-admin', 'Hospital administrator', 'Manage staff and hospital setup.', Building2],
            ['doctor', 'Doctor', 'Open consultations and prescriptions.', Stethoscope],
            ['staff', 'Staff', 'For nursing, reception, pharmacy, and other teams.', Users],
          ] as const).filter(([id]) => id !== portal).map(([id, title, description, Icon]) =>
            <Link key={id} to={'/login/' + id} className="flex min-h-14 items-center gap-3 rounded-xl border border-slate-200 bg-white px-3 py-2 text-slate-800 transition-colors hover:border-sky-300 hover:bg-sky-50">
              <span className="rounded-lg bg-sky-50 p-2 text-sky-800"><Icon size={18} aria-hidden="true" /></span>
              <span className="min-w-0 flex-1"><strong>{title} sign-in</strong>
                {!portal && !signup && <span className="mt-0.5 block text-sm font-normal text-slate-600">{description}</span>}
              </span>
              <ChevronRight size={17} className="shrink-0 text-slate-600" aria-hidden="true" />
            </Link>
          )}
        </nav>
        {!signup && <section className="border-t border-sky-200 bg-sky-50 px-6 py-5">
          <p className="mb-3 text-center text-sm font-medium text-slate-700">New hospital or clinic?</p>
          <Link to="/login/register" className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-sky-700 px-4 py-3 font-semibold text-white shadow-sm transition-colors hover:bg-sky-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-700">
            <Building2 size={20} aria-hidden="true" /> Register Hospital <ArrowRight size={18} aria-hidden="true" />
          </Link>
        </section>}
      </div>
    </main>
  );
};
