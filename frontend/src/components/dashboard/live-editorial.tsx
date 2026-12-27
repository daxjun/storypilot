"use client";
import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/services/api";

type Activity = {episode_id:string;stage:string;updated_at:string|null;batch?:number;batch_total?:number;completed?:number;total?:number;error?:string;candidate_errors?:Record<string,string>};
type Episode = { episode_id: string; candidate_ids: string[] };
type RecordResult = { candidate_id?: string; candidate?: { candidate_id?: string }; final_editorial_score: number; evaluation: { hook: string; cliffhanger: string; why_it_works: string } };
type Result = { total: number; completed: number; new?: number; failed?: string[]; results: RecordResult[] };
export function LiveEditorial({ onUpdated }: { onUpdated?: () => void }) {
  const [episodes,setEpisodes]=useState<Episode[]>([]);
  const [selected,setSelected]=useState("");
  const [token,setToken]=useState("");
  const [result,setResult]=useState<Result|null>(null);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  const active=useRef(false);
  const stopBulk=useRef(false);
  const [watch,setWatch]=useState("");
  const [activity,setActivity]=useState<Activity|null>(null);
  const [pollError,setPollError]=useState("");
  useEffect(()=>{
    if(!watch||!token)return;
    let alive=true;
    async function poll(){try{const data=await apiFetch<Activity>("/api/editorial/live/activity/"+encodeURIComponent(watch),{headers:{"X-Storypilot-Token":token},cache:"no-store",signal:AbortSignal.timeout(8000)});if(alive){setActivity(data);setPollError("");}}catch(e){if(alive)setPollError(String(e));}}
    void poll(); const timer=setInterval(poll,3000);
    return ()=>{alive=false;clearInterval(timer);};
  },[watch,token]);
  const [bulk,setBulk]=useState<{completed:number;total:number;episode:string;newCount:number;running:boolean}|null>(null);
  const headers={"X-Storypilot-Token":token,"Content-Type":"application/json"};
  async function load() {
    if(active.current)return;
    active.current=true; setLoading(true); setError("");
    try {
      const rows=await apiFetch<Episode[]>("/api/editorial/live/episodes",{headers});
      setEpisodes(rows);
      const first=rows[0]?.episode_id??"";
      setSelected(first);
      if(first) setResult(await apiFetch<Result>("/api/editorial/live/episode/"+encodeURIComponent(first),{headers}));
    } catch(e){setError(String(e));} finally{active.current=false;setLoading(false);}
  }
  async function choose(id:string) {
    setSelected(id);setResult(null);setError("");
    if(!id)return;
    setLoading(true);
    try{setResult(await apiFetch<Result>("/api/editorial/live/episode/"+encodeURIComponent(id),{headers}));}
    catch(e){setError(String(e));}finally{setLoading(false);}
  }
  async function run() {
    if(active.current||!selected)return;
    active.current=true;setLoading(true);setError(""); setActivity(null); setWatch(selected);
    try{
      const data=await apiFetch<Result>("/api/editorial/live/episode",{method:"POST",headers,body:JSON.stringify({episode_id:selected})});
      setResult(data);
      if(data.failed?.length)setError("Some evaluations failed. Saved results are retained; check usage before retrying.");
      onUpdated?.();
    }catch(e){setError(String(e));}finally{active.current=false;setLoading(false);}
  }
  async function runAll() {
    if(active.current || !episodes.length || !token)return;
    active.current=true; stopBulk.current=false; setLoading(true); setError("");
    let completed=0, total=episodes.reduce((sum,ep)=>sum+ep.candidate_ids.length,0), newCount=0, current="";
    const incomplete:string[]=[];
    setWatch(""); setActivity(null);
    try {
      // Check and process each episode before moving on; no full preflight.
      total=episodes.reduce((sum,ep)=>sum+ep.candidate_ids.length,0);
      for(const ep of episodes){
        if(stopBulk.current) break;
        current=ep.episode_id;
        setWatch(""); setActivity(null);
        setBulk({completed,total,episode:"Checking "+current+" (read-only)",newCount,running:true});
        const initial=await apiFetch<Result>("/api/editorial/live/episode/"+encodeURIComponent(current),{headers,signal:AbortSignal.timeout(30000)});
        if(stopBulk.current) break;
        completed+=initial.completed;
        setBulk({completed,total,episode:current+(initial.completed===initial.total?" — already saved":" — starting backend evaluation"),newCount,running:true});
        if(initial.completed===initial.total) continue;
        setWatch(current);
        const data=await apiFetch<Result>("/api/editorial/live/episode",{method:"POST",headers,body:JSON.stringify({episode_id:current}),signal:AbortSignal.timeout(110000)});
        completed+=data.completed-initial.completed; newCount+=data.new??0;
        setBulk({completed,total,episode:current+" — response received",newCount,running:true});
        if(selected===current) setResult(data);
        onUpdated?.();
        if(data.failed?.length || data.completed!==data.total){
          incomplete.push(current);
          setBulk({completed,total,episode:current+" incomplete — saved valid results; continuing to next episode",newCount,running:true});
        }
      }
      if(incomplete.length)setError("Incomplete episodes (no automatic retries): "+incomplete.join(", ")+". Saved progress is retained. "+(stopBulk.current?"Paused by user.":"Other episodes were checked; retry missing candidates only after reviewing errors."));
      else if(stopBulk.current)setError("Paused after the current request. Run again to resume; saved candidates are skipped.");
    } catch(e){
      setError("Bulk evaluation paused. "+String(e)+" Check usage and the browser network response before manually resuming; a timed-out request may still be running on the server.");
    } finally {
      setBulk({completed,total,episode:stopBulk.current?"Paused at "+current:incomplete.length?"Queue checked; "+incomplete.length+" incomplete episode(s)":completed===total?"All shortlisted candidates checked":"Stopped at "+(current||"initialization")+"; check saved progress before resuming",newCount,running:false});
      active.current=false; setLoading(false); onUpdated?.();
    }
  }
  return <Card><CardHeader><CardTitle>Gemini editorial evaluation</CardTitle></CardHeader><CardContent className="flex flex-col gap-3">
    <p className="text-sm text-muted-foreground">Owner-only. Top 10 shortlisted candidates per episode, up to 5 per Gemini request. Saved evaluations are reused.</p>
    <label className="text-sm">Owner token<input type="password" autoComplete="off" className="mt-1 block w-full rounded border bg-background p-2" value={token} onChange={e=>setToken(e.target.value)}/></label>
    <Button variant="outline" disabled={!token||loading} onClick={load}>Load episodes</Button>
    {episodes.length>0&&<><div className="space-y-2 rounded border p-3">
      <p className="font-semibold">Evaluate all episodes</p>
      <p className="text-sm text-muted-foreground">Top 10 shortlisted candidates per episode. Checks and evaluates each episode immediately, up to 5 candidates per Gemini request. Existing results are skipped. Incomplete episodes are recorded and the queue continues; no automatic retries. Network or request errors still pause the run. Keep this tab open.</p>
      <Button disabled={!token||loading} onClick={runAll}>Evaluate all missing candidates</Button>
      {bulk?.running&&<Button variant="outline" onClick={()=>{stopBulk.current=true;}}>Pause after current episode</Button>}
      {bulk&&<><progress className="w-full" value={bulk.completed} max={bulk.total||1}/><p className="text-sm">{bulk.completed}/{bulk.total} candidates evaluated · {bulk.newCount} newly saved</p><p className="text-sm">{bulk.episode||"Checking saved results…"}</p></>}
    </div><label className="text-sm">Episode<select disabled={loading} className="mt-1 block w-full rounded border bg-background p-2" value={selected} onChange={e=>choose(e.target.value)}>{episodes.map(ep=><option key={ep.episode_id} value={ep.episode_id}>{ep.episode_id} — {ep.candidate_ids.length} candidates</option>)}</select></label>
    <Button disabled={!selected||!token||loading||!!result&&result.completed===result.total} onClick={run}>{loading?"Loading / evaluating…":result&&result.completed===result.total?"All evaluated":"Evaluate missing candidates (max 10)"}</Button></>}
    {watch&&<div className="space-y-1 rounded border p-3" aria-live="polite">
      <p className="font-semibold">Backend monitor · {watch}</p>
      {activity&&activity.stage!=="unknown"?<><p>{({checking_cache:"Checking saved results",cache_checked:"Cache checked",gemini_request:"Waiting for Gemini response",saving_batch:"Saving evaluated candidates",batch_saved:"Batch saved",completed:"Episode completed",failed:"Backend reported failure"} as Record<string,string>)[activity.stage]??activity.stage}</p>{activity.batch&&<p>Batch {activity.batch} of {activity.batch_total}</p>}{activity.completed!==undefined&&<p>{activity.completed}/{activity.total} saved for this episode</p>}{activity.updated_at&&<p className="text-sm">Last backend update: {new Date(activity.updated_at).toLocaleTimeString()}</p>}{activity.error&&<p role="alert" className="text-destructive">{activity.error}</p>}{activity.candidate_errors&&Object.entries(activity.candidate_errors).map(([id,reason])=><p key={id} className="text-sm text-destructive">{id}: {reason}</p>)}{activity.stage==="gemini_request"&&activity.updated_at&&Date.now()-Date.parse(activity.updated_at)>95000&&<p>Backend stage is older than 95 seconds. This is not proof that Gemini is still running.</p>}</>:<p>No active backend stage reported. The request may not have reached this instance, or processing has not started.</p>}
      {pollError&&<p role="alert">Monitor unavailable: {pollError}</p>}
      <p className="text-xs text-muted-foreground">Polls every 3 seconds. “Waiting for Gemini” confirms the backend entered the request stage, not that Gemini is still processing.</p>
    </div>}
    {error&&<p role="alert" className="text-sm text-destructive">{error}</p>}
    {result&&<div className="space-y-3 text-sm"><p className="font-semibold">{result.completed}/{result.total} evaluated{result.new!==undefined?" · "+result.new+" newly saved":""}</p>{result.results.map(r=><div key={r.candidate_id ?? r.candidate?.candidate_id ?? JSON.stringify(r)} className="rounded border p-3"><p className="font-semibold">{r.candidate_id ?? r.candidate?.candidate_id ?? "Unknown candidate"} · Score: {r.final_editorial_score}</p><p>Hook: {r.evaluation.hook}</p><p>Cliffhanger: {r.evaluation.cliffhanger}</p><p>Why it works: {r.evaluation.why_it_works}</p></div>)}</div>}
  </CardContent></Card>;
}
