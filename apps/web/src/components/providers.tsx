'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createHttpApi, normalizeBaseUrl, type ConnectionConfig, type FaultLensApi } from '@/lib/api/client';
import { createDemoApi } from '@/lib/demo/adapter';

const defaults: ConnectionConfig = {
  mode: process.env.NEXT_PUBLIC_API_MODE === 'demo' ? 'demo' : 'http',
  baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL || 'http://127.0.0.1:8000/api/v1',
  credentials: ['include', 'omit'].includes(process.env.NEXT_PUBLIC_API_CREDENTIALS ?? '')
    ? (process.env.NEXT_PUBLIC_API_CREDENTIALS as RequestCredentials)
    : 'same-origin',
};

export type AuthState = {
  token: string;
  apiKey: string;
};

type Context = {
  api: FaultLensApi;
  config: ConnectionConfig;
  setConfig: (c: ConnectionConfig) => void;
  auth: AuthState;
  setAuth: (next: AuthState) => void;
  clearAuth: () => void;
  environment: string;
  setEnvironment: (v: string) => void;
  notify: (v: string) => void;
  resetDemo: () => void;
};

const AppContext = createContext<Context | null>(null);
export function useApp() {
  const c = useContext(AppContext);
  if (!c) throw Error('Provider missing');
  return c;
}

const subscribe = () => () => {};
export function Providers({ children }: { children: ReactNode }) {
  const hydrated = useSyncExternalStore(subscribe, () => true, () => false);
  return hydrated ? <Runtime>{children}</Runtime> : <div className="boot">Opening FaultLens…</div>;
}

function storedConfig(): ConnectionConfig {
  try {
    const c = JSON.parse(localStorage.getItem('faultlens:connection') || 'null');
    if (
      c &&
      ['demo', 'http'].includes(c.mode) &&
      typeof c.baseUrl === 'string' &&
      ['omit', 'include', 'same-origin'].includes(c.credentials)
    ) {
      normalizeBaseUrl(c.baseUrl);
      return c as ConnectionConfig;
    }
  } catch {}
  return defaults;
}

function storedAuth(): AuthState {
  try {
    const raw = JSON.parse(sessionStorage.getItem('faultlens:auth') || 'null');
    if (raw && typeof raw.token === 'string' && typeof raw.apiKey === 'string') {
      return { token: raw.token, apiKey: raw.apiKey };
    }
  } catch {}
  return { token: '', apiKey: '' };
}

function Runtime({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { staleTime: 15000, retry: 1 },
          mutations: { retry: false },
        },
      })
  );
  const [config, setCurrentConfig] = useState<ConnectionConfig>(storedConfig);
  const [auth, setCurrentAuth] = useState<AuthState>(storedAuth);
  const [environment, setEnvironment] = useState('all');
  const [toast, notify] = useState('');
  const [demo] = useState(() => {
    try {
      return createDemoApi(localStorage);
    } catch {
      return createDemoApi();
    }
  });

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => notify(''), 4500);
    return () => clearTimeout(t);
  }, [toast]);

  const api = useMemo(() => {
    if (config.mode === 'demo') return demo;
    return createHttpApi({
      baseUrl: config.baseUrl,
      credentials: config.credentials,
      getHeaders: () => {
        const headers: Record<string, string> = {};
        if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
        else if (auth.apiKey) headers['X-API-Key'] = auth.apiKey;
        return headers;
      },
    });
  }, [config, auth, demo]);

  const setConfig = useCallback(
    (next: ConnectionConfig) => {
      normalizeBaseUrl(next.baseUrl);
      void client.cancelQueries();
      client.clear();
      setCurrentConfig(next);
      try {
        localStorage.setItem('faultlens:connection', JSON.stringify(next));
      } catch {}
      notify('Connection saved.');
    },
    [client]
  );

  const setAuth = useCallback(
    (next: AuthState) => {
      void client.cancelQueries();
      client.clear();
      setCurrentAuth(next);
      try {
        if (next.token || next.apiKey) {
          sessionStorage.setItem('faultlens:auth', JSON.stringify(next));
        } else {
          sessionStorage.removeItem('faultlens:auth');
        }
      } catch {}
    },
    [client]
  );

  const clearAuth = useCallback(() => {
    setAuth({ token: '', apiKey: '' });
    notify('Session cleared.');
  }, [setAuth]);

  const resetDemo = () => {
    demo.reset();
    void client.invalidateQueries();
    notify('Demo workspace reset.');
  };

  return (
    <AppContext.Provider
      value={{
        api,
        config,
        setConfig,
        auth,
        setAuth,
        clearAuth,
        environment,
        setEnvironment,
        notify,
        resetDemo,
      }}
    >
      <QueryClientProvider client={client}>
        {children}
        <div className={`toast ${toast ? 'visible' : ''}`} role="status">
          {toast}
        </div>
      </QueryClientProvider>
    </AppContext.Provider>
  );
}
