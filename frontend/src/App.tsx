import React from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ABHA_UNAVAILABLE, AbdmAvailabilityProvider, useAbdmEnabled } from './context/AbdmAvailability';
import { Layout } from './components/layout/Layout';
import { IPDCenter } from './pages/IPDCenter';
import { HospitalRegistration } from './pages/HospitalRegistration';
import { Login } from './pages/Login';
import { DoctorConsole } from './pages/DoctorConsole';
import { Dashboard } from './pages/Dashboard';
import { Skeleton } from './components/ui/ClinicalUI';
import { StaffDirectory } from './pages/StaffDirectory';
import { Queue } from './pages/Queue';
import { AbhaPortal } from './pages/AbhaPortal';
import { WardOccupancy } from './pages/WardOccupancy';
import { WardSetup, WardSetupOnboarding } from './pages/WardSetup';
import { ModulePortal } from './pages/ModulePortal';
import { AppointmentRequest } from './pages/AppointmentRequest';

const Patients = React.lazy(async () => ({ default: (await import('./pages/Patients')).Patients }));
const Appointments = React.lazy(async () => ({ default: (await import('./pages/Appointments')).Appointments }));
const Pharmacy = React.lazy(async () => ({ default: (await import('./pages/Pharmacy')).Pharmacy }));
const DoctorEMR = React.lazy(async () => ({ default: (await import('./pages/DoctorEMR')).DoctorEMR }));
const DocumentHeader = React.lazy(() => import('./pages/DocumentHeader'));
const Billing = React.lazy(async () => ({ default: (await import('./pages/Billing')).Billing }));
const RBACMatrix = React.lazy(async () => ({ default: (await import('./pages/RBACMatrix')).RBACMatrix }));

const ProtectedRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { isAuthenticated, loading, user, sessionIssue, verifySession } = useAuth();
  const workspace = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (sessionIssue) workspace.current?.querySelectorAll<HTMLDialogElement>('dialog[open]').forEach(dialog => dialog.close());
  }, [sessionIssue]);

  if (loading) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col justify-center items-center">
        <div className="animate-spin rounded-full h-8 w-8 border-3 border-brand-600 border-t-transparent mb-3" />
        <div className="text-xs font-semibold text-slate-500">Loading Clinical Session...</div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  const recoveryPath = user?.role === 'DOCTOR' ? '/login/doctor'
    : user?.role === 'HOSPITAL_ADMIN' ? '/login/hospital-admin'
      : user?.role === 'SUPER_ADMIN' ? '/login' : '/login/staff';

  return <AbdmAvailabilityProvider>
    {sessionIssue && <main className="mx-auto max-w-xl px-4 pt-16">
      <section role="alert" className="clinical-surface space-y-4 p-6">
        <h1 className="text-xl font-semibold">Confirm your session</h1>
        {sessionIssue.kind === 'checking' && <p>Checking which account is active in this browser.</p>}
        {sessionIssue.kind === 'changed' && <p>
          This browser is now signed in as <strong>{sessionIssue.role.replace(/_/g, ' ').toLowerCase()}</strong>.
        </p>}
        {sessionIssue.kind === 'expired' && <p>Your session expired.</p>}
        {sessionIssue.kind === 'unavailable' && <p>The session check is temporarily unavailable.</p>}
        <p className="text-sm text-slate-700">Keep this tab open. Sign in as {user?.full_name} to resume your workspace and keep any open draft.</p>
        <div className="flex flex-wrap gap-2">
          <a className="clinical-button clinical-button-primary" href={recoveryPath} target="_blank" rel="noreferrer">Sign in again</a>
          <button className="clinical-button" type="button" onClick={() => void verifySession()}>Check session again</button>
        </div>
      </section>
    </main>}
    <div ref={workspace} hidden={Boolean(sessionIssue)}>{children}</div>
  </AbdmAvailabilityProvider>;
};

