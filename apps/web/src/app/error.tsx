'use client';
export default function ErrorPage({reset}:{reset:()=>void}){return <div className="empty-state" role="alert"><h1>Something interrupted this view.</h1><p>Your backend data has not been changed. Try loading the view again.</p><button className="button" onClick={reset}>Reload view</button></div>;}
