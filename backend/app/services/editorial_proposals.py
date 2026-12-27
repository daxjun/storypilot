"""Evidence-aware screenplay candidate proposals. No provider calls or persistence."""
from typing import Literal
from pydantic import BaseModel, Field, model_validator
from app.models.episode import Episode

class PromoRequest(BaseModel):
    target_seconds: Literal[30, 60] = 30
    tolerance_seconds: int = Field(default=3, ge=0, le=3)
    mode: Literal["strict", "flexible"] = "flexible"
    objective: Literal["general", "romance", "revenge", "mystery"] = "general"
    limit: int = Field(default=10, ge=1, le=50)

    @model_validator(mode="after")
    def strict_tolerance(self):
        if self.mode == "strict":
            self.tolerance_seconds = 0
        return self

def overlaps(s, start, end):
    return s.start_seconds is not None and s.end_seconds is not None and s.start_seconds < end and s.end_seconds > start

def complete(text):
    text = text.rstrip()
    return bool(text) and text.endswith((".", "!", "?", "...", "\u2026", '"', "\u201d")) and not text.endswith(("...", "\u2026"))

def propose(episode: Episode, request: PromoRequest) -> list[dict]:
    timed = sorted((s for s in episode.segments if s.start_seconds is not None and s.end_seconds is not None), key=lambda s: (s.start_seconds, s.source_line_start))
    starts = sorted({s.start_seconds for s in timed})
    ends = sorted({s.end_seconds for s in timed})
    low = request.target_seconds - request.tolerance_seconds
    high = request.target_seconds + request.tolerance_seconds
    results = []
    for start in starts:
        for end in ends:
            duration = end - start
            if not low <= duration <= high:
                continue
            inside = [s for s in timed if overlaps(s, start, end)]
            if not inside:
                continue
            first = inside[0]
            last = max(inside, key=lambda s: (s.end_seconds, s.source_line_end))
            opening_cut = first.start_seconds < start
            ending_cut = last.end_seconds > end
            opening_complete = not opening_cut and (first.segment_type != "dialogue" or complete(first.content))
            ending_complete = not ending_cut and (last.segment_type != "dialogue" or complete(last.content))
            deviation = abs(duration - request.target_seconds)
            # Transparent boundary-only baseline, NOT an editorial quality score.
            boundary_score = round(10 - 3 * (not opening_complete) - 3 * (not ending_complete) - 2 * (opening_cut or ending_cut) - deviation / max(1, request.target_seconds), 3)
            warnings = []
            if not opening_complete:
                warnings.append("Opening may be incomplete or begins inside a segment.")
            if not ending_complete:
                warnings.append("Ending may be incomplete or ends inside a segment.")
            results.append({
                "episode_id": episode.episode_id, "start_seconds": start, "end_seconds": end,
                "duration_seconds": duration, "target_seconds": request.target_seconds,
                "objective": request.objective, "objective_applied": False,
                "boundary_score": boundary_score,
                "opening_complete_heuristic": opening_complete,
                "ending_complete_heuristic": ending_complete,
                "opening_evidence_ids": [first.segment_id], "ending_evidence_ids": [last.segment_id],
                "segment_ids": [s.segment_id for s in inside],
                "warnings": warnings, "screenplay_only": True,
                "explanation": "Boundary score uses screenplay segment alignment, dialogue punctuation and duration deviation; it does not measure narrative quality.",
            })
    return sorted(results, key=lambda r: (-r["boundary_score"], abs(r["duration_seconds"]-request.target_seconds), r["start_seconds"]))[:request.limit]
