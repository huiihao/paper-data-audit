from __future__ import annotations

import concurrent.futures
import re
import shutil
from pathlib import Path
from typing import Any, Iterable

from .audit import audit_researcher, build_summary
from .http import HttpClient
from .journals import is_nature_portfolio
from .lists import build_lists, write_lists
from .openalex import fetch_works, resolve_author
from .util import read_json, utcnow, write_json
from .westlake import WESTLAKE_ROR, fetch_roster

INSTITUTION_ID = "westlake-university"


def roster_path(root: Path) -> Path:
    return Path(root) / "data" / "institutions" / INSTITUTION_ID / "roster.json"


def load_roster(root: Path) -> dict[str, Any] | None:
    path = roster_path(root)
    return read_json(path) if path.exists() else None


def _save_roster(root: Path, roster: dict[str, Any]) -> None:
    write_json(roster_path(root), roster)


def get_roster(root: Path, client: HttpClient) -> dict[str, Any]:
    roster = fetch_roster(client)
    previous = load_roster(root)
    if previous:
        old_by_id = {p["id"]: p for p in previous.get("researchers", [])}
        for person in roster.get("researchers", []):
            old = old_by_id.get(person["id"])
            if not old:
                continue
            for field in ("openalex_author_id", "openalex_match", "status"):
                if old.get(field) is not None:
                    person[field] = old[field]
            if not person.get("website") and old.get("website"):
                person["website"] = old["website"]
    _save_roster(root, roster)
    return roster


def _select(
    roster: dict[str, Any], researcher_ids: Iterable[str] | None
) -> list[dict[str, Any]]:
    people = roster.get("researchers", [])
    if not researcher_ids:
        return people
    wanted = set(researcher_ids)
    unknown = wanted - {p["id"] for p in people}
    if unknown:
        raise ValueError(f"unknown researcher ids: {', '.join(sorted(unknown))}")
    return [p for p in people if p["id"] in wanted]


def resolve_authors(
    root: Path,
    client: HttpClient,
    *,
    researcher_ids: Iterable[str] | None = None,
    force: bool = False,
    only_unresolved: bool = False,
    mailto: str | None = None,
    workers: int = 4,
) -> dict[str, int]:
    roster = load_roster(root)
    if roster is None:
        raise RuntimeError("roster missing; run fetch-roster first")
    targets = _select(roster, researcher_ids)
    if only_unresolved:
        targets = [p for p in targets if not p.get("openalex_author_id")]

    def work(person: dict[str, Any]) -> None:
        if person.get("openalex_author_id") and not force:
            return
        match = resolve_author(
            client, person["name_en"], WESTLAKE_ROR, mailto=mailto
        )
        person["openalex_match"] = match
        person["openalex_author_id"] = match.get("openalex_author_id")
        person["status"] = "resolved" if person["openalex_author_id"] else "unresolved"

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, targets))
    _save_roster(root, roster)
    return {
        "resolved": sum(1 for p in roster["researchers"] if p.get("openalex_author_id")),
        "unresolved": sum(
            1 for p in roster["researchers"] if not p.get("openalex_author_id")
        ),
        "total": len(roster["researchers"]),
    }


def set_author_override(
    root: Path, researcher_id: str, openalex_author_id: str
) -> None:
    roster = load_roster(root)
    if roster is None:
        raise RuntimeError("roster missing")
    short = openalex_author_id.rsplit("/", 1)[-1]
    if not re.fullmatch(r"A[0-9]+", short):
        raise ValueError("OpenAlex author id must look like A123456789")
    target = next(
        (p for p in roster["researchers"] if p["id"] == researcher_id), None
    )
    if target is None:
        raise ValueError(f"unknown researcher id: {researcher_id}")
    target["openalex_author_id"] = f"https://openalex.org/{short}"
    target["openalex_match"] = {
        "openalex_author_id": target["openalex_author_id"],
        "confidence": "manual",
        "resolved_at": utcnow(),
    }
    target["status"] = "resolved"
    _save_roster(root, roster)


def works_path(root: Path, researcher_id: str) -> Path:
    return Path(root) / "data" / "works" / INSTITUTION_ID / f"{researcher_id}.json"


