"""Owner-only single candidate Gemini evaluation; original batch remains immutable."""
import asyncio
import hmac
import json
import logging
import os
import re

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
    try:
        try:
            saved = await saved_for(rows)
        except Exception:
            raise HTTPException(503, "Could not read evaluation cache; no model call made.")
        missing = [r for r in rows if r["candidate_id"] not in saved]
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
            # Validate local inputs before spending quota.
            candidates = [CandidateClip.model_validate(r) for r in chunk]
            try:
                evaluated = await asyncio.wait_for(asyncio.to_thread(evaluator.evaluate_batch_with_score, candidates, episode), timeout=90)
            except Exception:
                log.exception("Batch evaluation failed; stopping without automatic retry")
                errors.extend(r["candidate_id"] for r in chunk)
                break
            for raw, (evaluation, score) in zip(chunk, evaluated):
                cid = raw["candidate_id"]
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
                    if existing:
                        saved[cid] = existing
                    else:
                        errors.append(cid)
            if errors:
                break
        return {"episode_id": request.episode_id, "total": len(rows), "completed": len(saved), "new": new, "failed": errors, "results": [saved[r["candidate_id"]] for r in rows if r["candidate_id"] in saved]}
    finally:
        _active_episodes.discard(request.episode_id)
