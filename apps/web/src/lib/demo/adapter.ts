import { z } from 'zod';
import { ApiError, canApprove, type FaultLensApi } from '../api/client';
import { incidentSchema, reportSchema, runSchema, reviewInputSchema, type Incident, type ReviewResult } from '../api/schema';
import { makeReport, seedIncidents, seedRun } from './fixtures';
const storageKey='faultlens:demo:v1';
const snapshotSchema=z.object({incidents:z.array(incidentSchema),runs:z.record(z.string(),runSchema),reports:z.record(z.string(),reportSchema),started:z.record(z.string(),z.number())});
type Snapshot=z.infer<typeof snapshotSchema>;
function seed():Snapshot{const incidents=seedIncidents();return {incidents,runs:Object.fromEntries(incidents.filter(i=>i.latest_run_id).map(i=>[i.latest_run_id!,seedRun(i)])),reports:Object.fromEntries(incidents.filter(i=>i.latest_run_id&&!['investigating','detected'].includes(i.status)).map(i=>[i.latest_run_id!,makeReport(i)])),started:{'run-1023':Date.now()-3000}};}
export function createDemoApi(storage?:Pick<Storage,'getItem'|'setItem'>):FaultLensApi & {reset():void}{
  let state=seed();try{const raw=storage?.getItem(storageKey);if(raw){const parsed=snapshotSchema.safeParse(JSON.parse(raw));if(parsed.success)state=parsed.data;}}catch{/* Restricted storage is optional. */}
  const results=new Map<string,unknown>();
  const save=()=>{try{storage?.setItem(storageKey,JSON.stringify(state));}catch{/* Session still works in memory. */}};
  const copy=<T,>(data:T):T=>structuredClone(data);
  const incident=(id:string):Incident=>{const i=state.incidents.find(i=>i.id===id);if(!i)throw new ApiError('Incident not found.',404);return i;};
  function tick(){for(const [id,start] of Object.entries(state.started)){
    const run=state.runs[id];if(!run)continue;const item=incident(run.incident_id);const stage=Math.floor((Date.now()-start)/2500);
    if(stage>=5){const report=makeReport(item,id);state.reports[id]=report;run.status=report.verdict==='verified_for_fixture'?'awaiting_review':'needs_review';item.status=run.status;run.current_step='review';delete state.started[id];}
    else{run.status=stage<2?'investigating':stage===2?'reproducing':'verifying';item.status=run.status;run.current_step=run.steps[stage].id;}
    run.steps=run.steps.map((step,index)=>({...step,status:index<Math.min(stage,5)?'complete':index===Math.min(stage,5)?(run.status==='needs_review'?'failed':'running'):'pending'}));
    item.updated_at=new Date().toISOString();run.updated_at=item.updated_at;
  }save();}
  const delay=async(signal?:AbortSignal)=>{await new Promise<void>((resolve,reject)=>{if(signal?.aborted){reject(signal.reason);return;}const onAbort=()=>{clearTimeout(timer);reject(signal?.reason);};const timer=setTimeout(()=>{signal?.removeEventListener('abort',onAbort);resolve();},180);signal?.addEventListener('abort',onAbort,{once:true});});};
  return {
    async listIncidents(signal){await delay(signal);tick();return copy(state.incidents);},
    async getIncident(id,signal){await delay(signal);tick();return copy(incident(id));},
    async getInvestigation(id,signal){await delay(signal);tick();if(!state.runs[id])throw new ApiError('Investigation not found.',404);return copy(state.runs[id]);},
    async getReport(id,signal){await delay(signal);tick();if(!state.reports[id])throw new ApiError('The investigation has not produced a report yet.',404);return copy(state.reports[id]);},
    async startInvestigation(id,revision,key){await delay();if(results.has(key))return copy(results.get(key) as {id:string});const item=incident(id);if(item.repository.commit_sha!==revision)throw new ApiError('Repository revision changed.',409);if(item.latest_run_id&&state.started[item.latest_run_id])return {id:item.latest_run_id};
      const runId=`run-${crypto.randomUUID()}`;item.latest_run_id=runId;item.status='investigating';state.runs[runId]=seedRun(item);state.started[runId]=Date.now();save();const result={id:runId};results.set(key,result);return result;},
    async reviewPatch(id,input,key){await delay();if(results.has(key))return copy(results.get(key) as ReviewResult);const valid=reviewInputSchema.parse(input);const report=Object.values(state.reports).find(r=>r.patch?.id===id);if(!report)throw new ApiError('Patch not found.',404);if(report.patch!.diff_digest!==valid.diff_digest||report.review.decision!=='pending')throw new ApiError('The review is stale. Refresh the report.',409);if(valid.decision==='approve'&&!canApprove(report))throw new ApiError('Verification gates are incomplete.',409);
      const result:ReviewResult={decision:valid.decision,created_at:new Date().toISOString()};report.review={...result,comment:valid.comment};const run=state.runs[report.run_id];if(run){run.status=valid.decision==='approve'?'resolved':'needs_review';incident(run.incident_id).status=run.status;}save();results.set(key,result);return result;},
    reset(){state=seed();results.clear();save();},
  };
}
