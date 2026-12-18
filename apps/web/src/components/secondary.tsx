'use client';

import Link from 'next/link';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowUpRight,
  FlaskConical,
  GitBranch,
  KeyRound,
  RefreshCw,
  Server,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { useApp } from './providers';
import { Empty, ErrorState, Loading, Modal, PageHeading, Status } from './ui';
import { createHttpApi, normalizeBaseUrl, type ConnectionConfig } from '@/lib/api/client';

export function Investigations() {
  const { api, environment } = useApp();
  const q = useQuery({ queryKey: ['incidents'], queryFn: ({ signal }) => api.listIncidents(signal) });
  return (
    <>
      <PageHeading
        eyebrow="( 04 )   Run history"
        title="Investigations"
        description="Follow the latest investigation for each incident."
      />
      {q.isPending ? (
        <Loading />
      ) : q.error ? (
        <ErrorState error={q.error} retry={() => q.refetch()} />
      ) : (
        <div className="secondary-grid">
          {!q.data.some(
            (i) => i.latest_run_id && (environment === 'all' || i.environment === environment),
          ) && (
            <Empty
              title="No investigations yet"
              description="Start an investigation from an incident to follow its progress here."
              action={
                <Link href="/#workspace" className="button primary">
                  Open workspace <ArrowUpRight size={14} />
                </Link>
              }
            />
          )}
          {q.data
            .filter((i) => i.latest_run_id && (environment === 'all' || i.environment === environment))
            .map((i) => (
              <article className="run-card" key={i.id}>
                <div className="run-meta">
                  <FlaskConical size={18} />
                  {i.display_id}
                  <Status status={i.status} />
                </div>
                <h2>{i.summary}</h2>
                <p>
                  {i.service} · {i.environment}
                </p>
                <div className="run-meta mono">{i.latest_run_id}</div>
                <Link className="button" href={`/incidents/${i.id}`}>
                  Open investigation <ArrowUpRight size={15} />
                </Link>
              </article>
            ))}
        </div>
      )}
    </>
  );
}

export function Services() {
  const { api, environment } = useApp();
  const q = useQuery({ queryKey: ['incidents'], queryFn: ({ signal }) => api.listIncidents(signal) });
  const rows = (q.data ?? []).filter((i) => environment === 'all' || i.environment === environment);
  return (
    <>
      <PageHeading
        eyebrow="( 05 )   Service signals"
        title="Services"
        description="Explore open incidents and recent activity by service."
      />
      {q.isPending ? (
        <Loading />
      ) : q.error ? (
        <ErrorState error={q.error} retry={() => q.refetch()} />
      ) : rows.length ? (
        <div className="service-grid">
          {[...new Set(rows.map((i) => i.service))].map((service) => (
            <article className="service-card" key={service}>
              <Server color="var(--mint)" />
              <h2>{service}-service</h2>
              <p>
                {rows.filter((i) => i.service === service && i.status !== 'resolved').length} open incidents
              </p>
              <ul>
                {rows
                  .filter((i) => i.service === service)
                  .map((i) => (
                    <li key={i.id}>
                      <Link href={`/incidents/${i.id}`}>
                        {i.summary} <ArrowUpRight size={12} />
                      </Link>
                      <div style={{ marginTop: 8 }}>
                        <Status status={i.status} />
                      </div>
                    </li>
                  ))}
              </ul>
            </article>
          ))}
        </div>
      ) : (
        <Empty
          title="No service signals"
          description="Incidents will appear after the backend publishes them."
        />
      )}
    </>
  );
}

