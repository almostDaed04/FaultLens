import { describe, expect, it, vi } from 'vitest';
import { ApiError, createHttpApi, normalizeBaseUrl } from '../src/lib/api/client';
import { seedIncidents } from '../src/lib/demo/fixtures';

const incidents = seedIncidents(Date.parse('2026-12-17T09:00:00Z'));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

function setup(responses: Response[]) {
  const fetcher = vi.fn<typeof fetch>();
  for (const response of responses) fetcher.mockResolvedValueOnce(response);
  return { fetcher, api: createHttpApi({ baseUrl: 'https://api.example.test/api/v1/', fetcher }) };
}

describe('API address normalization', () => {
  it('accepts a versioned HTTP address and removes trailing slashes', () => {
    expect(normalizeBaseUrl(' https://api.example.test/api/v1/// ')).toBe('https://api.example.test/api/v1');
  });
  it('supports a same-origin reverse-proxy path', () => {
    expect(normalizeBaseUrl('/api/v1/')).toBe('/api/v1');
  });
  it.each(['javascript:alert(1)', 'ftp://example.test/api', '//example.test/api', 'api/v1', 'https://name:secret@example.test/api', 'https://example.test/api?token=secret', 'https://example.test/api#fragment', '/api?secret=yes', '/api\\v1'])('rejects unsafe or ambiguous configuration: %s', address => {
    expect(() => normalizeBaseUrl(address)).toThrow();
  });
});

describe('HTTP incident retrieval', () => {
  it('follows encoded cursors and replaces duplicate IDs with the newest page version', async () => {
    const updated = { ...incidents[0], occurrences: 99 };
    const { api, fetcher } = setup([
      json({ items: [incidents[0]], next_cursor: 'page/2 + marker' }),
      json({ items: [updated, incidents[1]], next_cursor: null }),
    ]);
    const result = await api.listIncidents();
    expect(result).toEqual([updated, incidents[1]]);
    expect(fetcher.mock.calls[0][0]).toBe('https://api.example.test/api/v1/incidents?limit=100');
    expect(fetcher.mock.calls[1][0]).toBe('https://api.example.test/api/v1/incidents?limit=100&cursor=page%2F2+%2B+marker');
    expect(fetcher.mock.calls[0][1]).toMatchObject({ credentials: 'same-origin', cache: 'no-store' });
  });
  it('returns a valid empty collection without falling back to demo incidents', async () => {
    const { api } = setup([json({ items: [] })]);
    expect(await api.listIncidents()).toEqual([]);
  });
  it('rejects repeating cursors instead of hanging', async () => {
    const { api, fetcher } = setup([json({ items: [], next_cursor: 'repeat' }), json({ items: [], next_cursor: 'repeat' })]);
    await expect(api.listIncidents()).rejects.toMatchObject({ code: 'invalid_response' });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('does not return a successful partial collection if a later page fails', async () => {
    const { api } = setup([json({ items: [incidents[0]], next_cursor: 'second' }), json({}, 503)]);
    await expect(api.listIncidents()).rejects.toMatchObject({ status: 503 });
  });
  it('encodes resource identifiers as one path segment', async () => {
    const { api, fetcher } = setup([json(incidents[0])]);
    await api.getIncident('tenant/incident?x=y');
    expect(fetcher.mock.calls[0][0]).toBe('https://api.example.test/api/v1/incidents/tenant%2Fincident%3Fx%3Dy');
  });
  it('rejects unknown statuses at the API boundary', async () => {
    const { api } = setup([json({ items: [{ ...incidents[0], status: 'maybe_fixed' }] })]);
    await expect(api.listIncidents()).rejects.toMatchObject({ code: 'invalid_response' });
  });
  it('rejects invalid JSON and legacy array-shaped collection responses', async () => {
    const invalidJson = setup([new Response('<html>upstream failure</html>')]);
    await expect(invalidJson.api.listIncidents()).rejects.toMatchObject({ code: 'invalid_response' });
    const legacy = setup([json(incidents)]);
    await expect(legacy.api.listIncidents()).rejects.toMatchObject({ code: 'invalid_response' });
  });
  it.each([401, 403, 404, 409, 429, 500])('preserves HTTP %i and does not expose server error payloads', async status => {
    const { api } = setup([json({ error: 'SECRET_DATABASE_CONNECTION_STRING' }, status)]);
    try { await api.listIncidents(); throw new Error('Expected request failure'); }
    catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect(error).toMatchObject({ status });
      expect((error as Error).message).not.toContain('SECRET');
    }
  });
  it('turns network failure into an actionable connection error', async () => {
    const api = createHttpApi({ baseUrl: '/api/v1', fetcher: vi.fn<typeof fetch>().mockRejectedValue(new TypeError('Failed to fetch')) });
    await expect(api.listIncidents()).rejects.toMatchObject({ status: 0, message: expect.stringContaining('Cannot reach the API') });
  });
  it('preserves caller cancellation rather than reporting a network problem', async () => {
    const controller = new AbortController();
    const reason = new DOMException('Cancelled by caller', 'AbortError');
    controller.abort(reason);
    const api = createHttpApi({ baseUrl: '/api/v1', fetcher: vi.fn<typeof fetch>().mockRejectedValue(reason) });
    await expect(api.getIncident('inc-1', controller.signal)).rejects.toBe(reason);
  });
});

describe('HTTP mutations', () => {
  it('submits a pinned revision, an idempotency key, and injected session headers', async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(json({ id: 'run-1' }, 202));
    const api = createHttpApi({ baseUrl: '/api/v1', fetcher, credentials: 'include', getHeaders: async () => ({ 'X-CSRF-Token': 'test-csrf' }) });
    expect(await api.startInvestigation('inc-1', 'commit-1', 'operation-1')).toEqual({ id: 'run-1' });
    const [url, init] = fetcher.mock.calls[0];
    expect(url).toBe('/api/v1/incidents/inc-1/investigations');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include', body: JSON.stringify({ repository_revision: 'commit-1' }) });
    const headers = new Headers(init?.headers);
    expect(headers.get('Idempotency-Key')).toBe('operation-1');
    expect(headers.get('X-CSRF-Token')).toBe('test-csrf');
    expect(headers.get('Accept')).toBe('application/json');
    expect(headers.get('Content-Type')).toBe('application/json');
  });
  it('sends the reviewed digest and trimmed comment, then validates the result', async () => {
    const result = { decision: 'approve', created_at: '2026-12-17T09:00:00Z' };
    const { api, fetcher } = setup([json(result, 201)]);
    expect(await api.reviewPatch('patch/1', { decision: 'approve', diff_digest: 'sha256:exact', comment: '  Fixture and diff reviewed.  ' }, 'review-1')).toEqual(result);
    expect(fetcher.mock.calls[0][0]).toContain('/patches/patch%2F1/reviews');
    expect(JSON.parse(fetcher.mock.calls[0][1]?.body as string)).toEqual({ decision: 'approve', diff_digest: 'sha256:exact', comment: 'Fixture and diff reviewed.' });
    expect(new Headers(fetcher.mock.calls[0][1]?.headers).get('Idempotency-Key')).toBe('review-1');
  });
  it('does not send an invalid review', async () => {
    const { api, fetcher } = setup([]);
    await expect(api.reviewPatch('patch-1', { decision: 'reject', diff_digest: 'sha256:exact', comment: 'tiny' }, 'review-1')).rejects.toThrow();
    expect(fetcher).not.toHaveBeenCalled();
  });
});

