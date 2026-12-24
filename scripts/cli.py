#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_local_secrets() -> None:
    """Load a gitignored OpenAlex key file without ever printing it."""
    key_file = ROOT / ".openalex_key"
    if os.environ.get("OPENALEX_API_KEY") or not key_file.exists():
        return
    try:
        key = key_file.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if key:
        os.environ["OPENALEX_API_KEY"] = key

from paperaudit import __version__
from paperaudit.audit import audit_researcher, build_summary
from paperaudit.forensics import build_forensics_outputs, run_forensics
from paperaudit.http import DEFAULT_UA, HttpClient
from paperaudit.lists import load_lists
from paperaudit.openalex import resolve_author
from paperaudit.pipeline import (
    audit_all,
    fetch_all_works,
    get_roster,
    load_roster,
    regenerate_lists,
    resolve_authors,
    set_author_override,
    works_path,
)
from paperaudit.util import read_json, utcnow, write_json
from paperaudit.validate import validate_repository
from paperaudit.westlake import fetch_roster


def _client(args: argparse.Namespace) -> HttpClient:
    return HttpClient(
        cache_dir=Path(args.cache) if args.cache else None,
        user_agent=DEFAULT_UA,
        timeout=args.timeout,
    )


def cmd_fetch_roster(args: argparse.Namespace) -> int:
    client = _client(args)
    roster = get_roster(Path(args.root), client)
    by_unit: dict[str, int] = {}
    for person in roster["researchers"]:
        unit = person.get("unit") or "unknown"
        by_unit[unit] = by_unit.get(unit, 0) + 1
    print(
        f"roster: {roster['count']} researchers -> "
        f"{Path(args.root) / 'data' / 'institutions' / 'westlake-university' / 'roster.json'}"
    )
    print(json.dumps(by_unit, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    client = _client(args)
    if args.set_author:
        for spec in args.set_author:
            if "=" not in spec:
                raise SystemExit("--set-author expects RESEARCHER_ID=OPENALEX_AUTHOR_ID")
            rid, aid = spec.split("=", 1)
            set_author_override(Path(args.root), rid.strip(), aid.strip())
            print(f"manual author id set: {rid} -> {aid}")
        if not args.researcher and not args.force:
            return 0
    stats = resolve_authors(
        Path(args.root),
        client,
        researcher_ids=args.researcher,
        force=args.force,
        only_unresolved=args.only_unresolved,
        mailto=args.mailto,
        workers=args.workers,
    )
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_fetch_works(args: argparse.Namespace) -> int:
    stats = fetch_all_works(
        Path(args.root),
        _client(args),
        researcher_ids=args.researcher,
        force=args.force,
        mailto=args.mailto,
        since=args.since,
        workers=args.workers,
    )
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    stats = audit_all(
        Path(args.root),
        _client(args),
        researcher_ids=args.researcher,
        check_links=not args.no_links,
        max_papers=args.max_papers,
        workers=args.workers,
        people_workers=args.people_workers,
    )
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_lists(args: argparse.Namespace) -> int:
    root = Path(args.root)
    data = regenerate_lists(root)
    print(
        "lists: "
        + ", ".join(
            f"{k}={len(data[k])}"
            for k in (
                "whitelist",
                "transparency_flags",
                "official_actions",
                "insufficient_information",
                "unresolved_authors",
                "watchlist",
            )
        )
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    errors = validate_repository(Path(args.root))
    if errors:
        for err in errors:
            print(f"ERROR {err}")
        print(f"{len(errors)} validation error(s)")
        return 1
    print("repository validation: OK")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    root = Path(args.root)
    roster = load_roster(root)
    if roster is None:
        print("no roster yet")
        return 0
    resolved = sum(1 for p in roster["researchers"] if p.get("openalex_author_id"))
    reports = list((root / "data" / "reports").glob("**/*.json"))
    summaries = list((root / "data" / "summaries").glob("*/*.json"))
    lists = load_lists(root)
    print(
        json.dumps(
            {
                "roster": roster["count"],
                "resolved_authors": resolved,
                "unresolved_authors": roster["count"] - resolved,
                "reports": len(reports),
                "summaries": len(summaries),
                "lists": {k: len(v) for k, v in lists.items()},
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_one(args: argparse.Namespace) -> int:
    """Debug helper: audit a single paper by DOI for one researcher."""
    root = Path(args.root)
    roster = load_roster(root)
    if roster is None:
        raise SystemExit("roster missing")
    person = next(
        (p for p in roster["researchers"] if p["id"] == args.researcher), None
    )
    if person is None:
        raise SystemExit(f"unknown researcher id: {args.researcher}")
    works = read_json(works_path(root, args.researcher)).get("works", [])
    matches = [w for w in works if args.doi.lower() in (w.get("doi") or "")]
    if not matches:
        raise SystemExit("DOI not found in that researcher's works file")
    reports = audit_researcher(
        _client(args), person, matches, check_links=not args.no_links, workers=1
    )
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return 0


def cmd_forensics(args: argparse.Namespace) -> int:
    stats = run_forensics(
        Path(args.root),
        _client(args),
        researcher_ids=args.researcher,
        dois=args.doi,
        limit=args.limit,
        include_figures=not args.no_figures,
        include_supplements=not args.no_supplements,
        max_figures=args.max_figures,
        max_bytes=int(args.max_mb * 1024 * 1024),
        workers=args.workers,
        force=args.force,
        progress=True,
    )
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_forensics_report(args: argparse.Namespace) -> int:
    stats = build_forensics_outputs(Path(args.root))
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paperaudit",
        description="Public data-availability audit for Nature Portfolio papers.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--cache", default=str(ROOT / ".cache" / "http"))
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument(
        "--mailto", default=os.environ.get("OPENALEX_MAILTO") or None
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "fetch-roster",
        help="fetch the Westlake SLS and School of Medicine rosters",
    ).set_defaults(
        func=cmd_fetch_roster
    )

    p = sub.add_parser("resolve-authors", help="match roster names to OpenAlex")
    p.add_argument("--researcher", action="append")
    p.add_argument("--force", action="store_true")
    p.add_argument(
        "--only-unresolved",
        action="store_true",
        help="only retry researchers without an OpenAlex id",
    )
    p.add_argument("--workers", type=int, default=4)
    p.add_argument(
        "--set-author",
        action="append",
        metavar="RESEARCHER_ID=OPENALEX_ID",
        help="manually set an author id after human verification",
    )
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("fetch-works", help="fetch Nature/year-filtered works")
    p.add_argument("--researcher", action="append")
    p.add_argument("--force", action="store_true")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--since", default="2015-01-01")
    p.set_defaults(func=cmd_fetch_works)

    p = sub.add_parser("audit", help="audit data-availability statements")
    p.add_argument("--researcher", action="append")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--people-workers", type=int, default=4)
    p.add_argument("--max-papers", type=int)
    p.add_argument("--no-links", action="store_true")
    p.set_defaults(func=cmd_audit)

    sub.add_parser("build-lists", help="regenerate data/lists").set_defaults(
        func=cmd_lists
    )
    sub.add_parser("validate", help="validate repository data").set_defaults(
        func=cmd_validate
    )
    sub.add_parser("status", help="show progress").set_defaults(func=cmd_status)

    p = sub.add_parser("show-paper", help="audit one DOI in a works file (debug)")
    p.add_argument("researcher")
    p.add_argument("doi")
    p.add_argument("--no-links", action="store_true")
    p.set_defaults(func=cmd_one)

    p = sub.add_parser(
        "forensics",
        help="triage figures, supplementary spreadsheets and formulas",
    )
    p.add_argument("--researcher", action="append")
    p.add_argument("--doi", action="append")
    p.add_argument("--limit", type=int)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--max-figures", type=int, default=40)
    p.add_argument("--max-mb", type=float, default=60)
    p.add_argument("--no-figures", action="store_true")
    p.add_argument("--no-supplements", action="store_true")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_forensics)

    sub.add_parser(
        "forensics-report",
        help="compare figures across papers and write forensics-flags.json",
    ).set_defaults(func=cmd_forensics_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    _load_local_secrets()
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
