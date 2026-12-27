"use client";
import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/services/api";

type Candidate = {candidate_id:string; status:string};
type Result = {cached:boolean; evaluation:{final_editorial_score:number; evaluation:{hook:string; cliffhanger:string}}};
export function LiveEditorial() {
  const [candidates,setCandidates]=useState<Candidate[]>([]);
  const [selected,setSelected]=useState("");
  const [token,setToken]=useState("");
  const [result,setResult]=useState<Result|null>(null);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  async function load(){
    setError("");
    try {
      const rows=await apiFetch<Candidate[]>("/api/candidates");
      const eligible=rows.filter(x=>x.status==="shortlisted"||x.status==="failed");
      setCandidates(eligible);
      setSelected(eligible[0]?.candidate_id??"");
      if(!eligible.length)setError("No pending or failed shortlisted candidates.");
    } catch(e){setError(String(e));}
  }
  async function run(){
    setLoading(true);setError("");setResult(null);
    try {
      const response=await apiFetch<Result>("/api/editorial/live/"+encodeURIComponent(selected),{method:"POST",headers:{"X-Storypilot-Token":token}});
      setResult(response);
    }catch(e){setError(String(e));}finally{setLoading(false);}
  }
  return <Card><CardHeader><CardTitle>Gemini editorial evaluation</CardTitle></CardHeader><CardContent className="flex flex-col gap-3">
    <p className="text-sm text-muted-foreground">Owner-only. Evaluates one shortlisted candidate and saves the result separately from the original batch. Existing saved results are reused.</p>
    <Button variant="outline" onClick={load}>Load candidates</Button>
    {candidates.length>0&&<><label className="text-sm">Candidate<select className="mt-1 block w-full rounded border bg-background p-2" value={selected} onChange={e=>{setSelected(e.target.value);setResult(null);}}>{candidates.map(c=><option key={c.candidate_id} value={c.candidate_id}>{c.candidate_id} — {c.status}</option>)}</select></label>
    <label className="text-sm">Owner token<input type="password" autoComplete="off" className="mt-1 block w-full rounded border bg-background p-2" value={token} onChange={e=>setToken(e.target.value)}/></label>
    <Button disabled={!selected||!token||loading} onClick={run}>{loading?"Evaluating…":"Evaluate one candidate"}</Button></>}
    {error&&<p role="alert" className="text-sm text-destructive">{error}</p>}
    {result&&<div className="space-y-2 text-sm"><p className="font-semibold">{result.cached?"Existing result":"New result saved"} · Score: {result.evaluation.final_editorial_score}</p><p>Hook: {result.evaluation.evaluation.hook}</p><p>Cliffhanger: {result.evaluation.evaluation.cliffhanger}</p></div>}
  </CardContent></Card>;
}
