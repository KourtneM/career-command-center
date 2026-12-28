import csv
import io
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from database import get_connection, log_event, serialize_job, upsert_job
from services.job_fetcher import sync_all_sources

router = APIRouter(prefix="/api", tags=["Jobs & Pipeline"])

VALID_STATUSES = {"new", "saved", "applied", "interviewing", "offer", "closed"}


class StatusUpdate(BaseModel):
    status: str
    detail: Optional[str] = None


class NoteUpdate(BaseModel):
    notes: str


@router.get("/jobs", summary="List discovered and tracked jobs")
def list_jobs(
    bucket: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    min_score: int = Query(0, ge=0, le=100),
    search: Optional[str] = Query(None),
):
    query = "SELECT * FROM jobs WHERE match_score >= ?"
    params = [min_score]

    if bucket and bucket != "All":
        query += " AND bucket = ?"
        params.append(bucket)
    if status and status != "All":
        query += " AND status = ?"
        params.append(status)
    if search:
        like = f"%{search.strip()}%"
        query += " AND (title LIKE ? OR company LIKE ? OR location LIKE ? OR matched_skills LIKE ?)"
        params.extend([like, like, like, like])

    query += " ORDER BY match_score DESC, id DESC"
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [serialize_job(r) for r in rows]


@router.post("/jobs/sync", summary="Sync eligible jobs from official public ATS APIs")
async def sync_jobs():
    result = await sync_all_sources()
    inserted = 0
    for job in result["eligible"]:
        if upsert_job(job):
            inserted += 1
    return {
        "scanned": result["scanned"],
        "eligible_found": len(result["eligible"]),
        "newly_added": inserted,
        "source_errors": result["source_errors"],
    }


@router.post("/jobs/seed", summary="Seed realistic demo jobs for portfolio preview")
def seed_demo_jobs():
    demo_jobs = [
        {
            "external_id": "demo-1",
            "source": "Greenhouse (Demo)",
            "title": "Application Support Analyst (Tier 1)",
            "company": "Verve Health Tech",
            "location": "Remote · US (Florida Eligible)",
            "url": "[https://boards.greenhouse.io/example/jobs/1001](https://boards.greenhouse.io/example/jobs/1001)",
            "bucket": "Support",
            "match_score": 94,
            "score_breakdown": {"location": 30, "role_fit": 25, "skills": 19, "experience": 20},
            "matched_skills": ["python", "sql", "troubleshooting", "ticketing", "rest api"],
            "description_snippet": "Support clinical SaaS customers, triage application tickets, run SQL diagnostics, and escalate reproducible bugs to engineering.",
            "status": "new",
        },
        {
            "external_id": "demo-2",
            "source": "Lever (Demo)",
            "title": "QA & UAT Analyst",
            "company": "ClearPath Systems",
            "location": "Remote · Florida / US",
            "url": "[https://jobs.lever.co/example/1002](https://jobs.lever.co/example/1002)",
            "bucket": "QA & UAT",
            "match_score": 91,
            "score_breakdown": {"location": 30, "role_fit": 25, "skills": 18, "experience": 18},
            "matched_skills": ["pytest", "qa", "uat", "jira", "python", "sql"],
            "description_snippet": "Execute manual and automated regression suites, coordinate UAT sign-offs, and document defects clearly for product teams.",
            "status": "applied",
            "notes": "Applied via Lever board. Highlighted 300+ pytest test suite.",
        },
        {
            "external_id": "demo-3",
            "source": "Ashby (Demo)",
            "title": "Junior Python / Flask Support Engineer",
            "company": "Northstar Cloud",
            "location": "Remote · US",
            "url": "[https://jobs.ashbyhq.com/example/1003](https://jobs.ashbyhq.com/example/1003)",
            "bucket": "Junior Dev",
            "match_score": 88,
            "score_breakdown": {"location": 30, "role_fit": 25, "skills": 18, "experience": 15},
            "matched_skills": ["python", "flask", "sqlite", "git", "rest api"],
            "description_snippet": "Build internal troubleshooting scripts, reproduce customer API issues, and contribute small bug fixes to our Python web stack.",
            "status": "interviewing",
            "notes": "Recruiter screen scheduled for next week.",
        },
        {
            "external_id": "demo-4",
            "source": "Remotive API (Demo)",
            "title": "SaaS Implementation Specialist",
            "company": "BrightLedger",
            "location": "Remote · United States",
            "url": "[https://remotive.com/remote-jobs/example-1004](https://remotive.com/remote-jobs/example-1004)",
            "bucket": "Operations & IT",
            "match_score": 84,
            "score_breakdown": {"location": 30, "role_fit": 25, "skills": 12, "experience": 17},
            "matched_skills": ["sql", "troubleshooting", "zendesk"],
            "description_snippet": "Guide new business clients through onboarding, data imports, and workflow configuration with cross-functional technical teams.",
            "status": "saved",
        },
    ]
    added = sum(1 for j in demo_jobs if upsert_job(j))
    return {"seeded": added}


