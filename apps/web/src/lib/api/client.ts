import { z } from 'zod';
import {
  apiKeyItemSchema,
  auditEventSchema,
  authTokenSchema,
  changePasswordResultSchema,
  createdApiKeySchema,
  executionResultSchema,
  forgotPasswordResultSchema,
  healthSchema,
  hypothesisSchema,
  incidentSchema,
  outboxEventSchema,
  principalSchema,
  reportSchema,
  repositorySchema,
  resetPasswordResultSchema,
  reviewEventSchema,
  reviewInputSchema,
  reviewResultSchema,
  runSchema,
  tracePayloadSchema,
  type ApiKeyItem,
  type AuditEvent,
  type ExecutionResult,
  type HealthInfo,
  type Hypothesis,
  type Incident,
  type Investigation,
  type OutboxEvent,
  type Principal,
  type Report,
  type RepositoryItem,
  type ReviewEvent,
  type ReviewInput,
  type ReviewResult,
  type TracePayload,
} from './schema';

/** UI depends only on this port. Implement it for REST, GraphQL, or an SDK. */
export type Scenario = 'retry' | 'timeout' | 'schema';

export type RegisterInput = {
  email: string;
  password: string;
  tenant_name: string;
  role?: 'admin' | 'reviewer' | 'viewer';
};

export type RegisterRepoInput = {
  owner: string;
  name: string;
  local_path: string;
  default_branch?: string;
  allowed_paths: string[];
};

export type AlertIncidentInput = {
  source: 'alert';
  service: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  environment: string;
  summary: string;
  description: string;
  trace_id?: string;
  repository: { owner: string; name: string; commit_sha: string };
  auto_investigate?: boolean;
};

export interface FaultLensApi {
  labInfo?(signal?: AbortSignal): Promise<HealthInfo>;
  triggerCheckout?(scenario: Scenario, key: string, auto: boolean): Promise<Incident>;
  listIncidents(signal?: AbortSignal): Promise<Incident[]>;
  getIncident(id: string, signal?: AbortSignal): Promise<Incident>;
  getInvestigation(id: string, signal?: AbortSignal): Promise<Investigation>;
  getReport(id: string, signal?: AbortSignal): Promise<Report>;
  startInvestigation(incidentId: string, revision: string, idempotencyKey: string): Promise<{ id: string }>;
  reviewPatch(patchId: string, input: ReviewInput, idempotencyKey: string): Promise<ReviewResult>;

  // Extended production backend operations (optional so minimal adapters keep working)
  listReviewEvents?(patchId: string, signal?: AbortSignal): Promise<ReviewEvent[]>;
  listHypotheses?(runId: string, signal?: AbortSignal): Promise<Hypothesis[]>;
  listExecutions?(runId: string, signal?: AbortSignal): Promise<ExecutionResult[]>;
  createAlertIncident?(input: AlertIncidentInput, key: string): Promise<Incident>;
  getTrace?(traceId: string, signal?: AbortSignal): Promise<TracePayload>;
  login?(email: string, password: string): Promise<z.infer<typeof authTokenSchema>>;
  register?(input: RegisterInput): Promise<z.infer<typeof authTokenSchema>>;
  forgotPassword?(email: string): Promise<z.infer<typeof forgotPasswordResultSchema>>;
  resetPassword?(token: string, newPassword: string): Promise<z.infer<typeof resetPasswordResultSchema>>;
  changePassword?(currentPassword: string, newPassword: string): Promise<z.infer<typeof changePasswordResultSchema>>;
  logout?(): Promise<{ revoked: boolean }>;
  getMe?(signal?: AbortSignal): Promise<Principal>;
  listApiKeys?(signal?: AbortSignal): Promise<ApiKeyItem[]>;
  createApiKey?(name: string, role: 'admin' | 'reviewer' | 'viewer'): Promise<z.infer<typeof createdApiKeySchema>>;
  revokeApiKey?(id: string): Promise<{ id: string; revoked_at: string }>;
  listRepositories?(signal?: AbortSignal): Promise<RepositoryItem[]>;
  registerRepository?(input: RegisterRepoInput): Promise<RepositoryItem>;
  deleteRepository?(id: string): Promise<{ id: string; deleted: string }>;
  listAuditEvents?(limit?: number, signal?: AbortSignal): Promise<AuditEvent[]>;
  listOutbox?(status?: string, signal?: AbortSignal): Promise<OutboxEvent[]>;
  retryOutbox?(id: string): Promise<{ id: string; status: string }>;
}

