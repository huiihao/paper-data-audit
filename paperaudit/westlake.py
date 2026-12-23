from __future__ import annotations

import json
import re
from typing import Any

from .http import BROWSER_UA, HttpClient
from .util import utcdate

WESTLAKE_SLS_URL = "https://sls.westlake.edu.cn/Our_Faculty/json_401.json"
WESTLAKE_FACULTY_PAGE = "https://sls.westlake.edu.cn/Our_Faculty/"
WESTLAKE_ROR = "https://ror.org/05hfa4n20"


def _strip_title(name: str) -> str:
    name = re.sub(r",?\s*Ph\.?\s*D\.?\s*$", "", name or "", flags=re.I).strip()
    return re.sub(r"[,;\s，、]+$", "", name).strip()


def fetch_roster(client: HttpClient) -> dict[str, Any]:
    raw_bytes = client.get(
        WESTLAKE_SLS_URL,
        headers={
            "User-Agent": BROWSER_UA,
            "Referer": WESTLAKE_FACULTY_PAGE,
            "Accept": "application/json, text/plain, */*",
        },
    )
    raw = json.loads(raw_bytes.decode("utf-8"))
    items = raw["data"]["ldata"]
    seen: set[str] = set()
    researchers: list[dict[str, Any]] = []
    for item in items:
        profile_url = (item.get("recurl") or "").strip()
        if not profile_url:
            continue
        slug = profile_url.rsplit("/", 1)[-1]
        slug = re.sub(r"\.(s?html?|php|aspx)$", "", slug, flags=re.I)
        slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
        rid = f"westlake-{slug}"
        if rid in seen:
            continue
        seen.add(rid)
        school = (item.get("school") or "").strip()
        researchers.append(
            {
                "id": rid,
                "institution_id": "westlake-university",
                "name_en": _strip_title(item.get("en_name") or ""),
                "name_zh": re.sub(r"博士$", "", item.get("doctitle") or "").strip(),
                "title_zh": (item.get("doctitle") or "").strip(),
                "affiliation": "Westlake University",
                "unit": "School of Life Sciences",
                "unit_zh": "生命科学学院",
                "appointment_notes": school,
                "lab": (item.get("Subject2") or "").strip(),
                "subject": (item.get("subject") or "").strip(),
                "website": (item.get("website") or "").strip() or None,
                "profile_url": profile_url,
                "openalex_author_id": None,
                "openalex_match": None,
                "status": "unreviewed",
            }
        )
    researchers.sort(key=lambda r: r["id"])
    return {
        "schema_version": "1.0",
        "institution": {
            "id": "westlake-university",
            "name": "Westlake University",
            "name_zh": "西湖大学",
            "unit": "School of Life Sciences",
            "unit_zh": "生命科学学院",
            "ror": WESTLAKE_ROR,
            "source_url": WESTLAKE_FACULTY_PAGE,
            "source_json": WESTLAKE_SLS_URL,
            "retrieved_at": utcdate(),
        },
        "count": len(researchers),
        "researchers": researchers,
    }
