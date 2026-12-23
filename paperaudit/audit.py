from __future__ import annotations

import concurrent.futures
import urllib.parse
from collections import Counter
from typing import Any

from .das import classify_statement, get_statement, redact_sensitive_text
from .http import HttpClient
from .journals import is_nature_portfolio, is_primary_research, is_review_article
from .util import dedupe, utcnow

SCHEMA_VERSION = "1.0"
GENERATOR = "paper-data-audit 0.1.0"


def _should_check(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host.endswith("nature.com"):
        return False
    return bool(host)


def audit_work(
    client: HttpClient,
    researcher: dict[str, Any],
    work: dict[str, Any],
    *,
    check_links: bool = True,
    link_workers: int = 4,
    max_links: int = 6,
) -> dict[str, Any]:
    review = is_review_article(work)
    is_np = is_nature_portfolio(work)
    signals: list[str] = []
    links_checked: list[dict[str, Any]] = []

    if review:
        statement = {
            "found": False,
            "statement": "",
            "code_statement": None,
            "source": None,
            "source_url": None,
            "links": [],
            "attempts": [],
            "fetched_any": False,
        }
        classification = {
            "classification": "not_applicable",
            "repositories": [],
            "code_repositories": [],
            "accessions": [],
            "on_request_clause": False,
            "controlled_access_clause": False,
            "not_applicable_clause": False,
            "supplementary_clause": False,
            "links": [],
            "repo_links": [],
            "auto_links": [],
        }
        status = "not_applicable"
        priority = "info"
        signals.append("review_article")
    else:
        statement = get_statement(client, work)
        if statement["found"]:
            classification = classify_statement(
                statement["statement"], statement["links"]
            )
        else:
            classification = {
                "classification": "missing",
                "repositories": [],
                "code_repositories": [],
                "accessions": [],
                "on_request_clause": False,
                "controlled_access_clause": False,
                "not_applicable_clause": False,
                "supplementary_clause": False,
                "links": [],
                "repo_links": [],
                "auto_links": [],
            }
            if statement["fetched_any"]:
                signals.append("das_missing")
                status = "needs_review"
                priority = "medium"
            else:
                signals.append("retrieval_failed")
                status = "not_checked"
                priority = "low"

        cls = classification["classification"]
        if statement["found"]:
            specific_links = dedupe(
                classification.get("repo_links", [])
                + classification.get("auto_links", [])
            )
            links = [u for u in specific_links if _should_check(u)][:max_links]
            if check_links and links and cls in (
                "public_repository",
                "controlled_access",
            ):
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=link_workers
                ) as pool:
                    links_checked = list(pool.map(client.check_url, links))
                if any(x["status"] == "broken" for x in links_checked):
                    signals.append("link_broken")
                if any(x["status"] == "unverified" for x in links_checked):
                    signals.append("link_unverified")
                if any(x["status"] == "reachable" for x in links_checked):
                    signals.append("link_reachable")
            elif links and not check_links:
                signals.append("links_not_checked")

            if classification["on_request_clause"] and cls == "public_repository":
                signals.append("partial_on_request_clause")
            if classification["controlled_access_clause"]:
                signals.append("controlled_access")

            if cls == "public_repository":
                if not links:
                    if classification.get("generic_resource_links"):
                        signals.append("repository_not_linked")
                    else:
                        signals.append("no_link_to_verify")
                    status = "unverified"
                    priority = "low"
                elif not check_links:
                    status = "unverified"
                    priority = "low"
                elif any(x["status"] == "broken" for x in links_checked):
                    status = "needs_review"
                    priority = "high"
                elif any(x["status"] == "reachable" for x in links_checked):
                    if classification["on_request_clause"]:
                        status = "needs_review"
                        priority = "low"
                    else:
                        status = "verified_public"
                        priority = "info"
                        signals.append("public_data_verified")
                else:
                    status = "unverified"
                    priority = "low"
            elif cls == "controlled_access":
                if any(x["status"] == "broken" for x in links_checked):
                    status = "needs_review"
                    priority = "high"
                else:
                    status = "controlled_access"
                    priority = "info"
            elif cls == "on_request":
                status = "needs_review"
                priority = "medium"
                signals.append("data_on_request")
            elif cls == "supplementary_only":
                status = "supplementary_only"
                priority = "low"
                signals.append("supplementary_only")
            elif cls == "not_applicable":
                status = "not_applicable"
                priority = "info"
                signals.append("data_not_applicable")
            elif cls == "unclear":
                status = "needs_review"
                priority = "low"
                signals.append("statement_unclear")
            elif cls == "missing":
                status = "needs_review"
                priority = "medium"
                signals.append("das_missing")

    if work.get("is_retracted"):
        status = "retracted"
        priority = "high"
        signals.append("retracted")
    if not work.get("doi"):
        signals.append("no_doi")
    signals = dedupe(signals)

    public_statement, statement_redacted = redact_sensitive_text(
        statement["statement"]
    )
    public_code_statement, code_redacted = redact_sensitive_text(
        statement["code_statement"]
    )

    report = {
        "schema_version": SCHEMA_VERSION,
        "report_id": f"{researcher['id']}::{work.get('openalex_id') or work.get('doi')}",
        "researcher_id": researcher["id"],
        "researcher_name_en": researcher.get("name_en"),
        "researcher_name_zh": researcher.get("name_zh"),
        "institution_id": researcher.get("institution_id", "westlake-university"),
        "doi": work.get("doi"),
        "openalex_work_id": work.get("openalex_id"),
        "title": work.get("title"),
        "journal": work.get("journal"),
        "issn": work.get("issn") or [],
        "year": work.get("year"),
        "work_type": work.get("type"),
        "is_nature_portfolio": is_np,
        "is_review_article": review,
        "is_retracted": bool(work.get("is_retracted")),
        "open_access": work.get("oa_status"),
        "landing_page_url": work.get("landing_page_url"),
        "data_availability": {
            "present": bool(statement["found"]),
            "statement": public_statement,
            "code_statement": public_code_statement,
            "redacted": bool(statement_redacted or code_redacted),
            "source": statement["source"],
            "source_url": statement["source_url"],
            "classification": classification["classification"],
            "repositories": classification["repositories"],
            "code_repositories": classification["code_repositories"],
            "accessions": classification["accessions"],
            "on_request_clause": classification["on_request_clause"],
            "links": links_checked,
            "generic_resource_links": classification.get(
                "generic_resource_links", []
            ),
            "all_links": classification["links"],
            "retrieval_attempts": statement["attempts"],
        },
        "signals": signals,
        "paper_status": status,
        "review_priority": priority,
        "human_review": {
            "status": "not_reviewed",
            "reviewer": None,
            "reviewed_at": None,
            "decision": None,
            "notes": None,
        },
        "generated_at": utcnow(),
        "generator": GENERATOR,
        "sources": [
            {"name": "OpenAlex", "url": work.get("openalex_id")},
            {"name": "Data availability statement", "url": statement["source_url"]},
        ],
    }
    return report


