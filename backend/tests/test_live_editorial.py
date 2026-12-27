import asyncio
import pytest
from fastapi import HTTPException
from app.services import live_editorial as live

def test_authorization_fails_closed(monkeypatch):
    monkeypatch.delenv("STORYPILOT_ADMIN_TOKEN", raising=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(live.candidates("anything"))
    assert exc.value.status_code == 503
    monkeypatch.setenv("STORYPILOT_ADMIN_TOKEN", "owner-secret")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(live.get_live("candidate_1", "wrong"))
    assert exc.value.status_code == 401

@pytest.mark.asyncio
async def test_invalid_path(monkeypatch):
    monkeypatch.setenv("STORYPILOT_ADMIN_TOKEN", "owner-secret")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(live.evaluate_live("../bad", "owner-secret"))
    assert exc.value.status_code == 400

@pytest.mark.asyncio
async def test_cached_result_does_not_call_gemini(monkeypatch):
    monkeypatch.setenv("STORYPILOT_ADMIN_TOKEN", "owner-secret")
    monkeypatch.setattr(live, "blob_ready", lambda: True)
    async def saved(cid):
        return {"candidate_id": cid, "final_editorial_score": 8}
    monkeypatch.setattr(live, "read_saved", saved)
    result = asyncio.run(live.evaluate_live("candidate_1", "owner-secret"))
    assert result["cached"] is True
    assert result["evaluation"]["final_editorial_score"] == 8

@pytest.mark.asyncio
async def test_missing_gemini_configuration_fails_before_call(monkeypatch):
    from app import main
    monkeypatch.setenv("STORYPILOT_ADMIN_TOKEN", "owner-secret")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr(live, "blob_ready", lambda: True)
    async def no_saved(cid):
        return None
    monkeypatch.setattr(live, "read_saved", no_saved)
    monkeypatch.setattr(main, "top_candidates", lambda: [{"candidate_id":"candidate_1"}])
    monkeypatch.setattr(main, "eval_maps", lambda: ({}, {}))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(live.evaluate_live("candidate_1", "owner-secret"))
    assert exc.value.status_code == 503
