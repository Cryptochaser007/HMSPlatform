import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { CommandPalette } from '../common/CommandPalette';
import {
  LogOut,
  User as UserIcon,
  Menu,
  Command,
  Search,
  ArrowLeftRight,
} from 'lucide-react';

export const Header: React.FC<{ onOpenMenu: () => void }> = ({ onOpenMenu }) => {
  const { user, logout, sessionIssue } = useAuth();
  const navigate = useNavigate();
  const [paletteOpen, setPaletteOpen] = useState(false);

  // Global Keyboard Shortcuts Listener
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (sessionIssue) return;
      // Toggle Command Palette (Ctrl+K or Cmd+K)
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
        return;
      }

      // Alt Shortcuts for Rapid Clinical Navigation
      if (e.altKey && !e.ctrlKey && !e.metaKey) {
        const k = e.key.toLowerCase();
        if (k === '1' || k === 'd') {
          e.preventDefault();
          navigate('/');
        } else if (k === '2' || k === 'a') {
          e.preventDefault();
          navigate('/abha');
        } else if (k === '3' || k === 'p') {
          e.preventDefault();
          navigate('/patients');
        } else if (k === '4' || k === 'q') {
          e.preventDefault();
          navigate('/queue');
        } else if ((k === '5' || k === 'e') && user?.role !== 'NURSE') {
          e.preventDefault();
          navigate('/emr');
        } else if (k === '6' || k === 'w') {
          e.preventDefault();
          navigate('/wards');
        } else if ((k === '7' || k === 'r') && user?.role === 'SUPER_ADMIN') {
          e.preventDefault();
          navigate('/rbac');
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [navigate, sessionIssue, user?.role]);

  return (
    <>
      <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-3 shadow-sm backdrop-blur-md sm:px-6">
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          <button type="button" aria-label="Open navigation" aria-haspopup="dialog" aria-controls="mobile-navigation"
            className="clinical-button aspect-square !px-2.5 lg:hidden" onClick={onOpenMenu}><Menu size={20}/></button>
          <div className="flex shrink-0 items-center justify-center rounded-xl bg-sky-800 p-2 text-white">
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M12 4v16m8-8H4" />
            </svg>
          </div>
          <div>
            <span className="hidden whitespace-nowrap font-semibold tracking-tight text-slate-900 min-[480px]:inline">HMS Platform</span>
          </div>
        </div>

        {/* Global Action Search & Shortcuts */}
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          <button
            onClick={() => setPaletteOpen(true)}
            aria-label="Search commands"
            className="clinical-button min-h-11 !px-2.5 sm:!px-3.5"
            title="Press Ctrl+K or Cmd+K to launch command search"
          >
            <Search className="w-3.5 h-3.5 text-slate-400 group-hover:text-brand-600" />
            <span className="hidden md:inline text-slate-500">Search commands</span>
            <div className="hidden items-center gap-0.5 md:flex text-[10px] font-mono text-slate-400 bg-white border border-slate-300 px-1.5 py-0.2 rounded shadow-2xs">
              <Command className="w-2.5 h-2.5" /> K
            </div>
          </button>

          {user && (
            <div className="flex min-w-0 items-center gap-2 border-l border-slate-200 pl-2 sm:gap-3 sm:pl-3">
              <div className="hidden h-9 w-9 shrink-0 sm:flex bg-brand-50 border border-brand-200 rounded-full items-center justify-center text-brand-700">
                <UserIcon className="w-5 h-5" />
              </div>
              <span className="text-xs font-semibold text-sky-900 sm:hidden">{user.role === 'HOSPITAL_ADMIN' ? 'Admin' : user.role.toLowerCase().replace(/_/g,' ')}</span>
              <div className="text-right hidden sm:block">
                <div className="max-w-36 truncate text-sm font-semibold text-slate-800">{user.full_name}</div>
                <div className="text-xs text-slate-500 font-medium">
                  <span className={`inline-block rounded-md px-2 py-1 mr-1 font-semibold capitalize ${
                    user.role === 'DOCTOR' ? 'bg-teal-100 text-teal-900' :
                    user.role === 'NURSE' ? 'bg-sky-100 text-sky-900' : 'bg-indigo-100 text-indigo-900'
                  }`}>
                    {user.role.toLowerCase().replace(/_/g, ' ')}
                  </span>
                  {user.department && `• ${user.department}`}
                </div>
              </div>
              {user.role === 'HOSPITAL_ADMIN' && <button
                type="button"
                onClick={logout}
                title="Switch account"
                aria-label="Switch account"
                className="clinical-button !px-2.5"
              >
                <ArrowLeftRight className="h-4 w-4" aria-hidden="true" />
                <span className="hidden xl:inline">Switch account</span>
              </button>}
              <button
                onClick={logout}
                title="Logout"
                aria-label="Sign out"
                className="clinical-button aspect-square !px-2.5 hover:text-rose-700"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          )}
        </div>
      </header>

      {/* Global Command Palette Overlay */}
      <CommandPalette isOpen={paletteOpen && !sessionIssue} onClose={() => setPaletteOpen(false)} />
    </>
  );
};
