'use client';
import Link from 'next/link';
import { useEffect, useId, useRef, type ReactNode } from 'react';
import { AlertTriangle, ArrowUpRight, Check, Circle, LoaderCircle, X } from 'lucide-react';
import { ApiError } from '@/lib/api/client';
import type { IncidentStatus } from '@/lib/api/schema';
import { statusLabels } from '@/lib/format';
export function Status({status}:{status:IncidentStatus}){return <span className={`status status-${status}`}><span className="status-dot"/>{statusLabels[status]}</span>;}
export function Severity({value}:{value:string}){return <span className={`severity severity-${value}`}><span className="severity-bars"><i/><i/><i/></span>{value}</span>;}
export function PageHeading({eyebrow,title,description,actions}:{eyebrow:string;title:string;description:string;actions?:ReactNode}){return <div className="page-heading"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{description}</p></div><div className="heading-actions">{actions}</div></div>;}
export function Loading(){return <div className="loading" aria-live="polite"><LoaderCircle className="spin" size={22}/> Loading workspace data…</div>;}
export function ErrorState({error,retry}:{error:Error;retry:()=>void}){const needsAuth=error instanceof ApiError&&error.status===401;return <div className="empty-state error-state" role="alert"><AlertTriangle/><h2>We couldn’t load this view</h2><p>{error.message}</p><div className="modal-actions">{needsAuth&&<Link className="button primary" href="/settings">Sign in on Connections <ArrowUpRight size={15}/></Link>}<button className="button" onClick={retry}>Try again <ArrowUpRight size={15}/></button></div></div>;}
export function Empty({title,description,action}:{title:string;description:string;action?:ReactNode}){return <div className="empty-state"><Circle size={28}/><h2>{title}</h2><p>{description}</p>{action}</div>;}
export function Modal({open,onClose,title,children}:{open:boolean;onClose:()=>void;title:string;children:ReactNode}){
 const ref=useRef<HTMLDialogElement>(null);const id=useId();
 useEffect(()=>{if(open&&!ref.current?.open)ref.current?.showModal();if(!open&&ref.current?.open)ref.current?.close();},[open]);
 return <dialog ref={ref} className="modal" aria-labelledby={id} onCancel={onClose} onClose={onClose} onClick={e=>{if(e.target===ref.current)onClose();}}><div className="modal-inner"><div className="modal-title"><h2 id={id}>{title}</h2><button className="icon-button" aria-label="Close dialog" onClick={onClose}><X size={20}/></button></div>{children}</div></dialog>;
}
export function CheckItem({children}:{children:ReactNode}){return <span className="check-item"><Check size={15}/>{children}</span>;}
