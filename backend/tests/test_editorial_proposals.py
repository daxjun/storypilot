from app.models.episode import Episode
from app.models.segment import Segment
from app.services.editorial_proposals import PromoRequest, propose

def episode():
    return Episode(episode_id="ep_001", show_id="test", episode_number=1, filename="test.txt", segments=[
        Segment(segment_id=f"s{i}", episode_id="ep_001", start_seconds=i, end_seconds=i+5, content="What happened?", segment_type="dialogue", source_line_start=i+1, source_line_end=i+1)
        for i in range(0, 65, 5)
    ])

def test_strict_duration():
    result = propose(episode(), PromoRequest(target_seconds=30, mode="strict"))
    assert result and all(x["duration_seconds"] == 30 for x in result)

def test_flexible_duration_and_evidence():
    result = propose(episode(), PromoRequest(target_seconds=30, mode="flexible", tolerance_seconds=3, limit=50))
    assert result and all(27 <= x["duration_seconds"] <= 33 for x in result)
    assert all(x["segment_ids"] and x["screenplay_only"] for x in result)

def test_empty_episode():
    e = Episode(episode_id="ep_002", show_id="test", episode_number=2, filename="empty.txt")
    assert propose(e, PromoRequest()) == []

def test_objective_is_not_falsely_claimed():
    result = propose(episode(), PromoRequest(objective="mystery"))
    assert result and all(not x["objective_applied"] for x in result)
