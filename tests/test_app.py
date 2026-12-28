from fastapi.testclient import TestClient
from main import app
from services.scorer import score_job, load_profile
import database


def test_scorer_accepts_eligible_support_role():
    profile = load_profile()
    ok, meta = score_job(
        title="Application Support Analyst",
        location="Remote - United States (Florida)",
        description="1-2 years experience with SQL, Python, Zendesk ticketing, and troubleshooting.",
        profile=profile,
    )
    assert ok is True
    assert meta["bucket"] == "Support"
    assert meta["match_score"] >= 75
    assert "python" in meta["matched_skills"]


def test_scorer_rejects_senior_role():
    profile = load_profile()
    ok, meta = score_job(
        title="Senior Software Engineer",
        location="Remote - US",
        description="Looking for 6+ years of Python experience.",
        profile=profile,
    )
    assert ok is False
    assert "Seniority" in meta["reason"]


def test_scorer_rejects_high_experience_requirement():
    profile = load_profile()
    ok, meta = score_job(
        title="QA Analyst",
        location="Remote - US",
        description="Must have at least 5+ years of enterprise QA automation.",
        profile=profile,
    )
    assert ok is False
    assert "5+ years" in meta["reason"]


def test_api_seed_list_and_status_flow(tmp_path, monkeypatch):
    test_db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db(test_db)

    with TestClient(app) as client:
        seed_res = client.post("/api/jobs/seed")
        assert seed_res.status_code == 200
        assert seed_res.json()["seeded"] == 4

        jobs_res = client.get("/api/jobs")
        assert jobs_res.status_code == 200
        jobs = jobs_res.json()
        assert len(jobs) == 4

        first_id = jobs[0]["id"]
        patch_res = client.patch(f"/api/jobs/{first_id}/status", json={"status": "applied"})
        assert patch_res.status_code == 200
        assert patch_res.json()["status"] == "applied"

        events_res = client.get(f"/api/jobs/{first_id}/events")
        assert events_res.status_code == 200
        assert len(events_res.json()) >= 2
