import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import type { Profile } from './app-state';

const BASE = (process.env.EXPO_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/$/, '');
export type Account = { email: string; coins: number; outfit: string; owned: string[]; equipped: Record<string, string>; profile: Profile | null; study_done_on: string | null; study_days: string[] };
export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) { super(message); }
}
export async function request<T = any>(path: string, body?: unknown, token?: string, method = body === undefined ? 'GET' : 'POST'): Promise<T> {
  const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const res = await fetch(BASE + path, { method, headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...(token ? { Authorization: `Bearer ${token}` } : {}) }, body: body === undefined ? undefined : JSON.stringify(body), signal: controller.signal });
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      const detail = data?.detail;
      throw new ApiError(res.status, typeof detail === 'string' ? detail : detail?.message || '입력 내용을 확인해 주세요.', detail?.code);
    }
    return data;
  } finally { clearTimeout(timer); }
}
type Auth = { user: Account | null; token: string | null; restoring: boolean; authenticate: (email: string, password: string, signup: boolean) => Promise<void>; logout: () => Promise<void>; update: (user: Account) => void; expireSession: (token: string) => void };
const Context = createContext<Auth | null>(null);

// 앱을 다시 켜도 로그인이 유지되도록 토큰만 기기 보안 저장소(iOS Keychain / Android Keystore)에 둔다.
// 웹에는 안전한 저장소가 없어서(localStorage 는 스크립트로 읽힌다) 예전처럼 메모리에만 둔다.
// 계정 정보(user)는 저장하지 않고, 켤 때마다 /auth/me 로 서버에서 다시 받는다.
const TOKEN_KEY = 'neuroknot.session';
const canPersist = Platform.OS !== 'web';
const storeToken = (token: string) => (canPersist ? SecureStore.setItemAsync(TOKEN_KEY, token) : Promise.resolve()).catch(() => {});
// 지금 저장된 토큰이 이 토큰일 때만 지운다. 이미 다른 계정으로 다시 로그인했다면 그대로 둔다.
const forgetToken = async (token: string) => {
  if (!canPersist) return;
  try { if (await SecureStore.getItemAsync(TOKEN_KEY) === token) await SecureStore.deleteItemAsync(TOKEN_KEY); } catch {}
};

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<{token: string; user: Account} | null>(null);
  const [restoring, setRestoring] = useState(canPersist);
  const expireSession = useCallback((token: string) => {
    setSession(s => s?.token === token ? null : s);
    void forgetToken(token);
  }, []);

  useEffect(() => {
    if (!canPersist) return;
    let alive = true;
    (async () => {
      let token: string | null = null;
      try {
        token = await SecureStore.getItemAsync(TOKEN_KEY);
        if (!token) return;
        const user = await request<Account>('/auth/me', undefined, token);
        if (alive) setSession({ token, user });
      } catch (e) {
        // 만료·로그아웃된 토큰만 지운다. 서버가 잠깐 꺼진 것뿐이면 다음 실행 때 다시 시도한다.
        if (token && e instanceof ApiError && e.status === 401) await forgetToken(token);
      } finally {
        if (alive) setRestoring(false);
      }
    })();
    return () => { alive = false; };
  }, []);

  return <Context.Provider value={{ user: session?.user ?? null, token: session?.token ?? null, restoring,
    authenticate: async (email, password, signup) => {
      const next = await request<{token: string; user: Account}>(signup ? '/auth/signup' : '/auth/login', { email, password });
      setSession(next);
      await storeToken(next.token);
    },
    logout: async () => { if (session) { try { await request('/auth/logout', {}, session.token); } finally { expireSession(session.token); } } },
    update: (user) => setSession(s => s && s.token === session?.token ? {...s, user} : s),
    expireSession,
  }}>{children}</Context.Provider>;
}
export function useAuth() { const v = useContext(Context); if (!v) throw new Error('AuthProvider required'); return v; }
