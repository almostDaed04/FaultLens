import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createDemoApi } from '../src/lib/demo/adapter';
import { demoSha } from '../src/lib/demo/fixtures';

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date('2026-12-17T09:00:00Z')); });
afterEach(() => { vi.useRealTimers(); });
async function settle<T>(promise: Promise<T>): Promise<T> {
  const result = promise.then(value => ({ ok: true as const, value }), error => ({ ok: false as const, error }));
  await vi.advanceTimersByTimeAsync(200);
  const outcome = await result;
  if (!outcome.ok) throw outcome.error;
  return outcome.value;
}
function memoryStorage() { const map = new Map<string, string>(); return { getItem: (key: string) => map.get(key) ?? null, setItem: (key: string, value: string) => { map.set(key, value); } }; }

describe('interactive demo adapter', () => {
  it('returns defensive copies of seeded incidents', async () => {
    const api = createDemoApi(); const first = await settle(api.listIncidents());
    first[0].summary = 'Locally mutated';
    expect((await settle(api.getIncident(first[0].id))).summary).not.toBe('Locally mutated');
  });
  it('ignores malformed local storage and remains usable when storage is blocked', async () => {
    const api = createDemoApi({ getItem: () => '{broken', setItem: () => { throw new Error('Quota exceeded'); } });
    expect((await settle(api.listIncidents())).length).toBeGreaterThan(0);
  });
  it('rejects unknown resources and stale repository revisions', async () => {
    const api = createDemoApi();
    await expect(settle(api.getIncident('missing'))).rejects.toMatchObject({ status: 404 });
    await expect(settle(api.startInvestigation('inc-1022', 'stale-sha', 'start-1'))).rejects.toMatchObject({ status: 409 });
  });
  it('returns the same run for a repeated start operation', async () => {
    const api = createDemoApi();
    const first = await settle(api.startInvestigation('inc-1022', demoSha, 'start-1'));
    const repeat = await settle(api.startInvestigation('inc-1022', demoSha, 'start-1'));
    expect(repeat).toEqual(first);
    expect((await settle(api.getIncident('inc-1022'))).latest_run_id).toBe(first.id);
  });
  it('advances a known fixture to review and an inconclusive fixture to needs-review', async () => {
    const api = createDemoApi();
    const schemaRun = await settle(api.startInvestigation('inc-1022', demoSha, 'start-1'));
    const timeoutRun = await settle(api.startInvestigation('inc-1020', demoSha, 'start-2'));
    await vi.advanceTimersByTimeAsync(13000);
    expect((await settle(api.getInvestigation(schemaRun.id))).status).toBe('awaiting_review');
    expect((await settle(api.getReport(schemaRun.id))).verdict).toBe('verified_for_fixture');
    expect((await settle(api.getInvestigation(timeoutRun.id))).status).toBe('needs_review');
    expect((await settle(api.getReport(timeoutRun.id))).patch).toBeNull();
  });
  it('does not invent a report while an investigation is still running', async () => {
    const api = createDemoApi(); const run = await settle(api.startInvestigation('inc-1022', demoSha, 'start-1'));
    await expect(settle(api.getReport(run.id))).rejects.toMatchObject({ status: 404 });
  });
  it('rejects stale patch digests before modifying the review', async () => {
    const api = createDemoApi(); const report = await settle(api.getReport('run-1024'));
    await expect(settle(api.reviewPatch(report.patch!.id, { decision: 'approve', diff_digest: 'stale-digest', comment: 'Reviewed the exact patch.' }, 'review-1'))).rejects.toMatchObject({ status: 409 });
    expect((await settle(api.getReport('run-1024'))).review.decision).toBe('pending');
  });
  it('persists an exact-patch review, returns the same result on retry, and rejects a second decision', async () => {
    const storage = memoryStorage(); const api = createDemoApi(storage); const report = await settle(api.getReport('run-1024'));
    const input = { decision: 'approve' as const, diff_digest: report.patch!.diff_digest, comment: 'Reviewed the complete fixture evidence.' };
    const result = await settle(api.reviewPatch(report.patch!.id, input, 'review-1'));
    expect(await settle(api.reviewPatch(report.patch!.id, input, 'review-1'))).toEqual(result);
    await expect(settle(api.reviewPatch(report.patch!.id, { ...input, decision: 'reject' }, 'review-2'))).rejects.toMatchObject({ status: 409 });
    const restored = createDemoApi(storage);
    expect((await settle(restored.getReport('run-1024'))).review.decision).toBe('approve');
  });
  it('reset restores a clean pending review', async () => {
    const api = createDemoApi(); const report = await settle(api.getReport('run-1024'));
    await settle(api.reviewPatch(report.patch!.id, { decision: 'reject', diff_digest: report.patch!.diff_digest, comment: 'Needs broader coverage before approval.' }, 'review-1'));
    api.reset();
    expect((await settle(api.getReport('run-1024'))).review.decision).toBe('pending');
  });
  it('honors cancellation of a pending demo read', async () => {
    const api = createDemoApi(); const controller = new AbortController();
    const pending = api.listIncidents(controller.signal);
    const expectation = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort(); await expectation;
  });
});
