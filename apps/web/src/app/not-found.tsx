import Link from 'next/link';
export default function NotFound(){return <div className="empty-state"><span className="eyebrow">404 / SIGNAL NOT FOUND</span><h1>This page is off the trace.</h1><p>Return to the workspace to find your incident.</p><Link className="button primary" href="/">Back to overview</Link></div>;}
