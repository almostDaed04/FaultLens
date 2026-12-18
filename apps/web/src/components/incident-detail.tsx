'use client';

import Link from 'next/link';
import { useRef, useState } from 'react';
import { useQuery, useQueryClient, useMutation } from '@tanstack/react-query';
import { ArrowLeft, Download, Play, CheckCircle2, Clock3, RefreshCw, Sparkles, History } from 'lucide-react';
import { useApp } from './providers';
import { Loading, ErrorState, Empty, Status, Severity, Modal } from './ui';
import { canApprove, ApiError } from '@/lib/api/client';
import { reviewInputSchema, type Report } from '@/lib/api/schema';
import { downloadText, activeStatuses } from '@/lib/format';

const tabs = ['Overview', 'Evidence', 'Trace waterfall', 'Patch & verification', 'Activity'];

function Gates({ report }: { report: Report }) {
  const v = report.verification;
  if (!v)
    return (
      <Empty
        title="No verification results"
        description="Results appear after the backend executes the fixture."
      />
    );
  return (
    <div className="verification-grid">
      {[
        {
          name: 'Baseline reproduction',
          g: v.baseline,
          ok:
            v.baseline.exit_code !== null &&
            v.baseline.exit_code !== 0 &&
            v.baseline.matched_expected_failure === true,
        },
        { name: 'Patched fixture', g: v.patched, ok: v.patched.passed === true && v.patched.exit_code === 0 },
        {
          name: 'Regression suite',
          g: v.regressions,
          ok: v.regressions.passed === true && v.regressions.exit_code === 0,
        },
      ].map(({ name, g, ok }) => (
        <div className={ok ? 'gate' : 'gate incomplete'} key={name}>
          <div className="gate-title">
            {ok ? <CheckCircle2 size={17} /> : <Clock3 size={17} />}
            <strong>{name}</strong>
          </div>
          <p>
            {ok ? 'Required gate passed' : 'Incomplete or failed'}
            {g.duration_ms !== undefined ? ' · ' + g.duration_ms + ' ms' : ''}
          </p>
          <div>
            <code>{g.command_id}</code>
            <span>Exit {g.exit_code ?? '—'}</span>
          </div>
          <small>
            {g.output?.split(' · ').map((part, n) => (
              <span className="test-output" key={n}>
                {part}
              </span>
            ))}
          </small>
        </div>
      ))}
    </div>
  );
}

