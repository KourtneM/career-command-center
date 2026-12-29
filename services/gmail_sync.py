import email
import imaplib
import os
from datetime import datetime, timedelta
from email.header import decode_header
from pathlib import Path
from typing import Any, Dict, List, Optional

from database import get_connection, log_event

ENV_PATH = Path(".env")


def load_local_env() -> None:
    """Load key=value pairs from .env into os.environ if present."""
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def decode_mime_header(raw_value: Optional[str]) -> str:
    if not raw_value:
        return ""
    parts = decode_header(raw_value)
    decoded = []
    for text, charset in parts:
        if isinstance(text, bytes):
            decoded.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(text)
    return "".join(decoded)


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


def sync_gmail_outcomes(days: int = 30) -> Dict[str, Any]:
    """Scan recent Gmail messages via read-only IMAP and update matching tracked jobs."""
    load_local_env()
    gmail_address = os.getenv("GMAIL_ADDRESS", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()

    if not gmail_address or not app_password:
        raise ValueError(
            "Missing GMAIL_ADDRESS or GMAIL_APP_PASSWORD in .env file."
        )

    since_date = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
    updates: List[Dict[str, str]] = []
    scanned = 0

    with imaplib.IMAP4_SSL("imap.gmail.com", 993) as mail:
        mail.login(gmail_address, app_password)
        mail.select("INBOX", readonly=True)

        status, data = mail.search(None, f'(SINCE "{since_date}")')
        if status != "OK" or not data or not data[0]:
            return {"scanned_emails": 0, "updated_jobs": 0, "updates": []}

        msg_ids = data[0].split()[-100:]
        scanned = len(msg_ids)

        with get_connection() as conn:
            jobs = conn.execute("SELECT id, company, title, status FROM jobs").fetchall()

            for msg_id in reversed(msg_ids):
                res, msg_data = mail.fetch(
                    msg_id,
                    "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM)] BODY.PEEK[TEXT]<0.800>)",
                )
                if res != "OK" or not msg_data:
                    continue

                header_bytes = b""
                snippet_bytes = b""
                for part in msg_data:
                    if isinstance(part, tuple):
                        meta = part[0].decode("utf-8", errors="ignore").upper()
                        if "HEADER" in meta:
                            header_bytes = part[1]
                        else:
                            snippet_bytes = part[1]

                parsed = email.message_from_bytes(header_bytes)
                subject = decode_mime_header(parsed.get("Subject"))
                sender = decode_mime_header(parsed.get("From"))
                snippet = snippet_bytes.decode("utf-8", errors="ignore")

                new_status = classify_email(subject, snippet)
                if not new_status:
                    continue

                haystack = f"{sender} {subject} {snippet}".lower()
                for job in jobs:
                    company_l = (job["company"] or "").lower().strip()
                    if len(company_l) >= 3 and company_l in haystack and job["status"] != new_status:
                        conn.execute(
                            "UPDATE jobs SET status = ? WHERE id = ?",
                            (new_status, job["id"]),
                        )
                        log_event(
                            conn,
                            job["id"],
                            "gmail_sync",
                            f"Gmail detected '{new_status}' from: {subject[:80]}",
                        )
                        updates.append(
                            {
                                "company": job["company"],
                                "title": job["title"],
                                "status": new_status,
                            }
                        )
                        break

    return {"scanned_emails": scanned, "updated_jobs": len(updates), "updates": updates}
