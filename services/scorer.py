import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROFILE_PATH = Path("profile.json")
EXAMPLE_PROFILE_PATH = Path("profile.example.json")

FOREIGN_LOCATION_PATTERNS = [
    r"\bemea\b", r"\bapac\b", r"\blatam\b", r"\beurope\b", r"\beu\b",
    r"\buk\b", r"united kingdom", r"\blondon\b", r"\bcanada\b", r"\btoronto\b",
    r"\bgermany\b", r"\bberlin\b", r"\bmunich\b", r"\bfrance\b", r"\bparis\b",
    r"\bindia\b", r"\bbengaluru\b", r"\bbangalore\b", r"\baustralia\b", r"\bsydney\b",
    r"\bireland\b", r"\bdublin\b", r"\bnetherlands\b", r"\bamsterdam\b",
    r"\bspain\b", r"\bmadrid\b", r"\bpoland\b", r"\bwarsaw\b", r"\bbrazil\b",
    r"\bmexico\b", r"\bsingapore\b", r"\bjapan\b", r"\btokyo\b", r"\bisrael\b",
    r"\bcolombia\b", r"\bargentina\b", r"\bphilippines\b", r"\bsweden\b",
    r"\bswitzerland\b", r"\bportugal\b", r"\bitaly\b", r"\bczech\b", r"\bromania\b",
]

US_OR_GLOBAL_PATTERNS = [
    r"united states", r"\busa\b", r"\bu\.s\.a?\b", r"\bus\b",
    r"\bflorida\b", r"\bfl\b", r"north america", r"\bamericas\b",
    r"\banywhere\b", r"\bglobal\b", r"\bworldwide\b",
]

NON_FL_STATE_RESTRICTIONS = [
    r"must reside in (?!florida|fl\b)",
    r"only in (?!florida|fl\b|the us|the united states|us\b|usa\b)",
    r"remote\s*[-–—(]\s*(?:california|ca|new york|ny|texas|tx|washington|wa|massachusetts|ma|illinois|il|colorado|co|georgia|ga|virginia|va|north carolina|nc)\b",
]


def load_profile() -> Dict[str, Any]:
    path = PROFILE_PATH if PROFILE_PATH.exists() else EXAMPLE_PROFILE_PATH
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def strip_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", text).strip()


def extract_min_years(text: str) -> Optional[int]:
    """Find minimum years of experience mentioned, e.g. '5+ years' -> 5."""
    matches = re.findall(r"(\d+)\s*\+?\s*(?:to\s*\d+\s*)?years?", text.lower())
    if not matches:
        return None
    nums = [int(m) for m in matches if int(m) <= 20]
    return min(nums) if nums else None


def is_us_remote_fl_eligible(location: str, title: str, desc_l: str, cfg: Dict[str, Any]) -> Tuple[bool, str]:
    loc_l = (location or "").lower().strip()
    title_l = (title or "").lower()

    # 1. Must explicitly be remote
    is_remote = any(k in loc_l for k in ("remote", "anywhere", "work from home", "distributed")) or "remote" in title_l
    if not is_remote:
        return False, f"Not remote ({location})"

    # 2. Reject explicit non-US locations
    for pat in FOREIGN_LOCATION_PATTERNS:
        if re.search(pat, loc_l):
            return False, f"Non-US location ({location})"

    for ex_loc in cfg.get("excluded_locations", []):
        if ex_loc.lower() in loc_l:
            return False, f"Excluded location ({ex_loc})"

    # 3. Reject if restricted to a non-Florida US state
    for pat in NON_FL_STATE_RESTRICTIONS:
        if re.search(pat, loc_l) or re.search(pat, desc_l):
            return False, f"Restricted to non-Florida state ({location})"

    # 4. Accept if location is plain "Remote" or explicitly US / Florida / Global
    if loc_l in ("remote", "remote only", "fully remote"):
        return True, "Remote"

    if any(re.search(pat, loc_l) for pat in US_OR_GLOBAL_PATTERNS):
        return True, "US / FL Remote"

    return False, f"Unverified US/FL eligibility ({location})"


def score_job(
    title: str,
    location: str,
    description: str,
    profile: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Dict[str, Any]]:
    """
    Evaluate whether a job is currently eligible and calculate a 0-100 match score.
    Returns (is_eligible, metadata_dict).
    """
    cfg = profile or load_profile()
    title_l = (title or "").lower()
    clean_desc = strip_html(description)
    desc_l = clean_desc.lower()
    combined = f"{title_l} {desc_l}"

    # 1. Hard disqualifier: US Remote & Florida-eligible only
    loc_ok, loc_reason = is_us_remote_fl_eligible(location, title, desc_l, cfg)
    if not loc_ok:
        return False, {"reason": loc_reason}

    # 2. Hard disqualifier: Seniority titles
    for bad in cfg.get("disqualify_title_keywords", []):
        if bad.lower() in title_l:
            return False, {"reason": f"Seniority title ({bad})"}

    # 3. Hard disqualifier: Experience years
    max_yrs = cfg.get("max_required_years", 3)
    req_yrs = extract_min_years(desc_l)
    if req_yrs is not None and req_yrs > max_yrs:
        return False, {"reason": f"Requires {req_yrs}+ years"}

    # 4. Role bucket classification
    matched_bucket = None
    for bucket_name, keywords in cfg.get("role_buckets", {}).items():
        if any(kw.lower() in title_l for kw in keywords):
            matched_bucket = bucket_name
            break

    if not matched_bucket:
        for bucket_name, keywords in cfg.get("role_buckets", {}).items():
            if any(kw.lower() in combined for kw in keywords):
                matched_bucket = bucket_name
                break

    if not matched_bucket:
        return False, {"reason": "Outside target role buckets"}

    # 5. Weighted scoring (0-100)
    location_score = 30
    title_direct = any(
        kw.lower() in title_l for kw in cfg["role_buckets"].get(matched_bucket, [])
    )
    bucket_score = 25 if title_direct else 15

    matched_skills: List[str] = []
    for skill in cfg.get("skills", []):
        pattern = r"\b" + re.escape(skill.lower()) + r"\b"
        if re.search(pattern, combined):
            matched_skills.append(skill)
    skill_score = min(25, len(matched_skills) * 6)

    if req_yrs is None or req_yrs <= 1:
        exp_score = 20
    elif req_yrs == 2:
        exp_score = 16
    else:
        exp_score = 10

    total_score = min(100, location_score + bucket_score + skill_score + exp_score)

    return True, {
        "bucket": matched_bucket,
        "match_score": total_score,
        "matched_skills": matched_skills[:8],
        "description_snippet": clean_desc[:280] + ("..." if len(clean_desc) > 280 else ""),
        "score_breakdown": {
            "location": location_score,
            "role_fit": bucket_score,
            "skills": skill_score,
            "experience": exp_score,
        },
    }
