"""Owner-only single candidate Gemini evaluation; original batch remains immutable."""
import asyncio
import hmac
import json
import logging
import os
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Header, HTTPException

router = APIRouter(prefix="/api/editorial/live", tags=["live editorial evaluation"])
log = logging.getLogger(__name__)
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,120}")


def authorize(token: str | None) -> None:
    expected = os.getenv("STORYPILOT_ADMIN_TOKEN")
    if not expected:
        raise HTTPException(503, "Owner evaluation is not configured for this deployment.")
    if not token or not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(401, "Invalid owner token.")


def path_for(cid: str) -> str:
    if not ID_PATTERN.fullmatch(cid):
        raise HTTPException(400, "Invalid candidate ID")
    return f"storypilot/editorial-v2/evaluations/{cid}.json"


def blob_ready() -> bool:
    from app import main
    return main.USING_VERCEL_BLOB


async def read_saved(cid: str):
    from vercel.blob import get_blob
    from vercel.blob.errors import BlobNotFoundError
    try:
        obj = await get_blob(path_for(cid), access="private")
        return json.loads(obj.body)
    except BlobNotFoundError:
        return None


def owner_token(x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)



from pydantic import BaseModel, Field

LIMIT = 10
BATCH_SIZE = 5
_active_episodes: set[str] = set()

_activity: dict[str, dict] = {}

def update_activity(eid: str, stage: str, **details):
    state = dict(_activity.get(eid, {}))
    state.update(details)
    state.update(episode_id=eid, stage=stage, updated_at=datetime.now(timezone.utc).isoformat())
    _activity[eid] = state