function WorkspaceHome() {
  const { user } = useAuth();
  if (user?.role === 'DOCTOR') return <DoctorConsole key={user.id} />;
  if (user?.role === 'NURSE') return <IPDCenter key={user.id} />;
  return <WardSetupOnboarding><Dashboard /></WardSetupOnboarding>;
}

const FinanceDashboard = React.lazy(()=>import('./pages/FinanceDashboard'));
function FinancialRoute({analytics=false}:{analytics?:boolean}) {
 const {user}=useAuth();
 if(!user || !(['HOSPITAL_ADMIN','SUPER_ADMIN'].includes(user.role)||(!analytics&&user.role==='BILLING_CLERK'))) return <Navigate to="/" replace/>;
 return <React.Suspense fallback={<Skeleton label="Loading financial workspace"/>}>{analytics?<FinanceDashboard key={user.id}/>:<Billing key={user.id}/>}</React.Suspense>
}

function AccessMatrixRoute() {
  const { user } = useAuth();
  if (user?.role !== 'SUPER_ADMIN') return <Navigate to="/" replace />;
  return <React.Suspense fallback={<Skeleton label="Loading the permission matrix" />}><RBACMatrix /></React.Suspense>;
}

const AbhaRoute = () => useAbdmEnabled() ? <AbhaPortal /> : (
  <section className="rounded-lg border border-slate-200 bg-white p-5">
    <h2 className="font-semibold text-slate-900">ABHA integration</h2>
    <p className="mt-2 text-sm text-slate-600">{ABHA_UNAVAILABLE} Use the hospital UHID for patient care.</p>
  </section>
);

export const App: React.FC = () => {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login key="general" />} />
          <Route path="/login/hospital-admin" element={<Login key="hospital-admin" portal="hospital-admin" />} />
          <Route path="/login/doctor" element={<Login key="doctor" portal="doctor" />} />
          <Route path="/login/staff" element={<Login key="staff" portal="staff" />} />
          <Route path="/login/register" element={<HospitalRegistration />} />
          <Route path="/appointment-request" element={<AppointmentRequest />} />
          <Route
            path="/"
            element={
              <ProtectedRoute>
                <Layout />
              </ProtectedRoute>
            }
          >
            <Route index element={<WorkspaceHome />} />
            <Route path="abha" element={<AbhaRoute />} />
            <Route path="patients/:patientId?" element={<React.Suspense fallback={<Skeleton label="Loading patient registry" />}><Patients /></React.Suspense>} />
            <Route path="staff" element={<StaffDirectory />} />
            <Route path="queue" element={<Queue />} />
            <Route path="appointments" element={<React.Suspense fallback={<Skeleton label="Loading appointment workspace" />}><Appointments /></React.Suspense>} />
            <Route path="emr" element={<React.Suspense fallback={<Skeleton label="Loading consultation" />}><DoctorEMR /></React.Suspense>} />
            <Route path="ipd" element={<IPDCenter />} />
            <Route path="wards" element={<WardOccupancy />} />
            <Route path="wards/setup" element={<WardSetup />} />
            <Route path="rbac" element={<AccessMatrixRoute />} />
            <Route path="patient-portal" element={<ModulePortal title="Patient Portal" description="Patient appointments, records, consent and care updates." />} />
            <Route path="admin" element={<ModulePortal title="Administration" description="Hospital configuration, staff access and registry management." />} />
            <Route path="document-header" element={<React.Suspense fallback={<Skeleton label="Loading header"/>}><DocumentHeader/></React.Suspense>} />
            <Route path="billing" element={<FinancialRoute/>} />
            <Route path="finance-dashboard" element={<FinancialRoute analytics/>} />
            <Route path="pharmacy" element={<React.Suspense fallback={<Skeleton label="Loading pharmacy" />}><Pharmacy /></React.Suspense>} />
            <Route path="laboratory" element={<ModulePortal title="Laboratory" description="Laboratory orders, results and verification." endpoint="/lab/tests" />} />
            <Route path="radiology" element={<ModulePortal title="Radiology" description="Imaging orders, reports and review." endpoint="/radiology/orders" />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
};

export default App;
