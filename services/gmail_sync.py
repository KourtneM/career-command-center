from pathlib import Path
from typing import Any, Dict, List, Optional

from database import get_connection, log_event

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDENTIALS_PATH = Path("credentials.json")
TOKEN_PATH = Path("token.json")


def classify_email(subject: str, snippet: str) -> Optional[str]:
    """Classify an application-related email into a pipeline status."""
    text = f"{subject} {snippet}".lower()

    if any(k in text for k in ("offer letter", "pleased to offer", "formal offer", "job offer")):
        return "offer"
    if any(k in text for k in (
        "interview", "schedule a call", "phone screen", "technical assessment",
        "coding challenge", "next steps with", "availability for a"
    )):
        return "interviewing"
    if any(k in text for k in (
        "unfortunately", "not moving forward", "other candidates",
        "decided not to proceed", "position has been filled", "regret to inform"
    )):
        return "closed"
    if any(k in text for k in (
        "thank you for applying", "application received", "we received your application",
        "thanks for applying", "application confirmation"
    )):
        return "applied"
    return None


def get_gmail_service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    if not CREDENTIALS_PATH.exists():
        raise FileNotFoundError(
            "Missing credentials.json. Download your Desktop OAuth client file from Google Cloud Console and place it in the project root."
        )

    creds = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def sync_gmail_outcomes(days: int = 30) -> Dict[str, Any]:
    """Scan recent Gmail messages and update matching tracked jobs."""
    service = get_gmail_service()
    query = f'newer_than:{days}d ("application" OR "interview" OR "applying" OR "candidate" OR "offer")'
    resp = service.users().messages().list(userId="me", q=query, maxResults=50).execute()
    messages = resp.get("messages", [])

    updates: List[Dict[str, str]] = []
    with get_connection() as conn:
        jobs = conn.execute("SELECT id, company, title, status FROM jobs").fetchall()

        for msg in messages:
            detail = service.users().messages().get(
                userId="me", id=msg["id"], format="metadata", metadataHeaders=["Subject", "From"]
            ).execute()
            headers = {h["name"].lower(): h["value"] for h in detail.get("payload", {}).get("headers", [])}
            subject = headers.get("subject", "")
            sender = headers.get("from", "")
            snippet = detail.get("snippet", "")

            new_status = classify_email(subject, snippet)
            if not new_status:
                continue

            haystack = f"{sender} {subject} {snippet}".lower()
            for job in jobs:
                company_l = (job["company"] or "").lower().strip()
                if len(company_l) >= 3 and company_l in haystack and job["status"] != new_status:
                    conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (new_status, job["id"]))
                    log_event(
                        conn,
                        job["id"],
                        "gmail_sync",
                        f"Gmail detected '{new_status}' from: {subject[:80]}",
                    )
                    updates.append({"company": job["company"], "title": job["title"], "status": new_status})
                    break

    return {"scanned_emails": len(messages), "updated_jobs": len(updates), "updates": updates}
