import React, { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { authApi, departmentApi, type LoginPortal } from '../services/api';
import {
  Lock,
  Mail,
  ShieldAlert,
  ArrowRight,
  Stethoscope,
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
      const profile = await login(email.trim(), password, portal);
      navigate(profile.role === 'DOCTOR' ? '/emr' : '/', { replace: true });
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
    <main className="min-h-screen bg-slate-100 px-4 py-12 sm:py-20">
      <div className="mx-auto w-full max-w-lg rounded-2xl border border-slate-200 bg-white shadow-sm">
        <header className="border-b border-slate-200 p-6">
          <div className="mb-5 flex items-center gap-2 text-sm font-semibold text-brand-700"><Stethoscope size={19} />HMS Platform</div>
          <h1 className="text-2xl font-semibold text-slate-900">{signup ? 'Register your hospital' : portal === 'doctor' ? 'Doctor sign-in' : portal === 'staff' ? 'Staff sign-in' : portal === 'hospital-admin' ? 'Hospital administrator sign-in' : 'Choose your sign-in'}</h1>
          {portal && <p className="mt-1 text-sm text-slate-600">Use your individual hospital account.</p>}
        </header>
        {/* Alerts */}
        <div className="px-6 pt-4">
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
          <form onSubmit={handleLoginSubmit} className="p-6 pt-2 space-y-4">
            <div>
              <label htmlFor="login-email" className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1">
                Work email
              </label>
              <div className="relative">
                <Mail className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  autoComplete="username" id="login-email"
                  className="w-full pl-9 pr-3 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent"
                />
              </div>
            </div>

            <div>
              <label htmlFor="login-password" className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1">
                Password
              </label>
              <div className="relative">
                <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
                <input
                  type="password"
                  required
                  autoComplete="current-password" id="login-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  className="w-full pl-9 pr-3 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 px-4 bg-brand-600 hover:bg-brand-700 text-white rounded-lg text-sm font-semibold transition-colors flex items-center justify-center gap-2 shadow-sm disabled:opacity-50"
            >
              {loading ? (
                <span className="animate-spin rounded-full h-4 w-4 border-2 border-white border-t-transparent" />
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
          <form onSubmit={handleSignupSubmit} className="p-6 pt-2 space-y-4">
            <label className="block text-sm font-medium">
              Hospital name
              <input required minLength={2} maxLength={255} value={hospitalName}
                onChange={(e) => setHospitalName(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 p-2" />
            </label>
            <label className="block text-sm font-medium">
              Hospital slug
              <input required minLength={2} maxLength={80} pattern="[a-z0-9]+(-[a-z0-9]+)*"
                placeholder="city-general-hospital" value={hospitalSlug}
                onChange={(e) => setHospitalSlug(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 p-2" />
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
                className="mt-1 w-full rounded border border-slate-300 p-2" />
            </label>
            <label className="block text-sm font-medium">
              Administrator email
              <input required type="email" autoComplete="email" value={signupEmail}
                onChange={(e) => setSignupEmail(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 p-2" />
            </label>
            <label className="block text-sm font-medium">
              Password
              <input required type="password" autoComplete="new-password" minLength={8} maxLength={72}
                value={signupPassword} onChange={(e) => setSignupPassword(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 p-2" />
            </label>

            <button type="submit" disabled={loading}
              className="w-full rounded bg-brand-600 p-3 font-semibold text-white disabled:opacity-50">
              {loading ? 'Registering hospital…' : 'Register Hospital'}
            </button>
          </form>
        )}

        <nav aria-label="Account access" className="grid gap-2 border-t border-slate-200 p-6">
          {([
            ['hospital-admin', 'Hospital administrator', 'Manage your hospital, staff and setup.'],
            ['doctor', 'Doctor', 'Open consultations and prescriptions.'],
            ['staff', 'Staff', 'For nursing, reception, pharmacy and other hospital teams.'],
          ] as const).filter(([id]) => id !== portal).map(([id, title, description]) =>
            <Link key={id} to={'/login/' + id} className="rounded-lg border border-slate-200 px-4 py-2 text-brand-700 hover:bg-slate-50">
              <span className="font-semibold">{title} sign-in</span>
              {!portal && !signup && <span className="block text-sm text-slate-600">{description}</span>}
            </Link>
          )}
          {!signup && <Link className="mt-2 text-sm font-medium text-brand-700" to="/login/register">Register hospital</Link>}
        </nav>
      </div>
    </main>
  );
};
