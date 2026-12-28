import json
from datetime import date
from pathlib import Path
from typing import Dict, Any
from urllib.parse import quote
import httpx
from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["Encouragement"])

DATA_PATH = Path("data/encouragements.json")
_VERSE_CACHE: Dict[str, Dict[str, Any]] = {}


def load_entries():
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


@router.get("/verse-of-the-day", summary="Get daily scripture encouragement")
async def get_verse_of_the_day(offset: int = 0, translation: str = "kjv"):
    entries = load_entries()
    idx = (date.today().timetuple().tm_yday + offset) % len(entries)
    entry = entries[idx]
    trans = translation.lower().strip()
    cache_key = f"{date.today().isoformat()}:{idx}:{trans}"

    if cache_key in _VERSE_CACHE:
        return _VERSE_CACHE[cache_key]

    verse_text = entry["fallback"]
    used_translation = "Daily Reflection"

    try:
        ref_slug = quote(entry["reference"])
        url = f"https://bible-api.com/{ref_slug}?translation={trans}"
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                payload = resp.json()
                text = (payload.get("text") or "").strip().replace("\n", " ")
                if text:
                    verse_text = " ".join(text.split())
                    used_translation = trans.upper()
            else:
                print(f"[Verse API] HTTP {resp.status_code} for {url}")
    except Exception as e:
        print(f"[Verse API] Request failed: {e}")

    result = {
        "date": date.today().isoformat(),
        "reference": entry["reference"],
        "theme": entry["theme"],
        "text": verse_text,
        "translation": used_translation,
    }
    _VERSE_CACHE[cache_key] = result
    return result
