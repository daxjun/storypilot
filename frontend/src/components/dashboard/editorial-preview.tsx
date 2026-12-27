"use client";

import { FormEvent, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/services/api";

type Proposal = {
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  boundary_score: number;
  opening_complete_heuristic: boolean;
  ending_complete_heuristic: boolean;
  warnings: string[];
};
type Preview = { proposals: Proposal[]; screenplay_only: boolean };

export function EditorialPreview() {
  const [episode, setEpisode] = useState("ep_001");
  const [target, setTarget] = useState<30 | 60>(30);
  const [mode, setMode] = useState<"strict" | "flexible">("flexible");
  const [data, setData] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setData(null);
    try {
      const result = await apiFetch<Preview>(
        `/api/editorial/preview?episode_id=${encodeURIComponent(episode.trim())}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target_seconds: target, mode, tolerance_seconds: 3, objective: "general", limit: 10 }),
        },
      );
      setData(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not generate proposals.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Editorial preview</CardTitle>
        <CardDescription>Screenplay-only boundary proposals · no AI or paid calls</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <label className="space-y-1 text-sm">Episode ID
            <input className="block rounded-md border bg-background px-3 py-2" value={episode} onChange={e => setEpisode(e.target.value)} required />
          </label>
          <label className="space-y-1 text-sm">Target
            <select className="block rounded-md border bg-background px-3 py-2" value={target} onChange={e => setTarget(Number(e.target.value) as 30 | 60)}>
              <option value={30}>30 seconds</option><option value={60}>60 seconds</option>
            </select>
          </label>
          <label className="space-y-1 text-sm">Mode
            <select className="block rounded-md border bg-background px-3 py-2" value={mode} onChange={e => setMode(e.target.value as "strict" | "flexible")}>
              <option value="strict">Strict</option><option value="flexible">Flexible ±3s</option>
            </select>
          </label>
          <Button type="submit" disabled={loading || !episode.trim()}>{loading ? "Generating…" : "Preview cuts"}</Button>
        </form>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {data && (data.proposals.length ? (
          <div className="space-y-2" aria-live="polite">
            {data.proposals.map((p, i) => (
              <div key={`${p.start_seconds}-${p.end_seconds}`} className="rounded-md border p-3 text-sm">
                <div className="flex justify-between gap-3"><strong>#{i+1} · {p.start_seconds}s – {p.end_seconds}s</strong><span>{p.duration_seconds}s · Boundary {p.boundary_score}/10</span></div>
                <p className="mt-1 text-muted-foreground">Opening: {p.opening_complete_heuristic ? "Likely complete" : "Review"} · Ending: {p.ending_complete_heuristic ? "Likely complete" : "Review"}</p>
                {p.warnings.map(w => <p key={w}>{w}</p>)}
              </div>
            ))}
          </div>
        ) : <p className="text-sm text-muted-foreground">No matching screenplay windows found.</p>)}
        <p className="text-xs text-muted-foreground">Boundary scores are heuristic, not editorial rankings or verified video cuts. Results are not saved.</p>
      </CardContent>
    </Card>
  );
}