def fetch_all_works(
    root: Path,
    client: HttpClient,
    *,
    researcher_ids: Iterable[str] | None = None,
    force: bool = False,
    mailto: str | None = None,
    since: str = "2015-01-01",
    workers: int = 4,
) -> dict[str, int]:
    roster = load_roster(root)
    if roster is None:
        raise RuntimeError("roster missing; run fetch-roster first")
    targets = [p for p in _select(roster, researcher_ids) if p.get("openalex_author_id")]

    def work(person: dict[str, Any]) -> bool:
        path = works_path(root, person["id"])
        if path.exists() and not force:
            return False
        works = fetch_works(
            client,
            person["openalex_author_id"],
            WESTLAKE_ROR,
            since=since,
            mailto=mailto,
        )
        write_json(
            path,
            {
                "schema_version": "1.0",
                "researcher_id": person["id"],
                "openalex_author_id": person["openalex_author_id"],
                "ror": WESTLAKE_ROR,
                "since": since,
                "retrieved_at": utcnow(),
                "count": len(works),
                "nature_portfolio_count": sum(
                    1 for w in works if is_nature_portfolio(w)
                ),
                "works": works,
            },
        )
        return True

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, targets))
    total_people = len(_select(roster, researcher_ids))
    return {
        "fetched": sum(1 for r in results if r),
        "skipped": sum(1 for r in results if not r),
        "unresolved": sum(
            1
            for p in _select(roster, researcher_ids)
            if not p.get("openalex_author_id")
        ),
        "total": total_people,
    }


def report_dir(root: Path, researcher_id: str) -> Path:
    return Path(root) / "data" / "reports" / INSTITUTION_ID / researcher_id


def summary_path(root: Path, researcher_id: str) -> Path:
    return Path(root) / "data" / "summaries" / INSTITUTION_ID / f"{researcher_id}.json"


def _report_filename(report: dict[str, Any]) -> str:
    doi = report.get("doi") or ""
    stem = re.sub(r"[^a-z0-9]+", "-", doi.lower()).strip("-") or re.sub(
        r"[^a-z0-9]+", "-", (report.get("openalex_work_id") or "unknown").lower()
    ).strip("-")
    return f"{stem[:140]}.json"


def _audit_one(
    root: Path,
    client: HttpClient,
    person: dict[str, Any],
    *,
    check_links: bool,
    max_papers: int | None,
    workers: int,
) -> dict[str, Any]:
    path = works_path(root, person["id"])
    if not path.exists():
        raise RuntimeError(
            f"works missing for {person['id']}; run fetch-works first"
        )
    works_doc = read_json(path)
    works = works_doc.get("works", [])
    reports = audit_researcher(
        client,
        person,
        works,
        check_links=check_links,
        workers=workers,
        max_papers=max_papers,
    )
    target_dir = report_dir(root, person["id"])
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    for report in reports:
        write_json(target_dir / _report_filename(report), report)
    summary = build_summary(person, reports, works_total=len(works))
    write_json(summary_path(root, person["id"]), summary)
    return summary


def audit_all(
    root: Path,
    client: HttpClient,
    *,
    researcher_ids: Iterable[str] | None = None,
    check_links: bool = True,
    max_papers: int | None = None,
    workers: int = 4,
    people_workers: int = 4,
) -> dict[str, int]:
    roster = load_roster(root)
    if roster is None:
        raise RuntimeError("roster missing; run fetch-roster first")
    targets = [p for p in _select(roster, researcher_ids) if p.get("openalex_author_id")]

    def work(person: dict[str, Any]) -> dict[str, Any]:
        return _audit_one(
            root,
            client,
            person,
            check_links=check_links,
            max_papers=max_papers,
            workers=workers,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=people_workers) as pool:
        summaries = list(pool.map(work, targets))
    counts: dict[str, int] = {}
    for s in summaries:
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    counts["audited_people"] = len(summaries)
    return counts


def regenerate_lists(root: Path) -> dict[str, Any]:
    data = build_lists(root)
    write_lists(root, data)
    return data