export function IncidentDetail({ id }: { id: string }) {
  const { api, config, notify } = useApp();
  const qc = useQueryClient();
  const [tab, setTab] = useState('Overview');
  const [decision, setDecision] = useState<'approve' | 'reject' | null>(null);
  const [snapshot, setSnapshot] = useState<{ id: string; digest: string } | null>(null);
  const [comment, setComment] = useState('');
  const [ack, setAck] = useState(false);
  const [error, setError] = useState('');
  const startKey = useRef<string | null>(null);
  const reviewKey = useRef<string | null>(null);

  const q = useQuery({
    queryKey: ['incident', id],
    queryFn: ({ signal }) => api.getIncident(id, signal),
    refetchInterval: 1000,
  });
  const item = q.data;
  const runId = item?.latest_run_id;
  const running = !!item && activeStatuses.includes(item.status);
  const run = useQuery({
    queryKey: ['run', runId],
    queryFn: ({ signal }) => api.getInvestigation(runId!, signal),
    enabled: !!runId,
    refetchInterval: running ? 700 : false,
  });
  const result = useQuery({
    queryKey: ['report', runId],
    queryFn: ({ signal }) => api.getReport(runId!, signal),
    enabled: !!runId && !running,
    retry: 1,
    refetchInterval: 10000,
  });
  const report = result.data;

  const patchId = report?.patch?.id;
  const reviewEvents = useQuery({
    queryKey: ['review-events', patchId],
    queryFn: ({ signal }) => api.listReviewEvents!(patchId!, signal),
    enabled: !!patchId && !!api.listReviewEvents,
  });

  const executions = useQuery({
    queryKey: ['executions', runId],
    queryFn: ({ signal }) => api.listExecutions!(runId!, signal),
    enabled: !!runId && !running && !!api.listExecutions && tab === 'Patch & verification',
  });

  const liveTrace = useQuery({
    queryKey: ['trace', item?.trace_id],
    queryFn: ({ signal }) => api.getTrace!(item!.trace_id, signal),
    enabled:
      !!item?.trace_id && !!api.getTrace && tab === 'Trace waterfall' && (!report || !report.spans.length),
  });

  const refresh = () => qc.invalidateQueries();
  const start = useMutation({
    mutationFn: () => {
      startKey.current ??= crypto.randomUUID();
      return api.startInvestigation(id, item!.repository.commit_sha, startKey.current);
    },
    onSuccess: () => {
      startKey.current = null;
      void refresh();
      notify(config.mode === 'demo' ? 'Simulated investigation started.' : 'Investigation queued.');
    },
    onError: (e) => notify(e.message),
  });

  const review = useMutation({
    mutationFn: () => {
      if (!snapshot || !decision) throw Error('No patch selected.');
      reviewKey.current ??= crypto.randomUUID();
      return api.reviewPatch(
        snapshot.id,
        reviewInputSchema.parse({ decision, diff_digest: snapshot.digest, comment }),
        reviewKey.current,
      );
    },
    onSuccess: () => {
      setDecision(null);
      void refresh();
      notify('Review recorded. No code was merged or deployed.');
    },
    onError: (e) => {
      setError(e.message);
      if (e instanceof ApiError && e.status === 409) void refresh();
    },
  });

  function open(d: 'approve' | 'reject') {
    if (!report?.patch) return;
    setSnapshot({ id: report.patch.id, digest: report.patch.diff_digest });
    setDecision(d);
    setComment('');
    setAck(false);
    setError('');
    reviewKey.current = null;
  }

  if (q.isPending) return <Loading />;
  if (q.error) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  if (!item) return null;
  const stale = !!snapshot && snapshot.digest !== report?.patch?.diff_digest;
  const spans = report?.spans.length ? report.spans : (liveTrace.data?.spans ?? []);

  return (
    <>
      <Link className="back-link" href="/incidents">
        <ArrowLeft size={15} /> All incidents
      </Link>
      <div className="detail-heading">
        <div>
          <div className="detail-kicker">
            <span className="mono">{item.display_id}</span>
            <Severity value={item.severity} />
            <Status status={item.status} />
          </div>
          <h1>{item.summary}</h1>
          <p>{item.description}</p>
        </div>
        <div className="heading-actions">
          <button className="button" aria-label="Refresh incident" onClick={() => void refresh()}>
            <RefreshCw size={15} />
          </button>
          {report && (
            <button
              className="button"
              onClick={() =>
                downloadText(
                  `${item.display_id}-report.json`,
                  JSON.stringify({ mode: config.mode, incident: item, report }, null, 2),
                  'application/json',
                )
              }
            >
              <Download size={14} /> Export
            </button>
          )}
          {!running && item.status !== 'resolved' && (
            <button className="button primary" disabled={start.isPending} onClick={() => start.mutate()}>
              <Play size={14} />
              {runId ? 'Run again' : 'Investigate'}
            </button>
          )}
        </div>
      </div>
      <div className="detail-meta">
        <span>{item.service}-service</span>
        <span>{item.environment}</span>
        <code>{item.repository.commit_sha.slice(0, 7)}</code>
        <span>
          {item.occurrences} {item.occurrences === 1 ? 'occurrence' : 'occurrences'}
        </span>
      </div>
      <div className="detail-tabs" role="tablist" aria-label="Incident views">
        {tabs.map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={t === tab}
            aria-controls="detail-panel"
            id={`tab-${tabs.indexOf(t)}`}
            className={tab === t ? 'active' : ''}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      <div id="detail-panel" role="tabpanel" aria-labelledby={`tab-${tabs.indexOf(tab)}`}>
        {running && (
          <div className="running-banner">
            <Clock3 size={19} />
            <div>
              <strong>
                {config.mode === 'demo' ? 'Simulated investigation in progress' : 'Investigation in progress'}
              </strong>
              <p>
                {run.data?.steps.find((s) => s.status === 'running')?.name ?? 'Collecting evidence'} · Updates
                automatically
              </p>
            </div>
          </div>
        )}
        {tab === 'Activity' ? (
          <section className="panel">
            <div className="panel-header">
              <h2>Investigation timeline</h2>
              <code>{runId}</code>
            </div>
            {run.data ? (
              <div className="workflow-timeline">
                {run.data.steps.map((s, i) => (
                  <div className={`workflow-step ${s.status}`} key={s.id}>
                    <span>{s.status === 'complete' ? '✓' : i + 1}</span>
                    <div>
                      <h3>
                        {s.name}
                        <small>{s.status}</small>
                      </h3>
                      <p>{s.detail}</p>
                    </div>
                  </div>
                ))}
              </div>
            ) : run.error ? (
              <ErrorState error={run.error} retry={() => run.refetch()} />
            ) : (
              <Empty title="No run yet" description="Start an investigation to populate the timeline." />
            )}
          </section>
        ) : !report && running && run.data ? (
          <section className="panel">
            <div className="workflow-timeline">
              {run.data.steps.map((s, i) => (
                <div className={`workflow-step ${s.status}`} key={s.id}>
                  <span>{s.status === 'complete' ? '✓' : i + 1}</span>
                  <div>
                    <h3>
                      {s.name}
                      <small>{s.status}</small>
                    </h3>
                    <p>{s.detail}</p>
                  </div>
                </div>
              ))}
            </div>
          </section>
        ) : !report ? (
          <section className="panel">
            {result.error && !running ? (
              <ErrorState error={result.error} retry={() => result.refetch()} />
            ) : (
              <Empty
                title={running ? 'Following the evidence' : 'No report yet'}
                description="Start an investigation to collect evidence and propose a verified change."
              />
            )}
          </section>
        ) : tab === 'Overview' ? (
          <>
            <section className="panel root-cause">
              <div className="root-cause-label">
                <span>INVESTIGATION FINDING</span>
                <span className="verdict">{report.root_cause.status.replaceAll('_', ' ')}</span>
              </div>
              <h2>{report.root_cause.claim}</h2>
              <div className="root-cause-bottom">
                <span>{report.root_cause.evidence_ids.length} linked evidence sources</span>
                <button className="text-link" onClick={() => setTab('Evidence')}>
                  Inspect evidence →
                </button>
              </div>
            </section>
            {report.hypotheses.length > 0 && (
              <section className="panel hypotheses-panel">
                <div className="panel-header">
                  <h2>
                    <Sparkles size={15} /> Ranked hypotheses
                  </h2>
                  <span className="quiet-label">{report.hypotheses.length} evaluated</span>
                </div>
                <div className="hypothesis-list">
                  {report.hypotheses.map((h) => (
                    <div className="hypothesis-item" key={h.id}>
                      <div className="hypothesis-head">
                        <span className="mono">#{h.rank}</span>
                        <span className="verdict">{h.status.replaceAll('_', ' ')}</span>
                        <span className="confidence-pill">{Math.round(h.confidence * 100)}% confidence</span>
                      </div>
                      <p>{h.claim}</p>
                      <small>{h.supporting_ids.length} supporting evidence ref(s)</small>
                    </div>
                  ))}
                </div>
              </section>
            )}
            <div className="section-intro">
              <h2>From failure to verification</h2>
              <p>Recorded results for this fixture and selected suite.</p>
            </div>
            <Gates report={report} />
            <button className="button primary" onClick={() => setTab('Patch & verification')}>
              Inspect proposed patch →
            </button>
          </>
        ) : tab === 'Evidence' ? (
          <div className="evidence-grid">
            {report.evidence.map((e) => (
              <details className="evidence-card" key={e.id}>
                <summary>
                  <strong>
                    {e.kind.toUpperCase()} · {e.service}
                  </strong>
                  <p>{e.excerpt.split('\n')[0]}</p>
                </summary>
                <div className="evidence-expanded">
                  {e.why_relevant && <p className="evidence-reason">{e.why_relevant}</p>}
                  <pre>{e.excerpt}</pre>
                  <dl>
                    <dt>ID</dt>
                    <dd>{e.id}</dd>
                    <dt>Source</dt>
                    <dd>{e.locator}</dd>
                    <dt>Digest</dt>
                    <dd>{e.digest}</dd>
                  </dl>
                </div>
              </details>
            ))}
          </div>
        ) : tab === 'Trace waterfall' ? (
          <section className="panel">
            <div className="panel-header">
              <h2>Request waterfall</h2>
              <code>{item.trace_id}</code>
            </div>
            <div className="trace-waterfall">
              {spans.map((s) => {
                const max = Math.max(1, ...spans.map((x) => x.offset_ms + x.duration_ms));
                return (
                  <div className="trace-row" key={s.id}>
                    <div className="trace-name" style={{ paddingLeft: s.depth * 12 }}>
                      {s.name}
                      <small>
                        {s.service} · {s.status}
                      </small>
                    </div>
                    <div className="trace-track">
                      <div
                        className={`trace-bar ${s.status === 'error' ? 'error' : ''}`}
                        style={{
                          marginLeft: `${(s.offset_ms / max) * 80}%`,
                          width: `${Math.max(2, (s.duration_ms / max) * 80)}%`,
                        }}
                      />
                      <span>{s.duration_ms}ms</span>
                    </div>
                  </div>
                );
              })}
              {!spans.length && (
                <Empty
                  title="No span timings"
                  description="Include optional spans in the backend report or ingest OTLP traces."
                />
              )}
            </div>
          </section>
        ) : (
          <>
            <Gates report={report} />
            {executions.data && executions.data.length > 0 && (
              <details className="evidence-card" style={{ marginBottom: 16 }}>
                <summary>
                  <strong>Execution history ({executions.data.length} recorded run gates)</strong>
                </summary>
                <div className="evidence-expanded">
                  <div className="compact-list">
                    {executions.data.map((ex) => (
                      <div className="compact-row" key={ex.phase}>
                        <div>
                          <strong>
                            {ex.phase} · <code>{ex.command_id}</code>
                          </strong>
                          <small>
                            Exit {ex.exit_code ?? '—'} · {ex.duration_ms ?? 0} ms · {ex.output_digest ?? ''}
                          </small>
                        </div>
                        <span className="verdict">
                          {ex.passed ? 'passed' : ex.matched_expected_failure ? 'reproduced' : 'failed'}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </details>
            )}
            {report.patch ? (
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Proposed change</h2>
                    <p>
                      {report.patch.changed_paths.join(', ')}
                      {report.patch.source ? ` · ${report.patch.source}` : ''}
                    </p>
                  </div>
                  <button
                    className="button"
                    onClick={() => downloadText(`${item.display_id}.patch`, report.patch!.unified_diff)}
                  >
                    <Download size={14} /> Patch
                  </button>
                </div>
                <div className="diff-view">
                  {report.patch.unified_diff.split('\n').map((line, n) => (
                    <div
                      key={n}
                      className={
                        line.startsWith('+')
                          ? 'addition'
                          : line.startsWith('-')
                            ? 'deletion'
                            : line.startsWith('@@')
                              ? 'hunk'
                              : ''
                      }
                    >
                      <span className="line-number">{n + 1}</span>
                      <code>{line || ' '}</code>
                    </div>
                  ))}
                </div>
                <div className="diff-meta">
                  <span>Base {report.patch.base_sha.slice(0, 7)}</span>
                  <code style={{ overflowWrap: 'anywhere' }}>{report.patch.diff_digest}</code>
                </div>
                <div className="review-bar">
                  <div>
                    <strong>
                      {report.review.decision === 'pending'
                        ? 'Review this patch'
                        : `Review recorded: ${report.review.decision}`}
                    </strong>
                    <p>
                      {report.review.comment ?? 'Approval records a decision. It does not merge or deploy.'}
                    </p>
                  </div>
                  {report.review.decision === 'pending' && (
                    <div className="review-actions">
                      <button className="button" onClick={() => open('reject')}>
                        Reject patch
                      </button>
                      <button
                        className="button primary"
                        disabled={!canApprove(report)}
                        onClick={() => open('approve')}
                      >
                        Review & approve
                      </button>
                    </div>
                  )}
                </div>
                {reviewEvents.data && reviewEvents.data.length > 0 && (
                  <div className="review-audit">
                    <h3>
                      <History size={14} /> Review audit trail
                    </h3>
                    {reviewEvents.data.map((ev) => (
                      <div className="audit-row" key={ev.id}>
                        <span className="verdict">{ev.decision}</span>
                        <strong>{ev.actor_email || ev.actor_id}</strong>
                        <p>{ev.comment}</p>
                        <small>{ev.created_at}</small>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            ) : (
              <Empty
                title="No patch proposed"
                description="More evidence is required before a change can be verified."
              />
            )}
          </>
        )}
        {report && (
          <div className="limitations">
            <div>
              {report.limitations.map((l) => (
                <p key={l}>{l}</p>
              ))}
            </div>
          </div>
        )}
      </div>
      <Modal
        open={!!decision}
        onClose={() => {
          if (!review.isPending) setDecision(null);
        }}
        title={decision === 'approve' ? 'Approve this exact patch' : 'Reject this patch'}
      >
        <p className="modal-description">
          {config.mode === 'demo' ? 'This review is simulated. ' : ''}Review the exact diff, test results and
          limitations. No code is merged or deployed.
        </p>
        <div className="review-snapshot">
          <span>Patch digest</span>
          <code>{snapshot?.digest}</code>
        </div>
        <label className="field">
          Review note
          <textarea
            rows={4}
            value={comment}
            maxLength={2000}
            onChange={(e) => {
              setComment(e.target.value);
              reviewKey.current = null;
            }}
            placeholder="What did you verify?"
          />
        </label>
        <label className="checkbox-label">
          <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />I reviewed the
          diff, test gates and limitations.
        </label>
        {(error || stale) && (
          <p className="inline-error" role="alert">
            {stale ? 'The patch changed. Close this dialog and review the latest diff.' : error}
          </p>
        )}
        <div className="modal-actions">
          <button className="button" disabled={review.isPending} onClick={() => setDecision(null)}>
            Cancel
          </button>
          <button
            className="button primary"
            disabled={
              !ack ||
              review.isPending ||
              stale ||
              (decision === 'approve' && (!report || !canApprove(report)))
            }
            onClick={() => {
              const p = reviewInputSchema.safeParse({ decision, diff_digest: snapshot?.digest, comment });
              if (!p.success) {
                setError(p.error.issues[0].message);
                return;
              }
              setError('');
              review.mutate();
            }}
          >
            Record {decision === 'approve' ? 'approval' : 'rejection'}
          </button>
        </div>
      </Modal>
    </>
  );
}