export class ApiError extends Error {
  constructor(message: string, public status = 0, public code = 'request_failed') {
    super(message);
    this.name = 'ApiError';
  }
}

export type ConnectionConfig = { mode: 'demo' | 'http'; baseUrl: string; credentials: RequestCredentials };

export function normalizeBaseUrl(input: string) {
  const value = input.trim().replace(/\/+$/, '');
  if (value.startsWith('/') && !value.startsWith('//') && !/[?#\\]/.test(value)) return value;
  let url: URL;
  try { url = new URL(value); } catch { throw new Error('Use an http(s) URL or an absolute path such as /api/v1.'); }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new Error('Use an http(s) URL without credentials, query parameters, or a fragment.');
  }
  return value;
}

export type HttpOptions = {
  baseUrl: string;
  credentials?: RequestCredentials;
  timeoutMs?: number;
  fetcher?: typeof fetch;
  getHeaders?: () => HeadersInit | Promise<HeadersInit>;
};

export function createHttpApi(options: HttpOptions): FaultLensApi {
  const base = normalizeBaseUrl(options.baseUrl);
  const fetcher = options.fetcher ?? fetch;
  async function request<T>(path: string, schema: z.ZodType<T>, init: RequestInit = {}) {
    const headers = new Headers(await options.getHeaders?.());
    headers.set('Accept', 'application/json');
    if (init.body) headers.set('Content-Type', 'application/json');
    new Headers(init.headers).forEach((value, key) => headers.set(key, value));
    const timeout = AbortSignal.timeout(options.timeoutMs ?? 15000);
    const signal = init.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
    let response: Response;
    try {
      response = await fetcher(`${base}${path}`, {
        ...init,
        headers,
        signal,
        credentials: options.credentials ?? 'same-origin',
        cache: 'no-store',
      });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new ApiError(
        timeout.aborted
          ? 'The API took too long to respond. Please retry.'
          : 'Cannot reach the API. Check the address, CORS policy, and network connection.'
      );
    }
    if (!response.ok) {
      const messages: Record<number, string> = {
        401: 'Authentication failed or your session expired. Check your credentials or sign in.',
        403: 'Your account does not have permission for this action.',
        404: 'This resource could not be found.',
        409: 'The patch or investigation changed. Refresh and review the latest version.',
        429: 'The API is rate limiting requests. Please try again shortly.',
      };
      throw new ApiError(
        messages[response.status] ?? `The API returned HTTP ${response.status}. Try again or contact your backend operator.`,
        response.status
      );
    }
    let raw: unknown;
    try { raw = await response.json(); } catch { throw new ApiError('The API returned invalid JSON.', response.status, 'invalid_response'); }
    const parsed = schema.safeParse(raw);
    if (!parsed.success) throw new ApiError('The API response does not match the FaultLens contract. See docs/FRONTEND_API.md.', response.status, 'invalid_response');
    return parsed.data;
  }

  return {
    labInfo: signal => request('/health', healthSchema, { signal }),
    triggerCheckout: (scenario, key, auto) => request('/incidents', incidentSchema, {
      method: 'POST',
      headers: { 'Idempotency-Key': key },
      body: JSON.stringify({ scenario, auto_investigate: auto }),
    }),
    async listIncidents(signal) {
      // Cursor pagination is resolved here; components see a complete, validated collection.
      const all: Incident[] = [];
      let cursor: string | undefined;
      const seen = new Set<string>();
      do {
        const params = new URLSearchParams({ limit: '100' });
        if (cursor) params.set('cursor', cursor);
        const page = await request(`/incidents?${params}`, z.object({
          items: z.array(incidentSchema),
          next_cursor: z.string().nullable().optional(),
        }), { signal });
        all.push(...page.items);
        cursor = page.next_cursor ?? undefined;
        if (cursor && (seen.has(cursor) || seen.size >= 99)) {
          throw new ApiError('Pagination did not terminate. Narrow the backend collection or fix its cursor response.', 0, 'invalid_response');
        }
        if (cursor) seen.add(cursor);
      } while (cursor);
      return [...new Map(all.map(i => [i.id, i])).values()];
    },
    getIncident: (id, signal) => request(`/incidents/${encodeURIComponent(id)}`, incidentSchema, { signal }),
    getInvestigation: (id, signal) => request(`/investigations/${encodeURIComponent(id)}`, runSchema, { signal }),
    getReport: (id, signal) => request(`/investigations/${encodeURIComponent(id)}/report`, reportSchema, { signal }),
    startInvestigation: (id, revision, key) => request(`/incidents/${encodeURIComponent(id)}/investigations`, z.object({ id: z.string() }), {
      method: 'POST',
      headers: { 'Idempotency-Key': key },
      body: JSON.stringify({ repository_revision: revision }),
    }),
    reviewPatch: async (id, input, key) => request(`/patches/${encodeURIComponent(id)}/reviews`, reviewResultSchema, {
      method: 'POST',
      headers: { 'Idempotency-Key': key },
      body: JSON.stringify(reviewInputSchema.parse(input)),
    }),

    // Extended backend integrations
    listReviewEvents: async (patchId, signal) => (
      await request(`/patches/${encodeURIComponent(patchId)}/reviews`, z.object({ items: z.array(reviewEventSchema) }), { signal })
    ).items,
    listHypotheses: async (runId, signal) => (
      await request(`/investigations/${encodeURIComponent(runId)}/hypotheses`, z.object({ items: z.array(hypothesisSchema) }), { signal })
    ).items,
    listExecutions: async (runId, signal) => (
      await request(`/investigations/${encodeURIComponent(runId)}/executions`, z.object({ items: z.array(executionResultSchema) }), { signal })
    ).items,
    createAlertIncident: (input, key) => request('/incidents', incidentSchema, {
      method: 'POST',
      headers: { 'Idempotency-Key': key },
      body: JSON.stringify(input),
    }),
    getTrace: (traceId, signal) => request(`/telemetry/traces/${encodeURIComponent(traceId)}`, tracePayloadSchema, { signal }),
    login: (email, password) => request('/auth/login', authTokenSchema, {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
    register: input => request('/auth/register', authTokenSchema, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
    forgotPassword: email => request('/auth/forgot-password', forgotPasswordResultSchema, {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),
    resetPassword: (token, newPassword) => request('/auth/reset-password', resetPasswordResultSchema, {
      method: 'POST',
      body: JSON.stringify({ token, new_password: newPassword }),
    }),
    changePassword: (currentPassword, newPassword) => request('/auth/change-password', changePasswordResultSchema, {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    }),
    logout: () => request('/auth/logout', z.object({ revoked: z.boolean() }), {
      method: 'POST',
    }),
    getMe: signal => request('/auth/me', principalSchema, { signal }),
    listApiKeys: async signal => (
      await request('/auth/api-keys', z.object({ items: z.array(apiKeyItemSchema) }), { signal })
    ).items,
    createApiKey: (name, role) => request('/auth/api-keys', createdApiKeySchema, {
      method: 'POST',
      body: JSON.stringify({ name, role }),
    }),
    revokeApiKey: id => request(`/auth/api-keys/${encodeURIComponent(id)}`, z.object({ id: z.string(), revoked_at: z.string() }), {
      method: 'DELETE',
    }),
    listRepositories: async signal => (
      await request('/repositories', z.object({ items: z.array(repositorySchema) }), { signal })
    ).items,
    registerRepository: input => request('/repositories', repositorySchema, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
    deleteRepository: id => request(`/repositories/${encodeURIComponent(id)}`, z.object({ id: z.string(), deleted: z.string() }), {
      method: 'DELETE',
    }),
    listAuditEvents: async (limit = 50, signal) => (
      await request(`/audit?limit=${limit}`, z.object({ items: z.array(auditEventSchema) }), { signal })
    ).items,
    listOutbox: async (status, signal) => {
      const qs = status ? `?status=${encodeURIComponent(status)}` : '';
      return (await request(`/outbox${qs}`, z.object({ items: z.array(outboxEventSchema) }), { signal })).items;
    },
    retryOutbox: id => request(`/outbox/${encodeURIComponent(id)}/retry`, z.object({ id: z.string(), status: z.string() }), {
      method: 'POST',
    }),
  };
}

export function canApprove(report: Report) {
  const v = report.verification;
  return (
    report.verdict === 'verified_for_fixture'
    && report.review.decision === 'pending'
    && !!report.patch
    && !!v
    && v.baseline.exit_code !== null
    && v.baseline.exit_code !== 0
    && v.baseline.matched_expected_failure === true
    && v.patched.exit_code === 0
    && v.patched.passed === true
    && v.regressions.exit_code === 0
    && v.regressions.passed === true
  );
}
