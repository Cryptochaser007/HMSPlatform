import { useEffect, useRef } from 'react';
import { ChevronRight, X } from 'lucide-react';
import { Link, Outlet, useLocation } from 'react-router-dom';
import { Header } from './Header';
import { Sidebar } from './Sidebar';

const pageTitles: Record<string, string> = {
  '/patients': 'Patient registry', '/staff': 'Doctors & staff', '/queue': 'OPD queue', '/appointments': 'Appointments & visits',
  '/emr': 'Doctor station', '/ipd': 'IPD Command Center', '/wards': 'Bed inventory',
  '/wards/setup': 'Ward setup', '/rbac': 'Access matrix', '/abha': 'ABHA care portal',
  '/patient-portal': 'Patient portal', '/admin': 'Administration', '/billing': 'Billing', '/document-header': 'Document header', '/finance-dashboard':'Clinic finance',
  '/pharmacy': 'Pharmacy', '/laboratory': 'Laboratory', '/radiology': 'Radiology',
};

export function Layout() {
  const { pathname } = useLocation();
  const navigation = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    navigation.current?.close();
  }, [pathname]);

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 1024px)');
    const sync = () => { if (desktop.matches) navigation.current?.close(); };
    desktop.addEventListener('change', sync);
    return () => desktop.removeEventListener('change', sync);
  }, []);

  return (
    <div className="clinical-canvas clinical-workspace min-h-screen">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-white focus:p-3">Skip to content</a>
      <Header onOpenMenu={() => navigation.current?.showModal()} />
      <div className="flex min-h-[calc(100vh-4rem)]">
        <div className="hidden shrink-0 lg:block">
          <div className="sticky top-16 flex h-[calc(100vh-4rem)]"><Sidebar /></div>
        </div>
        <main id="main-content" className="mx-auto w-full min-w-0 max-w-[102rem] flex-1 p-4 sm:p-6 xl:p-8">
          <nav aria-label="Breadcrumb" className="mb-4 flex flex-wrap items-center gap-2 text-sm font-medium text-slate-600">
            {pathname === '/' ? <span aria-current="page" className="font-semibold text-slate-800">Dashboard</span> : <>
              <Link className="hover:text-sky-800 hover:underline" to="/">Dashboard</Link>
              <ChevronRight size={15} aria-hidden="true" />
              {pathname === '/wards/setup' && <><Link className="hover:underline" to="/wards">Bed inventory</Link><ChevronRight size={15} aria-hidden="true" /></>}
              {pathname.startsWith('/patients/') && <><Link className="hover:underline" to="/patients">Patient registry</Link><ChevronRight size={15} aria-hidden="true" /></>}
              <span aria-current="page" className="font-semibold text-slate-800">{pathname.startsWith('/patients/') ? 'Patient details' : pageTitles[pathname] ?? 'Workspace'}</span>
            </>}
          </nav>
          <Outlet />
        </main>
      </div>
      <dialog id="mobile-navigation" ref={navigation} className="clinical-drawer" aria-label="Workspace navigation"
        onClick={event => { if (event.target === event.currentTarget) event.currentTarget.close(); }}>
        <div className="flex h-full w-full flex-col bg-slate-950">
          <div className="flex items-center justify-between px-4 py-3 text-white">
            <span className="font-semibold">Workspace navigation</span>
            <button type="button" autoFocus className="rounded-lg p-2.5 hover:bg-white/10" aria-label="Close navigation"
              onClick={() => navigation.current?.close()}><X size={20} /></button>
          </div>
          <Sidebar onNavigate={() => navigation.current?.close()} />
        </div>
      </dialog>
    </div>
  );
}
