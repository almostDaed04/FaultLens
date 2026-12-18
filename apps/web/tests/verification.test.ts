import { describe, expect, it } from 'vitest';
import { canApprove } from '../src/lib/api/client';
import { makeReport, seedIncidents } from '../src/lib/demo/fixtures';
import type { Report } from '../src/lib/api/schema';

const approvedFixture = () => makeReport(seedIncidents()[0]);
describe('patch approval gates', () => {
  it('allows a pending, fixture-verified patch with expected baseline failure and passing patched and regression runs', () => {
    expect(canApprove(approvedFixture())).toBe(true);
  });
  const cases: Array<[string, (report: Report) => void]> = [
    ['a missing patch', r => { r.patch = null; }],
    ['a missing verification result', r => { r.verification = null; }],
    ['an unverified verdict', r => { r.verdict = 'unverified'; }],
    ['a needs-review verdict', r => { r.verdict = 'needs_review'; }],
    ['a previously approved patch', r => { r.review.decision = 'approve'; }],
    ['a rejected patch', r => { r.review.decision = 'reject'; }],
    ['a baseline that unexpectedly passes', r => { r.verification!.baseline.exit_code = 0; }],
    ['an unavailable baseline result', r => { r.verification!.baseline.exit_code = null; }],
    ['a different baseline failure', r => { r.verification!.baseline.matched_expected_failure = false; }],
    ['missing failure-signature evidence', r => { delete r.verification!.baseline.matched_expected_failure; }],
    ['a failing patched fixture', r => { r.verification!.patched.exit_code = 1; }],
    ['a skipped patched fixture', r => { r.verification!.patched.exit_code = null; }],
    ['a patched fixture not marked passed', r => { r.verification!.patched.passed = false; }],
    ['a regression failure', r => { r.verification!.regressions.exit_code = 1; }],
    ['a missing regression verdict', r => { delete r.verification!.regressions.passed; }],
  ];
  it.each(cases)('blocks approval for %s', (_, mutate) => {
    const report = approvedFixture(); mutate(report); expect(canApprove(report)).toBe(false);
  });
});
