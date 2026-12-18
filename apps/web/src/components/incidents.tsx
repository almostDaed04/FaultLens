'use client';
import Link from 'next/link';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, ArrowDown, ArrowRight, Clock3, Filter, Search, SlidersHorizontal } from 'lucide-react';
import { useApp } from './providers';
import { Empty, ErrorState, Loading, PageHeading, Severity, Status } from './ui';
import { relativeTime, statusLabels, timestamp } from '@/lib/format';
import type { Incident } from '@/lib/api/schema';
export function IncidentTable({ incidents, compact = false }: { incidents: Incident[]; compact?: boolean }) {
  return (
    <div className="table-scroll">
      <table className="incident-table">
        <thead>
          <tr>
            <th>Incident</th>
            <th>Severity</th>
            <th>Status</th>
            <th>Service</th>
            {!compact && <th>Occurrences</th>}
            <th>
              Detected <ArrowDown size={11} />
            </th>
            <th>
              <span className="sr-only">Open incident</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {incidents.map((i) => (
            <tr key={i.id}>
              <td>
                <Link className="incident-title" href={`/incidents/${i.id}`}>
                  <span className={`incident-indicator ${i.severity}`}>
                    <Activity size={16} />
                  </span>
                  <span>
                    <strong>{i.summary}</strong>
                    <small>
                      <span>{i.display_id}</span>
                      <span className="tiny-separator">·</span>
                      {i.environment}
                    </small>
                  </span>
                </Link>
              </td>
              <td>
                <Severity value={i.severity} />
              </td>
              <td>
                <Status status={i.status} />
              </td>
              <td>
                <span className="service-label">
                  <span className={`service-dot ${i.service}`} />
                  {i.service}
                </span>
              </td>
              {!compact && <td className="mono muted">{i.occurrences}</td>}
              <td className="time-cell">
                <time dateTime={i.observed_at} title={timestamp(i.observed_at)}>
                  {relativeTime(i.observed_at)}
                </time>
              </td>
              <td>
                <Link className="row-arrow" href={`/incidents/${i.id}`} aria-label={`Open ${i.display_id}`}>
                  <ArrowRight size={17} />
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function IncidentsPage() {
  const { api, environment } = useApp();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('all');
  const [severity, setSeverity] = useState('all');
  const [sort, setSort] = useState('newest');
  const query = useQuery({ queryKey: ['incidents'], queryFn: ({ signal }) => api.listIncidents(signal) });
  const rows = (query.data ?? [])
    .filter(
      (i) =>
        (environment === 'all' || i.environment === environment) &&
        (status === 'all' || i.status === status) &&
        (severity === 'all' || i.severity === severity) &&
        `${i.summary} ${i.display_id} ${i.service}`.toLowerCase().includes(search.toLowerCase()),
    )
    .sort((a, b) =>
      sort === 'severity'
        ? ['critical', 'high', 'medium', 'low'].indexOf(a.severity) -
          ['critical', 'high', 'medium', 'low'].indexOf(b.severity)
        : +new Date(b.observed_at) - +new Date(a.observed_at),
    );
  return (
    <>
      <PageHeading
        eyebrow="( 03 )   Incident history"
        title="Incidents"
        description="Find a failure by service, status or severity."
        actions={
          <span className="quiet-label">
            <Clock3 size={14} /> Updated automatically
          </span>
        }
      />
      <div className="panel">
        <div className="filter-bar">
          <label className="search-field">
            <Search size={16} />
            <input
              aria-label="Filter incidents"
              placeholder="Search by title, ID, or service…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <div className="filter-controls">
            <label className="select-wrap">
              <Filter size={14} />
              <select aria-label="Status filter" value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="all">All statuses</option>
                {Object.entries(statusLabels).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="select-wrap">
              <SlidersHorizontal size={14} />
              <select
                aria-label="Severity filter"
                value={severity}
                onChange={(e) => setSeverity(e.target.value)}
              >
                <option value="all">All severities</option>
                {['critical', 'high', 'medium', 'low'].map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
            <select
              className="plain-select"
              aria-label="Sort incidents"
              value={sort}
              onChange={(e) => setSort(e.target.value)}
            >
              <option value="newest">Newest first</option>
              <option value="severity">Severity first</option>
            </select>
          </div>
        </div>
        {query.isPending ? (
          <Loading />
        ) : query.error ? (
          <ErrorState error={query.error} retry={() => query.refetch()} />
        ) : rows.length ? (
          <IncidentTable incidents={rows} />
        ) : (
          <Empty
            title="No incidents match these filters"
            description="Try another search or clear your filters."
            action={
              <button
                className="button"
                onClick={() => {
                  setSearch('');
                  setStatus('all');
                  setSeverity('all');
                }}
              >
                Clear filters
              </button>
            }
          />
        )}
        <div className="table-footer">
          <span>
            {rows.length} {rows.length === 1 ? 'incident' : 'incidents'} in this view
          </span>
          <span>{environment === 'all' ? 'All environments' : environment}</span>
        </div>
      </div>
    </>
  );
}
