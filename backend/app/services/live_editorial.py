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


@router.get("/candidates")
async def candidates(x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    if not blob_ready():
        raise HTTPException(503, "Blob-backed data is not configured.")
    from app import main
    try:
        rows = main.top_candidates()
        completed = (await main.current_candidate_state())[1]
        result = []
        for row in rows:
            cid = row.get("candidate_id")
            if cid and cid not in completed:
                result.append({"candidate_id": cid, "episode_id": row.get("episode_id")})
        return result
    except Exception:
        log.exception("Failed to load shortlist")
        raise HTTPException(503, "Could not load shortlist.")


@router.get("/{candidate_id}")
async def get_live(candidate_id: str, x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    path_for(candidate_id)
    if not blob_ready():
        raise HTTPException(503, "Private Blob storage is required.")
    try:
        return {"evaluation": await read_saved(candidate_id)}
    except Exception:
        log.exception("Failed to read saved evaluation")
        raise HTTPException(503, "Could not read evaluation.")


@router.post("/{candidate_id}")
async def evaluate_live(candidate_id: str, x_storypilot_token: str | None = Header(default=None)):
    authorize(x_storypilot_token)
    pathname = path_for(candidate_id)
    if not blob_ready():
        raise HTTPException(503, "Private Blob storage is required.")
    from app import main
    try:
        cached = await read_saved(candidate_id)
        if cached:
            return {"evaluation": cached, "cached": True, "source": "live"}
        raw = next((c for c in main.top_candidates() if c.get("candidate_id") == candidate_id), None)
        if raw is None:
            raise HTTPException(404, "Candidate is not in the top-50 shortlist.")
        existing = main.eval_maps()[0].get(candidate_id)
        if existing:
            return {"evaluation": existing, "cached": True, "source": "original"}
    except HTTPException:
        raise
    except Exception:
        log.exception("Failed to read evaluation inputs")
        raise HTTPException(503, "Could not load evaluation inputs.")
    if not os.getenv("GEMINI_API_KEY") or not os.getenv("GEMINI_MODEL"):
        raise HTTPException(503, "Gemini key or explicit model is not configured.")
    from app.models.candidate import CandidateClip
    from app.models.episode import Episode
    try:
        from app.services.gemini_evaluator import GeminiEvaluator
    except ImportError:
        log.exception("Gemini SDK import failed")
        raise HTTPException(503, "Gemini SDK is unavailable in this deployment.")
    try:
        candidate = CandidateClip.model_validate(raw)
        # Reuse the existing Blob-aware episode loader.
        episode = Episode.model_validate(await main.parse_episode_file(candidate.episode_id))
        if not isinstance(episode, Episode):
            raise TypeError("Parser did not return an Episode")
    except HTTPException:
        raise
    except Exception:
        log.exception("Failed to construct screenplay context")
        raise HTTPException(503, "Could not construct screenplay context.")
    try:
        evaluation, score = await asyncio.wait_for(
            asyncio.to_thread(GeminiEvaluator().evaluate_with_score, candidate, episode), timeout=90
        )
    except TimeoutError:
        raise HTTPException(504, "Gemini evaluation timed out; check usage before retrying.")
    except Exception:
        log.exception("Gemini evaluation failed")
        raise HTTPException(502, "Gemini evaluation failed. Check protected logs and model quota.")
    from datetime import datetime, timezone
    record = {"candidate_id": candidate_id, "candidate": raw, "evaluation_status": "completed", "saved_at": datetime.now(timezone.utc).isoformat(), "evaluation": evaluation.model_dump(mode="json"), "final_editorial_score": score}
    from vercel.blob import put_blob
    try:
        await put_blob(pathname, json.dumps(record).encode(), access="private", content_type="application/json", cache_control_max_age=0)
    except Exception:
        log.exception("Gemini succeeded but Blob write failed")
        # Existing destination can be a concurrent winner; do not suppress unrelated errors.
        try:
            saved = await read_saved(candidate_id)
        except Exception:
            saved = None
        if saved:
            return {"evaluation": saved, "cached": True, "source": "live"}
        raise HTTPException(503, "Gemini succeeded but storage failed. Check usage and logs before retrying.")
    return {"evaluation": record, "cached": False, "source": "live"}
