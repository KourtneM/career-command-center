import asyncio
import ssl
from datetime import datetime, timezone
from typing import Any, Dict, List
import certifi
import httpx

from services.scorer import load_profile, score_job

HEADERS = {
    "User-Agent": "CareerCommandCenter/1.0 (Personal Job Discovery App; respectful API client)"
}


async def fetch_greenhouse(client: httpx.AsyncClient, sem: asyncio.Semaphore, slug: str) -> List[Dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    async with sem:
        resp = await client.get(url)
    if resp.status_code != 200:
        return []
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append(
            {
                "external_id": str(item.get("id", "")),
                "source": f"Greenhouse ({slug})",
                "title": item.get("title", ""),
                "company": slug.replace("-", " ").title(),
                "location": (item.get("location") or {}).get("name", "Unspecified"),
                "url": item.get("absolute_url", ""),
                "description": item.get("content", ""),
                "posted_at": item.get("updated_at"),
            }
        )
    return jobs


async def fetch_lever(client: httpx.AsyncClient, sem: asyncio.Semaphore, slug: str) -> List[Dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    async with sem:
        resp = await client.get(url)
    if resp.status_code != 200:
        return []
    jobs = []
    for item in resp.json():
        created_ms = item.get("createdAt")
        posted = (
            datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).isoformat(timespec="seconds")
            if created_ms
            else None
        )
        jobs.append(
            {
                "external_id": str(item.get("id", "")),
                "source": f"Lever ({slug})",
                "title": item.get("text", ""),
                "company": slug.replace("-", " ").title(),
                "location": (item.get("categories") or {}).get("location", "Unspecified"),
                "url": item.get("hostedUrl", ""),
                "description": item.get("descriptionPlain", ""),
                "posted_at": posted,
            }
        )
    return jobs


async def fetch_ashby(client: httpx.AsyncClient, sem: asyncio.Semaphore, slug: str) -> List[Dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    async with sem:
        resp = await client.get(url)
    if resp.status_code != 200:
        return []
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append(
            {
                "external_id": str(item.get("id", "")),
                "source": f"Ashby ({slug})",
                "title": item.get("title", ""),
                "company": slug.replace("-", " ").title(),
                "location": item.get("location", "Unspecified"),
                "url": item.get("jobUrl", ""),
                "description": item.get("descriptionPlain", ""),
                "posted_at": item.get("publishedAt"),
            }
        )
    return jobs


async def fetch_remotive(client: httpx.AsyncClient, sem: asyncio.Semaphore) -> List[Dict[str, Any]]:
    url = "https://remotive.com/api/remote-jobs?limit=60"
    async with sem:
        resp = await client.get(url)
    if resp.status_code != 200:
        return []
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append(
            {
                "external_id": str(item.get("id", "")),
                "source": "Remotive API",
                "title": item.get("title", ""),
                "company": item.get("company_name", "Unknown"),
                "location": item.get("candidate_required_location") or "Remote",
                "url": item.get("url", ""),
                "description": item.get("description", ""),
                "posted_at": item.get("publication_date"),
            }
        )
    return jobs


async def fetch_arbeitnow(client: httpx.AsyncClient, sem: asyncio.Semaphore) -> List[Dict[str, Any]]:
    url = "https://www.arbeitnow.com/api/job-board-api"
    async with sem:
        resp = await client.get(url)
    if resp.status_code != 200:
        return []
    jobs = []
    for item in resp.json().get("data", []):
        jobs.append(
            {
                "external_id": str(item.get("slug", "")),
                "source": "Arbeitnow API",
                "title": item.get("title", ""),
                "company": item.get("company_name", "Unknown"),
                "location": "Remote" if item.get("remote") else item.get("location", ""),
                "url": item.get("url", ""),
                "description": item.get("description", ""),
                "posted_at": None,
            }
        )
    return jobs


async def sync_all_sources() -> Dict[str, Any]:
    profile = load_profile()
    sources = profile.get("sources", {})
    sem = asyncio.Semaphore(8)
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    tasks = []

    async with httpx.AsyncClient(
        headers=HEADERS, timeout=15.0, follow_redirects=True, verify=ssl_ctx
    ) as client:
        if sources.get("remotive"):
            tasks.append(fetch_remotive(client, sem))
        if sources.get("arbeitnow"):
            tasks.append(fetch_arbeitnow(client, sem))
        for slug in sources.get("greenhouse_boards", []):
            tasks.append(fetch_greenhouse(client, sem, slug))
        for slug in sources.get("lever_boards", []):
            tasks.append(fetch_lever(client, sem, slug))
        for slug in sources.get("ashby_boards", []):
            tasks.append(fetch_ashby(client, sem, slug))

        results = await asyncio.gather(*tasks, return_exceptions=True)

    raw_jobs: List[Dict[str, Any]] = []
    source_errors = 0
    for res in results:
        if isinstance(res, Exception):
            source_errors += 1
            print(f"[Job Sync] Source error: {type(res).__name__}: {res}")
        else:
            raw_jobs.extend(res)

    eligible_jobs: List[Dict[str, Any]] = []
    for raw in raw_jobs:
        if not raw.get("url") or not raw.get("title"):
            continue
        is_ok, meta = score_job(
            title=raw["title"],
            location=raw["location"],
            description=raw.get("description", ""),
            profile=profile,
        )
        if is_ok:
            eligible_jobs.append({**raw, **meta})

    print(f"[Job Sync] Scanned {len(raw_jobs)} jobs, {len(eligible_jobs)} eligible, {source_errors} errors")
    return {
        "scanned": len(raw_jobs),
        "eligible": eligible_jobs,
        "source_errors": source_errors,
    }
