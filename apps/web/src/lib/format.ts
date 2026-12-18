import type { IncidentStatus } from './api/schema';
export const statusLabels:Record<IncidentStatus,string>={detected:'Detected',investigating:'Investigating',reproducing:'Reproducing',verifying:'Verifying',awaiting_review:'Awaiting review',resolved:'Resolved',needs_review:'Needs review'};
export const activeStatuses=['investigating','reproducing','verifying'];
export function relativeTime(date:string){const minutes=Math.max(0,Math.floor((Date.now()-new Date(date).getTime())/60000));return minutes<1?'Just now':minutes<60?`${minutes}m ago`:minutes<1440?`${Math.floor(minutes/60)}h ago`:`${Math.floor(minutes/1440)}d ago`;}
export function timestamp(date:string){return new Intl.DateTimeFormat('en',{dateStyle:'medium',timeStyle:'short'}).format(new Date(date));}
export function shortSha(sha:string){return sha.slice(0,7);}
export function downloadText(name:string,text:string,type='text/plain'){
  const url=URL.createObjectURL(new Blob([text],{type}));const anchor=document.createElement('a');anchor.href=url;anchor.download=name;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
