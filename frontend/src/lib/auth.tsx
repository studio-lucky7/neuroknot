import { createContext, useContext, useState, type ReactNode } from 'react';
const BASE = (process.env.EXPO_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/$/, '');
import type { Profile } from './app-state';
export type Account = { email: string; coins: number; outfit: string; owned: string[]; equipped: Record<string, string>; profile: Profile | null; study_done_on: string | null; study_days: string[] };
export class ApiError extends Error { constructor(public status: number, message: string) { super(message); } }
export async function request(path: string, body?: unknown, token?: string) {
  const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const res = await fetch(BASE + path, { method: body === undefined ? 'GET' : 'POST', headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) }, body: body === undefined ? undefined : JSON.stringify(body), signal: controller.signal });
    const data = await res.json();
    if (!res.ok) throw new ApiError(res.status, typeof data.detail === 'string' ? data.detail : data.detail?.message || '입력 내용을 확인해 주세요.');
    return data;
  } finally { clearTimeout(timer); }
}
type Auth = { user: Account | null; token: string | null; authenticate: (email: string, password: string, signup: boolean) => Promise<void>; logout: () => Promise<void>; update: (user: Account) => void };
const Context = createContext<Auth | null>(null);
export function AuthProvider({ children }: { children: ReactNode }) {
  // Keep bearer credentials in memory; a restart requires login again.
  const [session, setSession] = useState<{token: string; user: Account} | null>(null);
  return <Context.Provider value={{ user: session?.user ?? null, token: session?.token ?? null,
    authenticate: async (email, password, signup) => { setSession(await request(signup ? '/auth/signup' : '/auth/login', { email, password })); },
    logout: async () => { try { if (session) await request('/auth/logout', {}, session.token); } finally { setSession(null); } },
    update: (user) => setSession(s => s ? {...s, user} : null),
  }}>{children}</Context.Provider>;
}
export function useAuth() { const v = useContext(Context); if (!v) throw new Error('AuthProvider required'); return v; }