function BackendOpsPanels() {
  const { api, auth, setAuth, clearAuth, notify } = useApp();
  const qc = useQueryClient();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [tenantName, setTenantName] = useState('Engineering');
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login');
  const [apiKeyDraft, setApiKeyDraft] = useState('');
  const [authFeedback, setAuthFeedback] = useState('');

  const [repoOwner, setRepoOwner] = useState('');
  const [repoName, setRepoName] = useState('');
  const [repoPath, setRepoPath] = useState('');
  const [repoAllowed, setRepoAllowed] = useState('');

  const [newKeyName, setNewKeyName] = useState('');
  const [newKeyRole, setNewKeyRole] = useState<'viewer' | 'reviewer' | 'admin'>('reviewer');
  const [createdKey, setCreatedKey] = useState('');

  const [alertService, setAlertService] = useState('checkout-api');
  const [alertSummary, setAlertSummary] = useState('');
  const [alertDesc, setAlertDesc] = useState('');
  const [alertOwner, setAlertOwner] = useState('');
  const [alertRepo, setAlertRepo] = useState('');
  const [alertSha, setAlertSha] = useState('');

  const health = useQuery({
    queryKey: ['checkout-lab'],
    enabled: !!api.labInfo,
    queryFn: ({ signal }) => api.labInfo!(signal),
    retry: false,
  });

  const me = useQuery({
    queryKey: ['auth-me'],
    enabled: !!api.getMe,
    queryFn: ({ signal }) => api.getMe!(signal),
    retry: false,
  });

  const repos = useQuery({
    queryKey: ['repositories'],
    enabled: !!api.listRepositories && me.isSuccess,
    queryFn: ({ signal }) => api.listRepositories!(signal),
    retry: false,
  });

  const apiKeys = useQuery({
    queryKey: ['api-keys'],
    enabled: !!api.listApiKeys && me.data?.role === 'admin',
    queryFn: ({ signal }) => api.listApiKeys!(signal),
    retry: false,
  });

  const audit = useQuery({
    queryKey: ['audit-events'],
    enabled: !!api.listAuditEvents && (me.data?.role === 'admin' || me.data?.role === 'reviewer'),
    queryFn: ({ signal }) => api.listAuditEvents!(25, signal),
    retry: false,
  });

  const outbox = useQuery({
    queryKey: ['outbox'],
    enabled: !!api.listOutbox && me.data?.role === 'admin',
    queryFn: ({ signal }) => api.listOutbox!(undefined, signal),
    retry: false,
  });

  const signIn = useMutation({
    mutationFn: async () => {
      if (authMode === 'login') return api.login!(email, password);
      return api.register!({ email, password, tenant_name: tenantName, role: 'admin' });
    },
    onSuccess: (res) => {
      setAuth({ token: res.access_token, apiKey: '' });
      setPassword('');
      setAuthFeedback(`Signed in as ${res.user.email} (${res.user.role}).`);
      notify('Signed in.');
    },
    onError: (e) => setAuthFeedback(e.message),
  });

  const addRepo = useMutation({
    mutationFn: () =>
      api.registerRepository!({
        owner: repoOwner.trim(),
        name: repoName.trim(),
        local_path: repoPath.trim(),
        allowed_paths: repoAllowed
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      }),
    onSuccess: () => {
      setRepoOwner('');
      setRepoName('');
      setRepoPath('');
      setRepoAllowed('');
      void qc.invalidateQueries({ queryKey: ['repositories'] });
      void qc.invalidateQueries({ queryKey: ['audit-events'] });
      notify('Repository registered.');
    },
    onError: (e) => notify(e.message),
  });

  const removeRepo = useMutation({
    mutationFn: (id: string) => api.deleteRepository!(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['repositories'] });
      notify('Repository removed.');
    },
    onError: (e) => notify(e.message),
  });

  const mintKey = useMutation({
    mutationFn: () => api.createApiKey!(newKeyName.trim(), newKeyRole),
    onSuccess: (res) => {
      setCreatedKey(res.api_key);
      setNewKeyName('');
      void qc.invalidateQueries({ queryKey: ['api-keys'] });
      notify('API key created. Copy it now.');
    },
    onError: (e) => notify(e.message),
  });

  const submitAlert = useMutation({
    mutationFn: () =>
      api.createAlertIncident!(
        {
          source: 'alert',
          service: alertService.trim(),
          severity: 'high',
          environment: 'production',
          summary: alertSummary.trim(),
          description: alertDesc.trim(),
          repository: {
            owner: alertOwner.trim(),
            name: alertRepo.trim(),
            commit_sha: alertSha.trim(),
          },
          auto_investigate: true,
        },
        crypto.randomUUID(),
      ),
    onSuccess: (inc) => {
      setAlertSummary('');
      setAlertDesc('');
      void qc.invalidateQueries({ queryKey: ['incidents'] });
      notify(`Created incident ${inc.display_id}.`);
    },
    onError: (e) => notify(e.message),
  });

  async function handleSignOut() {
    try {
      if (auth.token && api.logout) await api.logout();
    } catch {
      // Clear local session even if backend token already expired.
    }
    clearAuth();
  }

  const revokeKey = useMutation({
    mutationFn: (id: string) => api.revokeApiKey!(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['api-keys'] });
      notify('API key revoked.');
    },
    onError: (e) => notify(e.message),
  });

  const retryJob = useMutation({
    mutationFn: (id: string) => api.retryOutbox!(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['outbox'] });
      notify('Outbox event requeued.');
    },
    onError: (e) => notify(e.message),
  });

  return (
    <div className="ops-grid">
      {health.data && (
        <section className="connection-card">
          <h2>
            <ShieldCheck size={16} /> Backend runtime
          </h2>
          <dl className="kv-list">
            <dt>Version</dt>
            <dd>{health.data.version ?? '1.0'}</dd>
            <dt>Database</dt>
            <dd>{health.data.db_backend ?? 'sqlite'}</dd>
            <dt>Queue</dt>
            <dd>{health.data.queue_backend ?? 'memory'}</dd>
            <dt>Auth mode</dt>
            <dd>{health.data.auth_mode ?? 'local'}</dd>
            <dt>Runner</dt>
            <dd>{health.data.runner}</dd>
            <dt>Telemetry</dt>
            <dd>{(health.data.telemetry ?? ['local']).join(', ')}</dd>
            <dt>Model</dt>
            <dd>{health.data.model_configured ? 'Configured' : 'Local rules'}</dd>
          </dl>
        </section>
      )}

      <section className="connection-card">
        <h2>
          <KeyRound size={16} /> Authentication & session
        </h2>
        {me.data ? (
          <div className="stack-sm">
            <p className="code-block">
              {me.data.email} · role: {me.data.role} · tenant: {me.data.tenant_id} ({me.data.auth_type})
            </p>
            {(auth.token || auth.apiKey) && (
              <button className="button" type="button" onClick={() => void handleSignOut()}>
                Sign out / clear session
              </button>
            )}
          </div>
        ) : (
          <p className="form-hint">
            Sign in with a backend account or paste an API key (<code>X-API-Key</code>).
          </p>
        )}
        <div className="mini-tabs">
          <button
            type="button"
            className={authMode === 'login' ? 'active' : ''}
            onClick={() => setAuthMode('login')}
          >
            Sign in
          </button>
          <button
            type="button"
            className={authMode === 'register' ? 'active' : ''}
            onClick={() => setAuthMode('register')}
          >
            Register
          </button>
        </div>
        <form
          className="stack-sm"
          onSubmit={(e) => {
            e.preventDefault();
            signIn.mutate();
          }}
        >
          <label className="field">
            Email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </label>
          <label className="field">
            Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          {authMode === 'register' && (
            <label className="field">
              Workspace name
              <input value={tenantName} onChange={(e) => setTenantName(e.target.value)} required />
            </label>
          )}
          <button className="button primary" disabled={signIn.isPending}>
            {signIn.isPending ? 'Working…' : authMode === 'login' ? 'Sign in' : 'Create account'}
          </button>
        </form>
        <div className="stack-sm" style={{ marginTop: 12 }}>
          <label className="field">
            Or use API key
            <input value={apiKeyDraft} onChange={(e) => setApiKeyDraft(e.target.value)} placeholder="fl_…" />
          </label>
          <button
            className="button"
            type="button"
            disabled={!apiKeyDraft.trim()}
            onClick={() => {
              setAuth({ token: '', apiKey: apiKeyDraft.trim() });
              setApiKeyDraft('');
              notify('API key applied for this browser session.');
            }}
          >
            Apply API key
          </button>
        </div>
        {authFeedback && (
          <p role="status" className="code-block">
            {authFeedback}
          </p>
        )}
      </section>

      {me.data?.role === 'admin' && (
        <section className="connection-card">
          <h2>
            <GitBranch size={16} /> Registered repositories
          </h2>
          <p className="form-hint">
            Allowlisted local Git repositories inspected at pinned SHAs during external incident
            investigations.
          </p>
          <form
            className="stack-sm"
            onSubmit={(e) => {
              e.preventDefault();
              addRepo.mutate();
            }}
          >
            <div className="two-col">
              <label className="field">
                Owner
                <input
                  value={repoOwner}
                  onChange={(e) => setRepoOwner(e.target.value)}
                  placeholder="acme"
                  required
                />
              </label>
              <label className="field">
                Name
                <input
                  value={repoName}
                  onChange={(e) => setRepoName(e.target.value)}
                  placeholder="api-service"
                  required
                />
              </label>
            </div>
            <label className="field">
              Local path
              <input
                value={repoPath}
                onChange={(e) => setRepoPath(e.target.value)}
                placeholder="/path/to/repo"
                required
              />
            </label>
            <label className="field">
              Allowed paths (comma-separated)
              <input
                value={repoAllowed}
                onChange={(e) => setRepoAllowed(e.target.value)}
                placeholder="src/app.py, src/payments.py"
              />
            </label>
            <button className="button primary" disabled={addRepo.isPending}>
              Register repository
            </button>
          </form>
          <div className="compact-list">
            {(repos.data ?? []).map((r) => (
              <div className="compact-row" key={r.id}>
                <div>
                  <strong>
                    {r.owner}/{r.name}
                  </strong>
                  <small>{r.local_path}</small>
                </div>
                <button
                  className="icon-button"
                  aria-label={`Delete ${r.owner}/${r.name}`}
                  onClick={() => removeRepo.mutate(r.id)}
                >
                  <Trash2 size={15} />
                </button>
              </div>
            ))}
            {repos.data && repos.data.length === 0 && (
              <small className="muted">No repositories registered yet.</small>
            )}
          </div>
        </section>
      )}

      {me.data?.role === 'admin' && (
        <section className="connection-card">
          <h2>
            <KeyRound size={16} /> API keys
          </h2>
          <form
            className="inline-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (newKeyName.trim()) mintKey.mutate();
            }}
          >
            <input
              value={newKeyName}
              onChange={(e) => setNewKeyName(e.target.value)}
              placeholder="CI or webhook key name"
              required
            />
            <select
              value={newKeyRole}
              onChange={(e) => setNewKeyRole(e.target.value as 'viewer' | 'reviewer' | 'admin')}
              aria-label="API key role"
            >
              <option value="viewer">viewer</option>
              <option value="reviewer">reviewer</option>
              <option value="admin">admin</option>
            </select>
            <button className="button primary" disabled={mintKey.isPending}>
              Create key
            </button>
          </form>
          {createdKey && <p className="code-block">Save this key now (shown once): {createdKey}</p>}
          <div className="compact-list">
            {(apiKeys.data ?? []).map((k) => (
              <div className="compact-row" key={k.id}>
                <div>
                  <strong>{k.name}</strong>
                  <small>
                    {k.prefix}… · {k.role}
                    {k.revoked_at ? ' · revoked' : ''}
                  </small>
                </div>
                {!k.revoked_at && (
                  <button className="button" type="button" onClick={() => revokeKey.mutate(k.id)}>
                    Revoke
                  </button>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {me.data && (me.data.role === 'admin' || me.data.role === 'reviewer') && api.createAlertIncident && (
        <section className="connection-card">
          <h2>Submit external alert incident</h2>
          <p className="form-hint">
            Manually trigger an external alert investigation against a registered repository commit.
          </p>
          <form
            className="stack-sm"
            onSubmit={(e) => {
              e.preventDefault();
              submitAlert.mutate();
            }}
          >
            <div className="two-col">
              <label className="field">
                Service
                <input value={alertService} onChange={(e) => setAlertService(e.target.value)} required />
              </label>
              <label className="field">
                Commit SHA (40 hex)
                <input
                  value={alertSha}
                  onChange={(e) => setAlertSha(e.target.value)}
                  pattern="[0-9a-f]{40}"
                  placeholder="0123…abcd"
                  required
                />
              </label>
            </div>
            <div className="two-col">
              <label className="field">
                Repo owner
                <input
                  value={alertOwner}
                  onChange={(e) => setAlertOwner(e.target.value)}
                  placeholder="acme"
                  required
                />
              </label>
              <label className="field">
                Repo name
                <input
                  value={alertRepo}
                  onChange={(e) => setAlertRepo(e.target.value)}
                  placeholder="api-service"
                  required
                />
              </label>
            </div>
            <label className="field">
              Summary
              <input
                value={alertSummary}
                onChange={(e) => setAlertSummary(e.target.value)}
                placeholder="HTTP 500 spike on POST /charge"
                required
              />
            </label>
            <label className="field">
              Description
              <textarea
                rows={2}
                value={alertDesc}
                onChange={(e) => setAlertDesc(e.target.value)}
                placeholder="Observed error details…"
                required
              />
            </label>
            <button className="button primary" disabled={submitAlert.isPending}>
              Create alert incident
            </button>
          </form>
        </section>
      )}

      {me.data && (me.data.role === 'admin' || me.data.role === 'reviewer') && (
        <section className="connection-card">
          <h2>Recent audit events</h2>
          <div className="compact-list">
            {(audit.data ?? []).slice(0, 8).map((ev) => (
              <div className="compact-row" key={ev.id}>
                <div>
                  <strong>{ev.action}</strong>
                  <small>
                    {ev.resource_type} · {ev.resource_id.slice(0, 12)} · {ev.actor_id}
                  </small>
                </div>
                <small>{ev.created_at.slice(11, 19)}</small>
              </div>
            ))}
            {audit.data && audit.data.length === 0 && (
              <small className="muted">No audit events recorded yet.</small>
            )}
          </div>
        </section>
      )}

      {me.data?.role === 'admin' && (
        <section className="connection-card">
          <h2>Transactional outbox</h2>
          <div className="compact-list">
            {(outbox.data ?? []).slice(0, 8).map((ev) => (
              <div className="compact-row" key={ev.id}>
                <div>
                  <strong>{ev.topic}</strong>
                  <small>
                    {ev.status} · attempts: {ev.attempts}
                  </small>
                </div>
                {ev.status === 'failed' && (
                  <button className="button" type="button" onClick={() => retryJob.mutate(ev.id)}>
                    <RefreshCw size={13} /> Retry
                  </button>
                )}
              </div>
            ))}
            {outbox.data && outbox.data.length === 0 && <small className="muted">Outbox is empty.</small>}
          </div>
        </section>
      )}
    </div>
  );
}

export function Settings() {
  const { config, setConfig, resetDemo, auth } = useApp();
  const [draft, setDraft] = useState<ConnectionConfig>(config);
  const [feedback, setFeedback] = useState('');
  const [busy, setBusy] = useState(false);
  const [reset, setReset] = useState(false);

  function change(next: Partial<ConnectionConfig>) {
    setDraft((d) => ({ ...d, ...next }));
    setFeedback('');
  }

  async function test() {
    setBusy(true);
    setFeedback('');
    try {
      const probe = createHttpApi({
        baseUrl: draft.baseUrl,
        credentials: draft.credentials,
        getHeaders: () => {
          const h: Record<string, string> = {};
          if (auth.token) h.Authorization = `Bearer ${auth.token}`;
          else if (auth.apiKey) h['X-API-Key'] = auth.apiKey;
          return h;
        },
      });
      const info = await probe.labInfo?.();
      const rows = await probe.listIncidents();
      const detail = info
        ? ` (${info.db_backend ?? 'sqlite'} · ${info.queue_backend ?? 'memory'} · auth:${info.auth_mode ?? 'local'})`
        : '';
      setFeedback(`Connection verified${detail}: ${rows.length} incidents loaded.`);
    } catch (e) {
      setFeedback(e instanceof Error ? e.message : 'Connection failed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeading
        eyebrow="( 06 )   Configuration"
        title="Connections"
        description="Manage your data source and workspace access."
      />
      <div className="connection-layout">
        <form
          className="connection-form"
          onSubmit={(e) => {
            e.preventDefault();
            try {
              setConfig({ ...draft, baseUrl: normalizeBaseUrl(draft.baseUrl) });
              setFeedback('Settings saved.');
            } catch (err) {
              setFeedback((err as Error).message);
            }
          }}
        >
          <h2>Data source</h2>
          <label className="field">
            Mode
            <select
              disabled={busy}
              value={draft.mode}
              onChange={(e) => change({ mode: e.target.value as 'demo' | 'http' })}
            >
              <option value="demo">Demo — illustrative local fixtures</option>
              <option value="http">HTTP — real backend API</option>
            </select>
          </label>
          <label className="field">
            API base URL
            <input
              disabled={busy}
              value={draft.baseUrl}
              onChange={(e) => change({ baseUrl: e.target.value })}
              placeholder="https://api.example.com/api/v1"
            />
          </label>
          <label className="field">
            Session credentials
            <select
              disabled={busy}
              value={draft.credentials}
              onChange={(e) => change({ credentials: e.target.value as RequestCredentials })}
            >
              <option value="same-origin">Same origin</option>
              <option value="include">Include cross-origin cookies</option>
              <option value="omit">Omit cookies</option>
            </select>
          </label>
          <p className="form-hint">
            Session tokens are kept in browser session storage only. HTTP failures never fall back to demo
            data.
          </p>
          <div className="modal-actions">
            <button className="button" type="button" disabled={busy} onClick={test}>
              {busy ? 'Testing…' : 'Test connection'}
            </button>
            <button className="button primary" disabled={busy}>
              Save connection
            </button>
          </div>
          {feedback && (
            <p role="status" className="code-block">
              {feedback}
            </p>
          )}
        </form>
        <div>
          <section className="connection-card">
            <h2>One interface. Your backend.</h2>
            <p>
              The typed FaultLensApi adapter connects directly to FastAPI with Zod validation, optional
              JWT/API-key auth, and live telemetry.
            </p>
            <p className="code-block">
              NEXT_PUBLIC_API_MODE=http
              <br />
              NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000/api/v1
            </p>
            <a
              className="text-link"
              href="https://github.com/arpitkjaiswal/FaultLens/blob/main/docs/FRONTEND_API.md"
              target="_blank"
              rel="noreferrer"
            >
              Integration guide <ArrowUpRight size={14} />
            </a>
          </section>
          <section className="connection-card">
            <h2>Reset demo workspace</h2>
            <p>Restore the sample incidents and simulated review history in this browser.</p>
            <button className="button" disabled={config.mode !== 'demo'} onClick={() => setReset(true)}>
              Reset demo
            </button>
          </section>
        </div>
      </div>
      {config.mode === 'http' && <BackendOpsPanels />}
      <Modal open={reset} onClose={() => setReset(false)} title="Reset demo data?">
        <p className="modal-description">
          This clears simulated runs and reviews stored in this browser. Your backend is not affected.
        </p>
        <div className="modal-actions">
          <button className="button" onClick={() => setReset(false)}>
            Cancel
          </button>
          <button
            className="button primary"
            onClick={() => {
              resetDemo();
              setReset(false);
            }}
          >
            Reset demo data
          </button>
        </div>
      </Modal>
    </>
  );
}
