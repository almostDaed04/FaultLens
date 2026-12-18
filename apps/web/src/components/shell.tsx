'use client';

import Link from 'next/link';
import { useRouter, usePathname } from 'next/navigation';
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, ArrowUpRight, Search, Menu, X, ChevronDown, Globe2, Bell } from 'lucide-react';
import { useApp } from './providers';
import { Intro } from './intro';
import { Modal, Severity, Status } from './ui';

const nav = [
  { href: '/#workspace', label: 'Workspace' },
  { href: '/incidents', label: 'Incidents' },
  { href: '/investigations', label: 'Investigations' },
  { href: '/services', label: 'Services' },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const { api, config, environment, setEnvironment } = useApp();
  const [mobile, setMobile] = useState(false);
  const [dialog, setDialog] = useState<'search' | 'alerts' | null>(null);
  const [search, setSearch] = useState('');
  const demo = config.mode === 'demo';
  const query = useQuery({
    queryKey: ['incidents'],
    queryFn: ({ signal }) => api.listIncidents(signal),
    refetchInterval: demo ? 3000 : 5000,
  });
  useEffect(() => {
    function listener(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setDialog((current) => (current === 'search' ? null : 'search'));
      }
      if (e.key === 'Escape') setMobile(false);
    }
    document.addEventListener('keydown', listener);
    return () => document.removeEventListener('keydown', listener);
  }, []);
  const incidents = (query.data ?? []).filter((i) => environment === 'all' || i.environment === environment);
  const attention = incidents.filter((i) =>
    ['detected', 'awaiting_review', 'needs_review'].includes(i.status),
  );
  const results =
    dialog === 'alerts'
      ? attention
      : incidents
          .filter((i) =>
            `${i.display_id} ${i.summary} ${i.service}`.toLowerCase().includes(search.toLowerCase()),
          )
          .slice(0, 8);
  const close = () => setMobile(false);
  return (
    <>
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <header className="masthead">
        <Link className="brand" href="/" aria-label="FaultLens home" onClick={close}>
          <span className="brand-mark" />
          <span>
            Fault<b>Lens</b>
            <small>Failure to verified fix</small>
          </span>
        </Link>
        <nav className={mobile ? 'navigation open' : 'navigation'} aria-label="Main navigation" id="nav">
          <div>
            {nav.map((n) => (
              <Link
                href={n.href}
                key={n.href}
                onClick={close}
                aria-current={
                  path === n.href || (n.href === '/incidents' && path.startsWith('/incidents/'))
                    ? 'page'
                    : undefined
                }
              >
                {n.label}
              </Link>
            ))}
          </div>
          <div>
            <a
              href="https://github.com/arpitkjaiswal/FaultLens/tree/main/docs"
              target="_blank"
              rel="noreferrer"
              onClick={close}
            >
              Docs
            </a>
            <Link href="/settings" onClick={close} aria-current={path === '/settings' ? 'page' : undefined}>
              Connections
            </Link>
          </div>
        </nav>
        <button
          className="icon-button mobile-menu"
          aria-controls="nav"
          aria-expanded={mobile}
          aria-label={mobile ? 'Close navigation' : 'Open navigation'}
          onClick={() => setMobile(!mobile)}
        >
          {mobile ? <X /> : <Menu />}
        </button>
      </header>
      {mobile && <button className="nav-backdrop" aria-label="Dismiss menu" onClick={close} />}
      <main id="main">
        {path === '/' && <Intro />}
        <div className="workspace-content" id="workspace" tabIndex={-1}>
          <div className="tools">
            <Link className="connection" href="/settings">
              <i className={demo || query.error || query.isPending ? 'attention' : ''} />
              {demo
                ? 'Demo · simulated data'
                : query.error
                  ? 'API offline'
                  : query.isPending
                    ? 'Connecting'
                    : 'API connected'}
            </Link>
            <label className="environment-select">
              <Globe2 size={14} />
              <select
                aria-label="Environment"
                value={environment}
                onChange={(e) => setEnvironment(e.target.value)}
              >
                <option value="all">All environments</option>
                <option value="lab">Checkout lab</option>
                <option value="production">Production</option>
                <option value="staging">Staging</option>
                <option value="ci">CI</option>
              </select>
              <ChevronDown size={13} />
            </label>
            <button
              className="search-trigger"
              aria-label="Search workspace"
              onClick={() => setDialog('search')}
            >
              <Search size={15} />
              <span>Search incidents</span>
              <kbd>⌘ K</kbd>
            </button>
            <button
              className="icon-button alerts"
              aria-label="Incidents needing attention"
              onClick={() => setDialog('alerts')}
            >
              <Bell size={17} />
              {attention.length > 0 && <i />}
            </button>
          </div>
          {children}
        </div>
      </main>
      <footer className="site-foot">
        <Link href="/">
          Fault<b>Lens</b>
        </Link>
        <span>Incident investigation workspace</span>
        <a href="https://github.com/arpitkjaiswal/FaultLens" target="_blank" rel="noreferrer">
          GitHub <ArrowUpRight size={14} />
        </a>
      </footer>
      <Modal
        open={dialog !== null}
        onClose={() => setDialog(null)}
        title={dialog === 'alerts' ? 'Needs attention' : 'Search incidents'}
      >
        {dialog === 'search' && (
          <div className="command-input">
            <Search size={18} />
            <input
              autoFocus
              aria-label="Search incidents"
              placeholder="Search by title, ID or service"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        )}
        <div className="search-results">
          {results.map((i) => (
            <button
              key={i.id}
              onClick={() => {
                setDialog(null);
                router.push('/incidents/' + encodeURIComponent(i.id));
              }}
            >
              <Activity size={17} />
              <div>
                <strong>{i.summary}</strong>
                <small>
                  {i.display_id} · {i.service}
                </small>
              </div>
              {dialog === 'alerts' ? <Status status={i.status} /> : <Severity value={i.severity} />}
            </button>
          ))}
          {!results.length && (
            <p className="muted">
              {dialog === 'alerts' ? 'No incidents need attention.' : 'No matching incidents.'}
            </p>
          )}
        </div>
      </Modal>
    </>
  );
}