@router.post("/jobs/{job_id}/click", summary="Log an Apply link click")
def log_apply_click(job_id: int):
    with get_connection() as conn:
        row = conn.execute("SELECT id, company FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        log_event(conn, job_id, "clicked_apply", f"Opened application link for {row['company']}")
    return {"ok": True, "job_id": job_id}


@router.patch("/jobs/{job_id}/status", summary="Update job pipeline status")
def update_status(job_id: int, payload: StatusUpdate):
    new_status = payload.status.lower().strip()
    if new_status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Choose from {sorted(VALID_STATUSES)}")

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        old_status = row["status"]
        saved_flag = 1 if new_status == "saved" else row["saved"]
        conn.execute(
            "UPDATE jobs SET status = ?, saved = ? WHERE id = ?",
            (new_status, saved_flag, job_id),
        )
        detail = payload.detail or f"Moved from {old_status} → {new_status}"
        log_event(conn, job_id, "status_change", detail)
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return serialize_job(updated)


@router.post("/jobs/{job_id}/notes", summary="Save personal notes on a job")
def save_notes(job_id: int, payload: NoteUpdate):
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        conn.execute("UPDATE jobs SET notes = ? WHERE id = ?", (payload.notes, job_id))
        log_event(conn, job_id, "note_updated", "Updated personal application notes")
    return {"ok": True}


@router.get("/jobs/{job_id}/events", summary="Get chronological audit trail for a job")
def get_job_events(job_id: int):
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE job_id = ? ORDER BY id DESC", (job_id,)
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/analytics", summary="Get funnel and skill analytics")
def get_analytics():
    with get_connection() as conn:
        rows = conn.execute("SELECT status, bucket, match_score, matched_skills FROM jobs").fetchall()

    counts = {s: 0 for s in VALID_STATUSES}
    buckets = {}
    skill_freq = {}
    total_score = 0

    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        buckets[r["bucket"]] = buckets.get(r["bucket"], 0) + 1
        total_score += r["match_score"]
        for s in eval_skills(r["matched_skills"]):
            skill_freq[s] = skill_freq.get(s, 0) + 1

    applied_total = counts["applied"] + counts["interviewing"] + counts["offer"] + counts["closed"]
    responded = counts["interviewing"] + counts["offer"]
    response_rate = round((responded / applied_total) * 100, 1) if applied_total else 0.0
    avg_score = round(total_score / len(rows), 1) if rows else 0.0
    top_skills = sorted(skill_freq.items(), key=lambda x: x[1], reverse=True)[:6]

    return {
        "total_jobs": len(rows),
        "status_counts": counts,
        "bucket_counts": buckets,
        "applied_total": applied_total,
        "response_rate": response_rate,
        "avg_match_score": avg_score,
        "top_skills": [{"skill": k, "count": v} for k, v in top_skills],
    }


def eval_skills(raw_json: str):
    import json
    try:
        return json.loads(raw_json or "[]")
    except Exception:
        return []


@router.get("/export/csv", summary="Export job tracker to CSV")
def export_csv():
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY match_score DESC").fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Title", "Company", "Location", "Bucket", "Match Score", "Status", "Source", "URL", "Notes"])
    for r in rows:
        writer.writerow([
            r["id"], r["title"], r["company"], r["location"], r["bucket"],
            r["match_score"], r["status"], r["source"], r["url"], r["notes"]
        ])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=career-command-export.csv"},
    )
