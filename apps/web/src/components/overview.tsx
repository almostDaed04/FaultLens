'use client';
import Link from 'next/link';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  CheckCheck,
  ChevronRight,
  CircleDot,
  Clock3,
  FlaskConical,
  GitCommitHorizontal,
  Radio,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { useApp } from './providers';
import { Empty, ErrorState, Loading, PageHeading, Severity, Status } from './ui';
import { CheckoutLab } from './checkout-lab';
import { IncidentTable } from './incidents';
import { activeStatuses, relativeTime } from '@/lib/format';
import type { Incident } from '@/lib/api/schema';
function ActivityChart({ incidents, hours, now }: { incidents: Incident[]; hours: number; now: number }) {
  const bins = Array.from({ length: 24 }, (_, index) => {
    const from = now - hours * 3600000 + (index * hours * 3600000) / 24;
    return incidents.filter(
      (i) => +new Date(i.observed_at) >= from && +new Date(i.observed_at) < from + (hours * 3600000) / 24,
    ).length;
  });
  const max = Math.max(2, ...bins);
  const points = bins.map((n, i) => `${32 + i * 30.3},${132 - (n / max) * 100}`).join(' ');
  const area = `32,145 ${points} 729,145`;
  return (
    <div className="activity-chart">
      <div className="chart-axis">
        <span>{max}</span>
        <span>{Math.round(max / 2)}</span>
        <span>0</span>
      </div>
      <svg
        viewBox="0 0 760 170"
        preserveAspectRatio="none"
        role="img"
        aria-label={`Incident detections over the last ${hours} hours; ${incidents.length} total`}
      >
        <defs>
          <linearGradient id="chart-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity=".23" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[32, 82, 132].map((y) => (
          <line key={y} x1="30" y1={y} x2="735" y2={y} stroke="var(--line)" strokeDasharray="3 5" />
        ))}
        <polygon points={area} fill="url(#chart-fill)" />
        <polyline
          points={points}
          fill="none"
          stroke="var(--accent)"
          strokeWidth="2"
          vectorEffect="non-scaling-stroke"
        />
        {bins.map((n, i) =>
          n > 0 ? (
            <circle key={i} cx={32 + i * 30.3} cy={132 - (n / max) * 100} r="3.5" fill="var(--accent)">
              <title>
                {n} incidents in interval {i + 1}
              </title>
            </circle>
          ) : null,
        )}
      </svg>
      <div className="chart-times">
        <span>{hours === 24 ? '24 hours ago' : '7 days ago'}</span>
        <span>{hours === 24 ? '18h' : '5d'}</span>
        <span>{hours === 24 ? '12h' : '3d'}</span>
        <span>{hours === 24 ? '6h' : '1d'}</span>
        <span>Now</span>
      </div>
    </div>
  );
}
export function Overview() {
  const { api, environment, config } = useApp();
  const [hours, setHours] = useState(24);
  const query = useQuery({ queryKey: ['incidents'], queryFn: ({ signal }) => api.listIncidents(signal) });
  if (query.isPending) return <Loading />;
  if (query.error) return <ErrorState error={query.error} retry={() => query.refetch()} />;
  const all = query.data.filter((i) => environment === 'all' || i.environment === environment);
  const rows = all.filter((i) => query.dataUpdatedAt - +new Date(i.observed_at) < hours * 3600000);
  const open = all.filter((i) => i.status !== 'resolved');
  const investigating = all.filter((i) => activeStatuses.includes(i.status));
  const reviews = all.filter((i) => i.status === 'awaiting_review');
  const resolved = all.filter((i) => i.status === 'resolved');
  const featured = reviews[0] ?? open[0];
  const metrics = [
    {
      label: 'Open incidents',
      value: open.length,
      icon: Activity,
      caption: `${open.filter((i) => i.severity === 'critical').length} critical`,
      tone: 'metric-open',
    },
    {
      label: 'Investigations running',
      value: investigating.length,
      icon: FlaskConical,
      caption: 'Currently active',
      tone: 'metric-active',
    },
    {
      label: 'Ready for review',
      value: reviews.length,
      icon: ShieldCheck,
      caption: 'Awaiting your decision',
      tone: 'metric-review',
    },
    {
      label: 'Resolved incidents',
      value: resolved.length,
      icon: CheckCheck,
      caption: 'Across incident history',
      tone: 'metric-resolved',
    },
  ];
  return (
    <>
      <PageHeading
        eyebrow="( 02 )   Workspace"
        title="Incident overview"
        description="Track failures, investigations and patch reviews."
        actions={
          <>
            <label className="button select-button">
              <Clock3 size={15} />
              <select
                aria-label="Activity window"
                value={hours}
                onChange={(e) => setHours(Number(e.target.value))}
              >
                <option value={24}>Last 24 hours</option>
                <option value={168}>Last 7 days</option>
              </select>
            </label>
            <Link href="/incidents" className="button primary">
              View incidents <ArrowUpRight size={15} />
            </Link>
          </>
        }
      />
      {config.mode === 'http' && <CheckoutLab />}
      <div className="metrics-grid">
        {metrics.map((m) => (
          <div className={`metric-card ${m.tone}`} key={m.label}>
            <div className="metric-label">
              {m.label}
              <m.icon size={17} />
            </div>
            <div className="metric-number">{m.value.toString().padStart(2, '0')}</div>
            <div className="metric-caption">
              <span className="tiny-dot" />
              {m.caption}
            </div>
          </div>
        ))}
      </div>
      <div className="overview-grid">
        <section className="panel activity-panel">
          <div className="panel-header">
            <div>
              <h2>
                Incident activity{' '}
                <span className="subtle-tag">
                  {rows.length} {rows.length === 1 ? 'signal' : 'signals'}
                </span>
              </h2>
              <p>New detections across your selected environment</p>
            </div>
            <span className="chart-legend">
              <span />
              Detections
            </span>
          </div>
          <ActivityChart incidents={rows} hours={hours} now={query.dataUpdatedAt} />
          <div className="chart-bottom">
            <span>
              <Radio size={13} />{' '}
              {config.mode === 'demo'
                ? 'Illustrative incident history'
                : 'Computed from API incident timestamps'}
            </span>
            <span>Window: {hours === 24 ? '24 hours' : '7 days'}</span>
          </div>
        </section>
        <section className="panel focus-panel">
          <div className="focus-label">
            <Sparkles size={15} /> NEXT UP <span className="live-dot" />
          </div>
          {featured ? (
            <>
              <div className="focus-id">
                {featured.display_id}
                <Severity value={featured.severity} />
              </div>
              <h2>{featured.summary}</h2>
              <p>
                {featured.status === 'awaiting_review'
                  ? 'The investigation is ready. Review the evidence and proposed change.'
                  : 'An incident needs attention. Open its timeline to see the next step.'}
              </p>
              <div className="focus-meta">
                <GitCommitHorizontal size={15} /> {featured.repository.commit_sha.slice(0, 7)}
                <span>·</span>
                {featured.service}
              </div>
              <Link href={`/incidents/${featured.id}`} className="focus-link">
                {featured.status === 'awaiting_review' ? 'Review investigation' : 'Open incident'}
                <ArrowRight size={18} />
              </Link>
            </>
          ) : (
            <Empty title="Nothing waiting on you" description="New incidents will appear here." />
          )}
        </section>
      </div>
      <section className="panel recent-incidents">
        <div className="panel-header">
          <div>
            <h2>
              Recent incidents <span className="subtle-tag">{rows.length}</span>
            </h2>
            <p>Detected within the selected time window.</p>
          </div>
          <Link className="text-link" href="/incidents">
            View all incidents <ChevronRight size={15} />
          </Link>
        </div>
        {rows.length ? (
          <IncidentTable incidents={rows.slice(0, 5)} compact />
        ) : (
          <Empty title="A quiet window" description="No incidents in the selected time window." />
        )}
      </section>
      <div className="bottom-grid">
        <section className="panel service-panel">
          <div className="panel-header">
            <h2>Service signals</h2>
            <Link href="/services" className="text-link">
              Explore <ArrowUpRight size={14} />
            </Link>
          </div>
          {['order', 'payment', 'user'].map((service) => {
            const count = open.filter((i) => i.service === service).length;
            return (
              <Link className="service-row" href="/services" key={service}>
                <span className={`service-icon ${service}`}>
                  <CircleDot size={17} />
                </span>
                <div>
                  <strong>{service}-service</strong>
                  <span>{all.filter((i) => i.service === service).length} incidents in history</span>
                </div>
                <span className={`service-condition ${count ? 'attention' : 'clear'}`}>
                  {count ? `${count} open` : 'No open incidents'}
                </span>
                <ChevronRight size={14} />
              </Link>
            );
          })}
        </section>
        <section className="panel timeline-panel">
          <div className="panel-header">
            <h2>Latest activity</h2>
            <span className="quiet-label">Incident updates</span>
          </div>
          {!all.length && (
            <Empty title="No activity yet" description="New investigations and reviews will appear here." />
          )}
          {[...all]
            .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at))
            .slice(0, 3)
            .map((i, n) => (
              <Link className="movement" key={i.id} href={`/incidents/${i.id}`}>
                <span className={`movement-dot dot-${n}`}>
                  {n === 0 ? (
                    <ShieldCheck size={14} />
                  ) : n === 1 ? (
                    <FlaskConical size={14} />
                  ) : (
                    <ArrowDownRight size={14} />
                  )}
                </span>
                <div>
                  <div>
                    <strong>{i.display_id}</strong>
                    <Status status={i.status} />
                  </div>
                  <p>{i.summary}</p>
                </div>
                <time>{relativeTime(i.updated_at)}</time>
              </Link>
            ))}
        </section>
      </div>
    </>
  );
}
