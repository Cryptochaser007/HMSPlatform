import React from 'react';
import { NavLink } from 'react-router-dom';
import { useAbdmEnabled } from '../../context/AbdmAvailability';
import { useAuth } from '../../context/AuthContext';
import {
  LayoutDashboard,
  Users,
  Clock,
  Stethoscope,
  ExternalLink,
  Activity,
  CreditCard,
  Sliders,
  FileImage,
  Bed,
  Lock,
  CalendarDays,
  Pill,
} from 'lucide-react';

export const Sidebar: React.FC<{ onNavigate?: () => void }> = ({ onNavigate }) => {
  const { user } = useAuth();
  const abdmEnabled = useAbdmEnabled();

  const navItems = [
    {
      name: user?.role === 'DOCTOR' ? 'Doctor Console' : user?.role === 'NURSE' ? 'Nursing Console' : user?.role === 'HOSPITAL_ADMIN' ? 'Hospital overview' : 'Dashboard',
      path: '/',
      shortcut: 'Alt+D',
      icon: LayoutDashboard,
      allowedRoles: [
        'SUPER_ADMIN',
        'HOSPITAL_ADMIN',
        'DOCTOR',
        'NURSE',
        'PHARMACIST',
        'LAB_TECHNICIAN',
        'RADIOLOGIST',
        'BILLING_CLERK',
        'FRONT_DESK',
      ],
    },
    {
      name: 'ABHA Care Portal',
      path: '/abha',
      shortcut: 'Alt+A',
      icon: CreditCard,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'FRONT_DESK', 'NURSE'],
    },
    {
      name: 'Patients (UHID / ABHA)',
      path: '/patients',
      shortcut: 'Alt+P',
      icon: Users,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'FRONT_DESK', 'NURSE', 'BILLING_CLERK'],
    },
    {
      name: 'Doctors & Staff', path: '/staff', icon: Users, allowedRoles: ['HOSPITAL_ADMIN'],
    },
    {
      name: 'OPD Queue',
      path: '/queue',
      shortcut: 'Alt+Q',
      icon: Clock,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'FRONT_DESK', 'NURSE'],
    },
    {
      name: 'Appointments & Visits', path: '/appointments', icon: CalendarDays,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'FRONT_DESK', 'NURSE'],
    },
    {
      name: user?.role === 'HOSPITAL_ADMIN' ? 'Clinical records' : 'Doctor Consultation (EMR)',
      path: '/emr',
      shortcut: 'Alt+E',
      icon: Stethoscope,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR'],
    },
    {
      name: 'IPD Command Center', path: '/ipd', icon: Bed,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'NURSE', 'FRONT_DESK', 'BILLING_CLERK', 'LAB_TECHNICIAN'],
    },
    {
      name: 'Inpatient Beds & Wards',
      path: '/wards',
      shortcut: 'Alt+W',
      icon: Bed,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'DOCTOR', 'NURSE', 'FRONT_DESK'],
    },
    {
      name: 'Clinic finance', path: '/finance-dashboard', icon: CreditCard, allowedRoles: ['SUPER_ADMIN','HOSPITAL_ADMIN'],
    }, {
      name: 'Billing', path: '/billing', icon: CreditCard,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'BILLING_CLERK'],
    },
    {
      name: 'Document header', path: '/document-header', icon: FileImage,
      allowedRoles: ['HOSPITAL_ADMIN', 'BILLING_CLERK', 'FRONT_DESK'],
    },
    {
      name: 'Pharmacy', path: '/pharmacy', icon: Pill,
      allowedRoles: ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'PHARMACIST', 'DOCTOR'],
    },
    {
      name: 'RBAC Permission Matrix',
      path: '/rbac',
      shortcut: 'Alt+R',
      icon: Sliders,
      allowedRoles: ['SUPER_ADMIN'],
    },
  ];

  const currentRole = user?.role || 'DOCTOR';

  return (
    <aside className="flex min-h-0 w-full flex-1 flex-col overflow-y-auto bg-slate-950 text-slate-200 lg:w-[15.5rem]">
      <nav aria-label="Primary navigation" className="space-y-1 px-3 pb-4 pt-5">
        <p className="mb-3 px-3 text-xs font-semibold uppercase tracking-wide text-slate-400">Workspace</p>
        {navItems.map((item) => {
          const isAllowed = item.allowedRoles.includes(currentRole);
          if (!isAllowed || (currentRole === 'NURSE' && item.path === '/ipd')) return null;

          return (
            <NavLink
              key={item.path}
              to={item.path}
              end={item.path === '/'}
              onClick={onNavigate}
              className={({ isActive }) =>
                `group flex min-h-11 items-center justify-between gap-2 rounded-lg border-l-2 px-3 py-2 text-sm font-medium transition-colors duration-200 ${
                  isActive
                    ? 'border-sky-300 bg-sky-400/15 text-white'
                    : isAllowed
                    ? 'border-transparent text-slate-300 hover:bg-slate-800 hover:text-white'
                    : 'border-transparent text-slate-400 hover:bg-slate-800/60'
                }`
              }
            >
              <div className="flex items-center gap-3">
                <item.icon className="w-4 h-4 shrink-0" />
                <span className={isAllowed ? '' : 'opacity-80'}>{item.name}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="text-[9px] font-mono opacity-50 hidden group-hover:inline">
                  {item.shortcut}
                </span>
                {!isAllowed && (
                  <span title="Restricted for this role">
                    <Lock className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                  </span>
                )}
              </div>
            </NavLink>
          );
        })}
      </nav>

      <div className="mt-auto space-y-3 border-t border-slate-800 p-4">
        <div className="flex items-center gap-2 rounded-lg bg-slate-900 px-3 py-2.5 text-xs font-medium text-slate-300">
          <span className={`h-2 w-2 rounded-full ${abdmEnabled ? 'bg-emerald-400' : 'bg-slate-400'}`} aria-hidden="true" />
          {abdmEnabled ? 'ABHA enabled' : 'ABHA unavailable'}
        </div>

        {currentRole === 'SUPER_ADMIN' && <a
          href="/docs"
          target="_blank"
          rel="noreferrer"
          className="flex items-center justify-between text-xs font-medium text-slate-400 hover:text-white px-3 py-2 rounded-lg bg-slate-800/40 hover:bg-slate-800 transition-colors"
        >
          <span className="flex items-center gap-2">
            <Activity className="w-3.5 h-3.5 text-brand-400" />
            Swagger API Docs
          </span>
          <ExternalLink className="w-3.5 h-3.5 opacity-60" />
        </a>}
      </div>
    </aside>
  );
};
