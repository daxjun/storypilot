"use client";
import { useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/services/api";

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
    active.current=true;setLoading(true);setError("");
    try{
      const data=await apiFetch<Result>("/api/editorial/live/episode",{method:"POST",headers,body:JSON.stringify({episode_id:selected})});
      setResult(data);
      if(data.failed?.length)setError("Some evaluations failed. Saved results are retained; check usage before retrying.");
      onUpdated?.();
    }catch(e){setError(String(e));}finally{active.current=false;setLoading(false);}
  }
  return <Card><CardHeader><CardTitle>Gemini editorial evaluation</CardTitle></CardHeader><CardContent className="flex flex-col gap-3">
    <p className="text-sm text-muted-foreground">Owner-only. Top 10 shortlisted candidates per episode, up to 5 per Gemini request. Saved evaluations are reused.</p>
    <label className="text-sm">Owner token<input type="password" autoComplete="off" className="mt-1 block w-full rounded border bg-background p-2" value={token} onChange={e=>setToken(e.target.value)}/></label>
    <Button variant="outline" disabled={!token||loading} onClick={load}>Load episodes</Button>
    {episodes.length>0&&<><label className="text-sm">Episode<select disabled={loading} className="mt-1 block w-full rounded border bg-background p-2" value={selected} onChange={e=>choose(e.target.value)}>{episodes.map(ep=><option key={ep.episode_id} value={ep.episode_id}>{ep.episode_id} — {ep.candidate_ids.length} candidates</option>)}</select></label>
    <Button disabled={!selected||!token||loading||!!result&&result.completed===result.total} onClick={run}>{loading?"Loading / evaluating…":result&&result.completed===result.total?"All evaluated":"Evaluate missing candidates (max 10)"}</Button></>}
    {error&&<p role="alert" className="text-sm text-destructive">{error}</p>}
    {result&&<div className="space-y-3 text-sm"><p className="font-semibold">{result.completed}/{result.total} evaluated{result.new!==undefined?" · "+result.new+" newly saved":""}</p>{result.results.map(r=><div key={r.candidate_id ?? r.candidate?.candidate_id ?? JSON.stringify(r)} className="rounded border p-3"><p className="font-semibold">{r.candidate_id ?? r.candidate?.candidate_id ?? "Unknown candidate"} · Score: {r.final_editorial_score}</p><p>Hook: {r.evaluation.hook}</p><p>Cliffhanger: {r.evaluation.cliffhanger}</p><p>Why it works: {r.evaluation.why_it_works}</p></div>)}</div>}
  </CardContent></Card>;
}
