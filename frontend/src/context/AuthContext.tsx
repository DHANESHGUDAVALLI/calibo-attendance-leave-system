import React, { createContext, useContext, useEffect, useState } from "react";
import { apiClient, PASSWORD_CHANGE_REQUIRED_EVENT, setAccessToken } from "@/api/client";
import type { UserSummary } from "@/types";

interface AuthContextValue {
  user: UserSummary | null;
  loading: boolean;
  login: (identifier: string, password: string) => Promise<UserSummary>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserSummary | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiClient
      .post("/auth/refresh")
      .then((res) => {
        setAccessToken(res.data.access_token);
        setUser(res.data.user);
      })
      .catch(() => {
        setAccessToken(null);
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, []);

  // The API rejects every non-allowlisted route while a temporary password is in
  // place; surface that as state so ProtectedRoute redirects immediately.
  useEffect(() => {
    const handler = () => {
      setUser((current) => (current ? { ...current, must_change_password: true } : current));
    };
    window.addEventListener(PASSWORD_CHANGE_REQUIRED_EVENT, handler);
    return () => window.removeEventListener(PASSWORD_CHANGE_REQUIRED_EVENT, handler);
  }, []);

  const login = async (identifier: string, password: string): Promise<UserSummary> => {
    const res = await apiClient.post("/auth/login", { identifier, password });
    setAccessToken(res.data.access_token);
    setUser(res.data.user);
    return res.data.user;
  };

  const logout = async () => {
    try {
      await apiClient.post("/auth/logout");
    } finally {
      setAccessToken(null);
      setUser(null);
    }
  };

  const refreshUser = async () => {
    const res = await apiClient.get("/auth/me");
    setUser(res.data);
  };

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, refreshUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
