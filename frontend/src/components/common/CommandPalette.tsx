import React, { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAbdmEnabled } from '../../context/AbdmAvailability';
import { useAuth } from '../../context/AuthContext';
import {
  Search,
  LayoutDashboard,
  CreditCard,
  Users,
  Clock,
  Stethoscope,
  Bed,
  Sliders,
  UserPlus,
  X,
  CornerDownLeft,
} from 'lucide-react';

interface CommandItem {
  id: string;
  title: string;
  subtitle: string;
  category: 'Navigation' | 'Actions';
  shortcut?: string;
  icon: React.ComponentType<{ className?: string }>;
  action: () => void;
}

export const CommandPalette: React.FC<{ isOpen: boolean; onClose: () => void }> = ({
  isOpen,
  onClose,
}) => {
  const navigate = useNavigate();
  const abdmEnabled = useAbdmEnabled();
  const { user } = useAuth();
  const [query, setQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);

  const commands: CommandItem[] = [
    // Navigation
    {
      id: 'nav-dashboard',
      title: 'Dashboard Overview',
      subtitle: 'Hospital operations, patient census & clinical KPIs',
      category: 'Navigation',
      shortcut: 'Alt+D',
      icon: LayoutDashboard,
      action: () => {
        navigate('/');
        onClose();
      },
    },
    {
      id: 'nav-abha',
      title: 'ABHA Care Portal',
      subtitle: 'Aadhaar OTP e-KYC generation & NHA gateway verification',
      category: 'Navigation',
      shortcut: 'Alt+A',
      icon: CreditCard,
      action: () => {
        navigate('/abha');
        onClose();
      },
    },
    {
      id: 'nav-patients',
      title: 'Patient Registry',
      subtitle: 'Search UHID, register new patients, link ABHA numbers',
      category: 'Navigation',
      shortcut: 'Alt+P',
      icon: Users,
      action: () => {
        navigate('/patients');
        onClose();
      },
    },
    {
      id: 'nav-queue',
      title: 'OPD Waiting Queue',
      subtitle: 'Real-time patient triage, token priorities, wait times',
      category: 'Navigation',
      shortcut: 'Alt+Q',
      icon: Clock,
      action: () => {
        navigate('/queue');
        onClose();
      },
    },
    {
      id: 'nav-emr',
      title: 'Doctor Consultation (EMR)',
      subtitle: 'SOAP clinical notes, vitals recording & digital e-prescriptions',
      category: 'Navigation',
      shortcut: 'Alt+E',
      icon: Stethoscope,
      action: () => {
        navigate('/emr');
        onClose();
      },
    },
    {
      id: 'nav-wards',
      title: 'Inpatient Bed Occupancy Matrix',
      subtitle: 'Visual IPD ward map, bed census & patient admissions',
      category: 'Navigation',
      shortcut: 'Alt+W',
      icon: Bed,
      action: () => {
        navigate('/wards');
        onClose();
      },
    },
    {
      id: 'nav-rbac',
      title: 'RBAC Permission Matrix',
      subtitle: 'Inspect 9 hospital roles, access meters & DPDP boundaries',
      category: 'Navigation',
      shortcut: 'Alt+R',
      icon: Sliders,
      action: () => {
        navigate('/rbac');
        onClose();
      },
    },

    // Actions
    {
      id: 'act-register-patient',
      title: 'Register New Patient',
      subtitle: 'Open patient registration form with auto-assigned UHID',
      category: 'Actions',
      icon: UserPlus,
      action: () => {
        navigate('/patients');
        onClose();
      },
    },
    {
      id: 'act-create-abha',
      title: 'Create ABHA ID via Aadhaar',
      subtitle: 'Step-by-step OTP e-KYC digital health account creation',
      category: 'Actions',
      icon: CreditCard,
      action: () => {
        navigate('/abha');
        onClose();
      },
    },

  ];

  const filtered = commands.filter((c) => {
    if (c.id === 'nav-emr' && user?.role === 'NURSE') return false;
    if (c.id === 'nav-rbac' && user?.role !== 'SUPER_ADMIN') return false;
    if (!abdmEnabled && c.id === 'act-create-abha') return false;
    const q = query.toLowerCase().trim();
    if (!q) return true;
    return (
      c.title.toLowerCase().includes(q) ||
      c.subtitle.toLowerCase().includes(q) ||
      c.category.toLowerCase().includes(q)
    );
  });

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  useEffect(() => {
    if (!isOpen || !dialog.current) return;
    const popup = dialog.current;
    if (!popup.open) popup.showModal();
    return () => { if (popup.open) popup.close(); };
  }, [isOpen]);

  if (!isOpen) return null;

  return (
    <dialog ref={dialog} aria-label="Search commands"
      onCancel={e=>{e.preventDefault();onClose();}}
      onClick={e=>{if(e.target===e.currentTarget)onClose();}}
      className="clinical-surface fixed inset-x-4 top-20 m-0 mx-auto max-h-[calc(100vh-7rem)] w-[calc(100%-2rem)] max-w-xl overflow-y-auto p-0 shadow-xl backdrop:bg-slate-950/55">
      <div className="flex flex-col">
        {/* Search Header */}
        <div className="p-4 border-b border-slate-200 flex items-center gap-3 bg-slate-50">
          <Search className="w-5 h-5 text-slate-400 shrink-0" />
          <input
            type="text"
            autoFocus
            aria-label="Find a command"
            onKeyDown={event=>{
              if (event.key==='ArrowDown' || event.key==='ArrowUp') {
                event.preventDefault();
                const direction=event.key==='ArrowDown' ? 1 : -1;
                if (filtered.length) setSelectedIndex(index=>(index+direction+filtered.length)%filtered.length);
              }
              if (event.key==='Enter' && filtered[selectedIndex]) {
                event.preventDefault();
                filtered[selectedIndex].action();
              }
            }}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search pages and actions"
            className="w-full bg-transparent text-sm text-slate-900 placeholder-slate-400 focus:outline-none font-medium"
          />
          <button
            type="button" onClick={onClose} aria-label="Close command search"
            className="clinical-button aspect-square !px-2.5"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Command List */}
        <div className="max-h-96 overflow-y-auto p-2 divide-y divide-slate-100">
          {filtered.length === 0 ? (
            <div className="p-8 text-center text-xs text-slate-500">
              No matching clinical commands found for <span className="font-semibold text-slate-700">"{query}"</span>
            </div>
          ) : (
            filtered.map((item, idx) => {
              const isSelected = idx === selectedIndex;
              const Icon = item.icon;

              return (
                <button
                  type="button" key={item.id}
                  onClick={() => item.action()}
                  onFocus={() => setSelectedIndex(idx)}
                  onMouseEnter={() => setSelectedIndex(idx)}
                  className={`flex min-h-12 w-full items-center justify-between rounded-xl p-3 text-left transition-colors ${
                    isSelected ? 'bg-brand-50 border border-brand-200/60' : 'hover:bg-slate-50'
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div
                      className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${
                        isSelected ? 'bg-brand-600 text-white' : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      <Icon className="w-4 h-4" />
                    </div>
                    <div>
                      <div className="text-xs font-bold text-slate-900 flex items-center gap-2">
                        {item.title}
                        <span className="text-[10px] font-normal px-1.5 py-0.2 bg-slate-100 text-slate-500 rounded">
                          {item.category}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-500 line-clamp-1">{item.subtitle}</div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2">
                    {item.shortcut && (
                      <span className="text-[10px] font-mono font-semibold px-2 py-0.5 bg-slate-100 border border-slate-200 text-slate-600 rounded">
                        {item.shortcut}
                      </span>
                    )}
                    {isSelected && <CornerDownLeft className="w-4 h-4 text-brand-600" />}
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Footer shortcuts hint */}
        <div className="px-4 py-2.5 bg-slate-50 border-t border-slate-200 text-[11px] text-slate-500 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <span>
              <kbd className="px-1.5 py-0.5 bg-white border border-slate-300 rounded font-mono text-[10px]">↑</kbd>{' '}
              <kbd className="px-1.5 py-0.5 bg-white border border-slate-300 rounded font-mono text-[10px]">↓</kbd>{' '}
              Navigate
            </span>
            <span>
              <kbd className="px-1.5 py-0.5 bg-white border border-slate-300 rounded font-mono text-[10px]">Enter</kbd>{' '}
              Select
            </span>
            <span>
              <kbd className="px-1.5 py-0.5 bg-white border border-slate-300 rounded font-mono text-[10px]">Esc</kbd>{' '}
              Close
            </span>
          </div>

        </div>
      </div>
    </dialog>
  );
};

