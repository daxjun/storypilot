"""Owner-only, single-candidate Gemini evaluation. Original batch is never overwritten."""
import asyncio
import hmac
import json
import os
import re
from fastapi import APIRouter, Header, HTTPException, Request
from app.models.candidate import CandidateClip
from app.models.episode import Episode

router = APIRouter(prefix="/api/editorial/live", tags=["live editorial evaluation"])

def authorize(token: str | None):
    expected = os.getenv("STORYPILOT_ADMIN_TOKEN")
    if not expected:
        raise HTTPException(503, "Owner evaluation is not configured.")
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(401, "Invalid owner token.")

def path_for(cid: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", cid):
        raise HTTPException(400, "Invalid candidate ID")
    return f"storypilot/editorial-v2/evaluations/{cid}.json"

async def read_saved(cid: str):
    from vercel.blob import get_blob
    from vercel.blob.errors import BlobNotFoundError
    try:
        obj = await get_blob(path_for(cid), access="private")
        return json.loads(obj.body)
    except BlobNotFoundError:
        return None

@router.get("/{candidate_id}")
async def get_live(candidate_id: str):
    return {"evaluation": await read_saved(candidate_id)}

@router.post("/{candidate_id}")
async def evaluate_live(candidate_id: str, request: Request, x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    from app import main
    if not main.USING_VERCEL_BLOB:
        raise HTTPException(503, "Private Blob storage is required.")
    cached = await read_saved(candidate_id)
    if cached:
        return {"evaluation": cached, "cached": True}
    raw = next((c for c in main.top_candidates() if c.get("candidate_id") == candidate_id), None)
    if raw is None:
        raise HTTPException(404, "Candidate is not in the top-50 shortlist.")
    existing = main.eval_maps()[0].get(candidate_id)
    if existing:
        return {"evaluation": existing, "cached": True}
    if not os.getenv("GEMINI_API_KEY") or not os.getenv("GEMINI_MODEL"):
        raise HTTPException(503, "Gemini key or explicit model is not configured.")
    from app.services.gemini_evaluator import GeminiEvaluator
    candidate = CandidateClip.model_validate(raw)
    episode = Episode.model_validate(await main.parse_episode_file(candidate.episode_id))
    try:
        evaluation, score = await asyncio.to_thread(GeminiEvaluator().evaluate_with_score, candidate, episode)
    except Exception:
        # Do not leak provider error text or secrets to browser; inspect protected logs.
        import logging
        logging.exception("Gemini evaluation failed")
        raise HTTPException(502, "Evaluation failed. Check model availability and quota in provider dashboard.")
    record = {"candidate_id": candidate_id, "candidate": raw, "evaluation_status": "completed", "evaluation": evaluation.model_dump(mode="json"), "final_editorial_score": score}
    from vercel.blob import put_blob
    try:
        await put_blob(path_for(candidate_id), json.dumps(record).encode(), access="private", content_type="application/json")
    except Exception:
        # A simultaneous write may have won; never overwrite an existing result.
        saved = await read_saved(candidate_id)
        if saved:
            return {"evaluation": saved, "cached": True}
        raise HTTPException(503, "Evaluation succeeded but storage failed. Check protected logs before retrying.")
    return {"evaluation": record, "cached": False}