@router.get("/activity/{episode_id}")
async def episode_activity(episode_id: str, x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    if not ID_PATTERN.fullmatch(episode_id):
        raise HTTPException(400, "Invalid episode ID")
    return _activity.get(episode_id, {"episode_id": episode_id, "stage": "unknown", "updated_at": None})



class EpisodeRequest(BaseModel):
    episode_id: str = Field(min_length=1, max_length=120)


def ranked_episode(episode_id: str):
    from app import main
    if not ID_PATTERN.fullmatch(episode_id):
        raise HTTPException(400, "Invalid episode ID")
    rows = [r for r in main.all_candidates() if r.get("episode_id") == episode_id and r.get("candidate_id")]
    # The shortlist is already filtered; rank by its existing preliminary score.
    return sorted(rows, key=lambda r: -(r.get("preliminary_score") or 0))[:LIMIT]


async def saved_for(rows):
    from app import main
    original = main.eval_maps()[0]
    saved = {}
    for row in rows:
        cid = row["candidate_id"]
        # Prefer original completed results, then private live results.
        if cid in original:
            saved[cid] = original[cid]
        else:
            record = await read_saved(cid)
            if record and record.get("evaluation_status") == "completed":
                saved[cid] = record
    return saved


@router.get("/episodes")
async def episodes(x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    if not blob_ready():
        raise HTTPException(503, "Private Blob storage is required.")
    from app import main
    ids = list(dict.fromkeys(r.get("episode_id") for r in main.all_candidates() if r.get("episode_id")))
    result = []
    for eid in ids:
        rows = ranked_episode(eid)
        result.append({"episode_id": eid, "candidate_ids": [r["candidate_id"] for r in rows]})
    return result


@router.get("/episode/{episode_id}")
async def episode_results(episode_id: str, x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    if not blob_ready():
        raise HTTPException(503, "Private Blob storage is required.")
    rows = ranked_episode(episode_id)
    if not rows:
        raise HTTPException(404, "No shortlisted candidates for this episode.")
    try:
        saved = await saved_for(rows)
    except Exception:
        log.exception("Failed to read episode evaluations")
        raise HTTPException(503, "Could not read evaluation cache; no model call made.")
    return {"episode_id": episode_id, "total": len(rows), "completed": len(saved),
            "results": [saved[r["candidate_id"]] for r in rows if r["candidate_id"] in saved]}


@router.post("/episode")
async def evaluate_episode(request: EpisodeRequest, x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    from app import main
    if not blob_ready():
        raise HTTPException(503, "Private Blob storage is required.")
    rows = ranked_episode(request.episode_id)
    if not rows:
        raise HTTPException(404, "No shortlisted candidates for this episode.")
    if request.episode_id in _active_episodes:
        raise HTTPException(409, "This episode is already being evaluated.")
    _active_episodes.add(request.episode_id)
    _activity.pop(request.episode_id, None)
    update_activity(request.episode_id, 'checking_cache')
    try:
        try:
            saved = await saved_for(rows)
        except Exception:
            raise HTTPException(503, "Could not read evaluation cache; no model call made.")
        missing = [r for r in rows if r["candidate_id"] not in saved]
        update_activity(request.episode_id, "cache_checked", completed=len(saved), total=len(rows))
        if not missing:
            return {"episode_id": request.episode_id, "total": len(rows), "completed": len(saved), "new": 0, "results": list(saved.values())}
        if not os.getenv("GEMINI_API_KEY") or not os.getenv("GEMINI_MODEL"):
            raise HTTPException(503, "Gemini key or explicit model is not configured.")
        from app.models.candidate import CandidateClip
        from app.models.episode import Episode
        from app.services.gemini_evaluator import GeminiEvaluator
        from vercel.blob import put_blob
        from datetime import datetime, timezone
        episode = Episode.model_validate(await main.parse_episode_file(request.episode_id))
        evaluator = GeminiEvaluator()
        errors = []
        new = 0
        for offset in range(0, len(missing), BATCH_SIZE):
            chunk = missing[offset:offset+BATCH_SIZE]
            update_activity(request.episode_id, "gemini_request", batch=offset//BATCH_SIZE+1, batch_total=(len(missing)+BATCH_SIZE-1)//BATCH_SIZE)
            # Validate local inputs before spending quota.
            candidates = [CandidateClip.model_validate(r) for r in chunk]
            try:
                evaluated = await asyncio.wait_for(asyncio.to_thread(evaluator.evaluate_batch_with_score, candidates, episode), timeout=90)
            except Exception as exc:
                cause = exc.__cause__ or exc
                status = getattr(cause, "status_code", None) or getattr(cause, "code", None)
                if isinstance(cause, (TimeoutError, asyncio.TimeoutError)):
                    reason = "Evaluation timed out (90 seconds). The provider request may still finish."
                elif status in (429, "429"):
                    reason = "Gemini rate limit or quota exceeded (HTTP 429). Check provider quota before retrying."
                elif status in (401, 403, "401", "403"):
                    reason = f"Gemini authentication or permission error (HTTP {status})."
                elif status:
                    reason = f"Gemini provider error (HTTP {status}). See backend logs."
                elif type(cause).__name__ == "ValidationError":
                    reason = "Gemini returned a response that failed schema validation."
                elif type(cause).__name__ == "JSONDecodeError":
                    reason = "Gemini returned invalid JSON."
                elif type(exc).__name__ == "GeminiEvaluatorError":
                    reason = "Gemini evaluation or evidence validation failed. See backend logs for exact details."
                else:
                    reason = f"Evaluation failed ({type(cause).__name__}). See backend logs."
                update_activity(request.episode_id, "failed", error=reason, completed=len(saved), total=len(rows))
                log.exception("Batch evaluation failed; stopping without automatic retry")
                errors.extend(r["candidate_id"] for r in chunk)
                break
            update_activity(request.episode_id, "saving_batch")
            raw_by_id = {raw["candidate_id"]: raw for raw in chunk}
            candidate_errors = {}
            for cid, evaluation, score, validation_error in evaluated:
                raw = raw_by_id[cid]
                if validation_error:
                    errors.append(cid)
                    candidate_errors[cid] = validation_error
                    log.warning("Candidate %s rejected: %s", cid, validation_error)
                    continue
                record = {"candidate_id": cid, "candidate": raw, "evaluation_status": "completed", "saved_at": datetime.now(timezone.utc).isoformat(), "evaluation": evaluation.model_dump(mode="json"), "final_editorial_score": score}
                try:
                    await put_blob(path_for(cid), json.dumps(record).encode(), access="private", content_type="application/json", cache_control_max_age=0)
                    saved[cid] = record
                    new += 1
                except Exception:
                    log.exception("Save failed; checking for existing result")
                    try:
                        existing = await read_saved(cid)
                    except Exception:
                        existing = None
                    if existing and existing.get("evaluation_status") == "completed":
                        saved[cid] = existing
                    else:
                        errors.append(cid)
            if errors:
                update_activity(request.episode_id, "failed", error="Evaluation or save failed", candidate_errors=candidate_errors, completed=len(saved), total=len(rows))
                break
            update_activity(request.episode_id, "batch_saved", completed=len(saved))
        if not errors:
            update_activity(request.episode_id, "completed", completed=len(saved), total=len(rows))
        return {"episode_id": request.episode_id, "total": len(rows), "completed": len(saved), "new": new, "failed": errors, "results": [saved[r["candidate_id"]] for r in rows if r["candidate_id"] in saved]}
    except HTTPException as exc:
        update_activity(request.episode_id, "failed", error=str(exc.detail)[:500])
        raise
    finally:
        _active_episodes.discard(request.episode_id)