def audit_researcher(
    client: HttpClient,
    researcher: dict[str, Any],
    works: list[dict[str, Any]],
    *,
    check_links: bool = True,
    workers: int = 6,
    max_papers: int | None = None,
) -> list[dict[str, Any]]:
    targets = [
        w for w in works if is_nature_portfolio(w) and is_primary_research(w)
    ]
    targets.sort(key=lambda w: (w.get("year") or 0, w.get("doi") or ""), reverse=True)
    if max_papers is not None:
        targets = targets[:max_papers]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        reports = list(
            pool.map(
                lambda w: audit_work(
                    client, researcher, w, check_links=check_links
                ),
                targets,
            )
        )
    return reports


def build_summary(
    researcher: dict[str, Any],
    reports: list[dict[str, Any]],
    works_total: int,
) -> dict[str, Any]:
    target = [r for r in reports if not r.get("is_review_article")]
    counts = Counter(r["paper_status"] for r in reports)
    target_statuses = [r["paper_status"] for r in target]
    signal_counts = Counter(s for r in reports for s in r.get("signals", []))
    if any(r.get("is_retracted") for r in reports):
        status = "official_action"
    elif not target:
        status = "no_target_papers"
    elif "needs_review" in target_statuses:
        status = "needs_review"
    elif any(
        s in target_statuses
        for s in ("not_checked", "unverified", "supplementary_only")
    ):
        status = "insufficient_information"
    elif all(
        s in ("verified_public", "controlled_access", "not_applicable")
        for s in target_statuses
    ):
        status = "transparent"
    else:
        status = "insufficient_information"

    return {
        "schema_version": SCHEMA_VERSION,
        "researcher_id": researcher["id"],
        "institution_id": researcher.get("institution_id", "westlake-university"),
        "name_en": researcher.get("name_en"),
        "name_zh": researcher.get("name_zh"),
        "lab": researcher.get("lab"),
        "profile_url": researcher.get("profile_url"),
        "openalex_author_id": researcher.get("openalex_author_id"),
        "status": status,
        "works_total": works_total,
        "reports_total": len(reports),
        "target_papers": len(target),
        "review_papers": len(reports) - len(target),
        "verified_public": counts.get("verified_public", 0),
        "controlled_access": counts.get("controlled_access", 0),
        "not_applicable": counts.get("not_applicable", 0),
        "needs_review": counts.get("needs_review", 0),
        "not_checked": counts.get("not_checked", 0),
        "unverified": counts.get("unverified", 0),
        "supplementary_only": counts.get("supplementary_only", 0),
        "retracted": counts.get("retracted", 0),
        "signal_counts": dict(sorted(signal_counts.items())),
        "scope": {
            "journals": "Nature Portfolio",
            "institution_affiliation": "Westlake University",
            "from_year": 2015,
            "method": "data-availability-statement audit",
        },
        "last_checked": utcnow(),
        "review_status": "machine_only",
        "caveat": (
            "Automated public data-availability check. Not a finding of "
            "misconduct and not a certification of research integrity."
        ),
    }
