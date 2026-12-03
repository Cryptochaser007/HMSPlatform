import React, { createContext, useContext, useState, useEffect } from 'react';
import { User } from '../types';
import { authApi, type LoginPortal } from '../services/api';

interface AuthContextType {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string, portal?: LoginPortal) => Promise<User>;
  logout: () => Promise<void>;
  refreshProfile: () => Promise<void>;
  isAuthenticated: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  useEffect(() => {
    if (window.location.pathname.startsWith('/login') || window.location.pathname === '/appointment-request') {
      setLoading(false);
      return;
    }
    const initAuth = async () => {
      try {
        const profile = await authApi.getMe();
        setUser(profile);
      } catch { setUser(null); }
      setLoading(false);
    };

    initAuth();
  }, []);

  const login = async (email: string, password: string, portal?: LoginPortal) => {
    await authApi.login(email, password, portal);
    const profile = await authApi.getMe();
    setUser(profile);
    return profile;
  };

  const logout = async () => {
    try { await authApi.logout(); } finally {
    setUser(null);
    window.location.href = '/login';
    }
  };

  const refreshProfile = async () => setUser(await authApi.getMe());

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login,
        logout,
        refreshProfile,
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