describe('Extended backend endpoints', () => {
  it('parses extended health metadata, hypotheses, review events, and trace payloads', async () => {
    const { api } = setup([
      json({
        status: 'ok',
        version: '2.0.0',
        checkout_lab: true,
        runner: 'local',
        model_configured: false,
        db_backend: 'sqlite',
        queue_backend: 'memory',
        auth_mode: 'local',
        telemetry: ['local'],
      }),
      json({
        items: [
          {
            id: 'hyp-1',
            claim: 'Idempotency key suffix broke retry reuse.',
            rank: 1,
            confidence: 0.9,
            status: 'verified_for_fixture',
            supporting_ids: ['ev-1'],
            counter_ids: [],
          },
        ],
      }),
      json({
        items: [
          {
            id: 'rev-1',
            patch_id: 'p-1',
            run_id: 'r-1',
            incident_id: 'i-1',
            actor_id: 'local-user',
            actor_email: 'local@faultlens.invalid',
            decision: 'approve',
            diff_digest: 'sha256:abc',
            comment: 'Looks solid.',
            created_at: '2026-12-18T10:00:00Z',
          },
        ],
      }),
      json({
        trace_id: 't-1',
        logs: [{ service: 'order', event: 'timeout' }],
        spans: [
          { id: 's-1', name: 'POST /checkout', service: 'order', offset_ms: 0, duration_ms: 120, status: 'error', depth: 0 },
        ],
      }),
    ]);

    const health = await api.labInfo!();
    expect(health.db_backend).toBe('sqlite');
    expect(health.version).toBe('2.0.0');

    const hyps = await api.listHypotheses!('r-1');
    expect(hyps[0].rank).toBe(1);

    const reviews = await api.listReviewEvents!('p-1');
    expect(reviews[0].decision).toBe('approve');

    const trace = await api.getTrace!('t-1');
    expect(trace.spans).toHaveLength(1);
    expect(trace.logs).toHaveLength(1);
  });

  it('supports login, repositories, audit, and outbox retry', async () => {
    const { api, fetcher } = setup([
      json({
        user: { id: 'u-1', tenant_id: 't-1', email: 'dev@acme.test', role: 'admin' },
        access_token: 'jwt.token.here',
        token_type: 'bearer',
      }),
      json({
        id: 'repo-1',
        owner: 'acme',
        name: 'api',
        local_path: '/repos/api',
        default_branch: 'main',
        allowed_paths: ['app.py'],
        created_at: '2026-12-18T10:00:00Z',
      }, 201),
      json({ items: [] }),
      json({ id: 'evt-1', status: 'pending' }),
    ]);

    const session = await api.login!('dev@acme.test', 'secret');
    expect(session.access_token).toBe('jwt.token.here');

    const repo = await api.registerRepository!({
      owner: 'acme',
      name: 'api',
      local_path: '/repos/api',
      allowed_paths: ['app.py'],
    });
    expect(repo.owner).toBe('acme');

    expect(await api.listAuditEvents!(25)).toEqual([]);
    expect(await api.retryOutbox!('evt-1')).toEqual({ id: 'evt-1', status: 'pending' });
    expect(fetcher.mock.calls[3][0]).toBe('https://api.example.test/api/v1/outbox/evt-1/retry');
  });

  it('supports forgot, reset, and change password flows', async () => {
    const { api } = setup([
      json({ accepted: true, message: 'If an account exists for that email, a password reset link has been sent.' }),
      json({ reset: true }),
      json({ changed: true }),
    ]);
    const forgot = await api.forgotPassword!('dev@acme.test');
    expect(forgot.accepted).toBe(true);
    expect((await api.resetPassword!('a'.repeat(32), 'new-password-123')).reset).toBe(true);
    expect((await api.changePassword!('old-password-123', 'new-password-456')).changed).toBe(true);
  });
});
