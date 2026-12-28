from fastapi import APIRouter, HTTPException
from services.gmail_sync import sync_gmail_outcomes

router = APIRouter(prefix="/api/gmail", tags=["Gmail Sync"])


@router.post("/sync", summary="Scan Gmail (read-only) for application outcomes")
def trigger_gmail_sync(days: int = 30):
    try:
        return sync_gmail_outcomes(days=days)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gmail sync failed: {e}")
