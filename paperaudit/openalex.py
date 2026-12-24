from __future__ import annotations

import json
import os
import urllib.parse
from typing import Any

from .http import FetchError, HttpClient
from .util import name_key, strip_degrees, utcnow

OPENALEX = "https://api.openalex.org"


def _params(base: dict[str, str], mailto: str | None) -> str:
    params = dict(base)
    if mailto:
        params["mailto"] = mailto
    return urllib.parse.urlencode(params)


def _request_url(endpoint: str, query: str) -> str:
    """Add the API key only to the request URL, never to stored query metadata."""
    api_key = os.environ.get("OPENALEX_API_KEY")
    if api_key:
        return f"{endpoint}?{query}&api_key={urllib.parse.quote(api_key, safe='')}"
    return f"{endpoint}?{query}"


def resolve_author(
    client: HttpClient,
    name: str,
    ror: str,
    *,
    mailto: str | None = None,
) -> dict[str, Any]:
    """Resolve an OpenAlex author id using name + last-known institution.

    Conservative: when exact-name candidates are ambiguous and have similar
    publication counts, no id is returned for automatic use.
    """
    search_name = strip_degrees(name)
    if not search_name:
        return {
            "openalex_author_id": None,
            "confidence": "none",
            "reason": "empty name",
            "resolved_at": utcnow(),
            "candidates": [],
        }
    query = _params(
        {
            "search": search_name,
            "filter": f"last_known_institutions.ror:{ror}",
            "per_page": "10",
            "select": "id,display_name,works_count,orcid,last_known_institutions",
        },
        mailto,
    )
    url = f"{OPENALEX}/authors?{query}"
    try:
        data = client.get_json(_request_url(f"{OPENALEX}/authors", query))
    except FetchError as exc:
        return {
            "openalex_author_id": None,
            "confidence": "error",
            "error": str(exc),
            "resolved_at": utcnow(),
            "candidates": [],
        }
    target = name_key(search_name)
    cands = []
    for a in data.get("results", []):
        exact = name_key(a.get("display_name") or "") == target
        cands.append(
            {
                "id": a.get("id"),
                "display_name": a.get("display_name"),
                "works_count": a.get("works_count") or 0,
                "orcid": a.get("orcid"),
                "exact_name": exact,
                "institutions": [
                    i.get("display_name")
                    for i in (a.get("last_known_institutions") or [])
                ],
            }
        )
    exact = sorted(
        [c for c in cands if c["exact_name"]],
        key=lambda c: c["works_count"],
        reverse=True,
    )
    out: dict[str, Any] = {
        "openalex_author_id": None,
        "confidence": "low",
        "resolved_at": utcnow(),
        "query": url,
        "candidates": cands,
    }
    if not exact:
        out["confidence"] = "none"
        return out
    if len(exact) == 1:
        out["openalex_author_id"] = exact[0]["id"]
        out["confidence"] = "high"
        return out
    first, second = exact[0], exact[1]
    if first["works_count"] >= max(2 * second["works_count"], second["works_count"] + 5):
        out["openalex_author_id"] = first["id"]
        out["confidence"] = "medium"
    else:
        out["confidence"] = "ambiguous"
    return out


def fetch_works(
    client: HttpClient,
    author_id: str,
    ror: str,
    *,
    since: str = "2015-01-01",
    mailto: str | None = None,
) -> list[dict[str, Any]]:
    author_short = author_id.rsplit("/", 1)[-1]
    flt = (
        f"author.id:{author_short},"
        f"institutions.ror:{ror},"
        f"from_publication_date:{since}"
    )
    out: list[dict[str, Any]] = []
    cursor = "*"
    while True:
        query = _params(
            {
                "filter": flt,
                "per_page": "200",
                "cursor": cursor,
                "select": (
                    "id,doi,title,publication_year,publication_date,"
                    "primary_location,open_access,is_retracted,type,cited_by_count"
                ),
            },
            mailto,
        )
        data = client.get_json(_request_url(f"{OPENALEX}/works", query))
        results = data.get("results", [])
        out.extend(normalize_work(w) for w in results)
        meta = data.get("meta", {})
        next_cursor = meta.get("next_cursor")
        if not next_cursor or not results or len(out) >= int(meta.get("count") or 0):
            break
        cursor = next_cursor
    return out


def normalize_work(w: dict[str, Any]) -> dict[str, Any]:
    primary = w.get("primary_location") or {}
    source = primary.get("source") or {}
    oa = w.get("open_access") or {}
    doi = (w.get("doi") or "").removeprefix("https://doi.org/").lower()
    return {
        "openalex_id": w.get("id"),
        "doi": doi or None,
        "title": (w.get("title") or "").strip(),
        "year": w.get("publication_year"),
        "publication_date": w.get("publication_date"),
        "type": w.get("type") or "",
        "journal": source.get("display_name") or "",
        "issn": source.get("issn") or [],
        "host_organization_names": source.get("host_organization_lineage_names") or [],
        "landing_page_url": primary.get("landing_page_url") or "",
        "is_oa": bool(oa.get("is_oa")),
        "oa_status": oa.get("oa_status") or "unknown",
        "is_retracted": bool(w.get("is_retracted")),
        "cited_by_count": w.get("cited_by_count"),
    }
