import React, { createContext, useCallback, useContext, useRef, useState, useEffect } from 'react';
import { User } from '../types';
import { authApi, SESSION_REJECTED_EVENT, type LoginPortal } from '../services/api';

type SessionIssue =
  | { kind: 'changed'; role: User['role'] }
  | { kind: 'checking' | 'expired' | 'unavailable' };

const SESSION_CHANGED_KEY = 'hms:session-changed';

function announceSessionChange() {
  try {
    // The event contains a nonce only. Credentials and drafts stay out of storage.
    window.localStorage.setItem(SESSION_CHANGED_KEY, crypto.randomUUID());
  } catch {
    // Focus-triggered session checks still work when storage is unavailable.
  }
}

function sameAccount(expected: User, active: User) {
  return expected.id === active.id && expected.role === active.role && expected.hospital_id === active.hospital_id;
}

interface AuthContextType {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string, portal?: LoginPortal) => Promise<User>;
  logout: () => Promise<void>;
  refreshProfile: () => Promise<void>;
  verifySession: () => Promise<boolean>;
  sessionIssue: SessionIssue | null;
  isAuthenticated: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [sessionIssue, setSessionIssue] = useState<SessionIssue | null>(null);
  const account = useRef<User | null>(null);
  const pending = useRef<{ id: string; check: Promise<boolean> }>();

  function acceptProfile(profile: User | null) {
    account.current = profile;
    pending.current = undefined;
    setUser(profile);
    setSessionIssue(null);
  }

  const verifySession = useCallback(async () => {
    const expected = account.current;
    if (!expected) return false;
    if (pending.current?.id === expected.id) return pending.current.check;
    const check = authApi.inspectSession().then(active => {
      if (account.current !== expected || pending.current?.check !== check) return false;
      if (!active) setSessionIssue({ kind: 'expired' });
      else if (!sameAccount(expected, active)) setSessionIssue({ kind: 'changed', role: active.role });
      else { setSessionIssue(null); return true; }
      return false;
    }).catch(() => {
      if (account.current === expected && pending.current?.check === check) {
        setSessionIssue({ kind: 'unavailable' });
      }
      return false;
    }).finally(() => {
      if (pending.current?.check === check) pending.current = undefined;
    });
    pending.current = { id: expected.id, check };
    return check;
  }, []);

  useEffect(() => {
    if (window.location.pathname.startsWith('/login') || window.location.pathname === '/appointment-request') {
      setLoading(false);
      return;
    }
    const initAuth = async () => {
      try {
        const profile = await authApi.getMe();
        acceptProfile(profile);
      } catch { acceptProfile(null); }
      setLoading(false);
    };

    initAuth();
  }, []);

  useEffect(() => {
    const recheck = () => { void verifySession(); };
    const onStorage = (event: StorageEvent) => {
      if (event.key !== SESSION_CHANGED_KEY || !account.current) return;
      pending.current = undefined;
      setSessionIssue({ kind: 'checking' });
      recheck();
    };
    window.addEventListener('focus', recheck);
    window.addEventListener('storage', onStorage);
    window.addEventListener(SESSION_REJECTED_EVENT, recheck);
    return () => {
      window.removeEventListener('focus', recheck);
      window.removeEventListener('storage', onStorage);
      window.removeEventListener(SESSION_REJECTED_EVENT, recheck);
    };
  }, [verifySession]);

  const login = async (email: string, password: string, portal?: LoginPortal) => {
    await authApi.login(email, password, portal);
    const profile = await authApi.getMe();
    acceptProfile(profile);
    announceSessionChange();
    return profile;
  };

  const logout = async () => {
    try { await authApi.logout(); } finally {
      acceptProfile(null);
      announceSessionChange();
    window.location.href = '/login';
    }
  };

  const refreshProfile = async () => {
    const expected = account.current;
    const profile = await authApi.getMe();
    if (expected && account.current === expected && sameAccount(expected, profile)) {
      acceptProfile(profile);
    } else if (account.current === expected) {
      setSessionIssue({ kind: 'changed', role: profile.role });
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login,
        logout,
        refreshProfile,
        verifySession,
        sessionIssue,
        isAuthenticated: !!user,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

