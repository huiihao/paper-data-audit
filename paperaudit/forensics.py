"""Per-paper forensic triage and cross-paper image comparison.

Everything here is a machine triage hint.  A signal means "a human should
look at this", never "this is fabricated".  The public watchlist keeps its
own higher bar: an evidence bundle, a contact and maintainer review.
"""

from __future__ import annotations

import concurrent.futures
import re
import sys
import threading
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable

from .figures import (
    DEFAULT_THRESHOLDS,
    compare_features,
    extract_figures,
    inspect_figures,
    nature_article_url,
)
from .http import BROWSER_UA, HttpClient
from .pipeline import INSTITUTION_ID, load_roster, report_dir
from .supplements import inspect_supplements
from .util import read_json, utcnow, write_json

ARTICLE_MAX_BYTES = 12_000_000

LIMITATIONS = [
    "Whole-figure hashes compare complete figure images only; cropping, "
    "rotation, contrast changes and sub-panel or band reuse may not be detected.",
    "Supplementary inspection parses XLSX/XLSM/CSV/TSV content and formulas; "
    "PDFs, movies, images and legacy .xls files are not inspected.",
    "Digit-distribution tests are exploratory statistical screens, not proof "
    "of fabrication; rounding, fixed precision, units and multiple testing can "
    "produce small p-values legitimately.",
    "Formula-pattern checks read formula text only and never execute macros; "
    "simple derived formulas may also be legitimate calculation templates.",
    "Machine signals are triage hints for human review and are not evidence "
    "of research misconduct or a finding by any institution.",
]


def forensics_base(root: Path, institution_id: str = INSTITUTION_ID) -> Path:
    return Path(root) / "data" / "forensics" / institution_id


def forensics_dir(root: Path, researcher_id: str) -> Path:
    return forensics_base(root) / researcher_id


def forensics_output_path(
    root: Path, researcher_id: str, report_filename: str
) -> Path:
    return forensics_dir(root, researcher_id) / report_filename


def _article_url(report: dict[str, Any]) -> str | None:
    landing = str(report.get("landing_page_url") or "")
    if "nature.com/articles/" in landing:
        return landing.split("?", 1)[0].split("#", 1)[0]
    return nature_article_url(str(report.get("doi") or ""))


def _not_checked_section(note: str) -> dict[str, Any]:
    return {
        "status": "not_checked",
        "signals": [],
        "notes": [note],
    }


def _priority(signals: Iterable[str]) -> str:
    values = set(signals)
    if "supplement_formula_rng" in values:
        return "high"
    if {
        "image_exact_duplicate_within_paper",
        "image_near_duplicate_within_paper",
        "image_exact_duplicate_cross_paper",
        "image_near_duplicate_cross_paper",
    } & values:
        return "medium"
    if values - {"supplement_formula_present"}:
        return "low"
    return "info"


def build_forensics_document(
    client: HttpClient,
    report: dict[str, Any],
    *,
    include_figures: bool = True,
    include_supplements: bool = True,
    max_figures: int = 40,
    max_bytes: int = 60_000_000,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Inspect one paper. Never raises for an unavailable article page."""
    doi = str(report.get("doi") or "")
    article_url = _article_url(report)
    html: str | None = None
    page_error: str | None = None
    if article_url:
        try:
            raw = client.get(
                article_url,
                headers={"User-Agent": BROWSER_UA},
                accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
                max_bytes=ARTICLE_MAX_BYTES,
            )
            html = raw.decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - an unavailable page is data
            page_error = f"{type(exc).__name__}: {exc}"
    else:
        page_error = "no Nature article URL could be derived from the DOI"

    signals: list[str] = []
    notes: list[str] = []
    if page_error:
        signals.append("forensics_page_unavailable")

    # -- figures --------------------------------------------------------
    if not include_figures:
        image_reuse = {
            **_not_checked_section("figure inspection disabled"),
            "figures_found": 0,
            "figures_fetched": 0,
            "figures_failed": 0,
            "figures": [],
            "intra_paper_signals": [],
            "intra_paper_pairs": [],
        }
    elif html is None:
        image_reuse = {
            **_not_checked_section(f"article page unavailable: {page_error}"),
            "figures_found": 0,
            "figures_fetched": 0,
            "figures_failed": 0,
            "figures": [],
            "intra_paper_signals": [],
            "intra_paper_pairs": [],
        }
    else:
        figures = extract_figures(html, doi)
        if len(figures) > max_figures:
            notes.append(
                f"{len(figures)} figures found; only the first {max_figures} were inspected"
            )
            figures = figures[:max_figures]
        if figures:
            image_reuse = inspect_figures(
                client, figures, max_bytes=max_bytes, thresholds=thresholds
            )
        else:
            image_reuse = {
                "status": "no_figures",
                "figures_found": 0,
                "figures_fetched": 0,
                "figures_failed": 0,
                "figures": [],
                "intra_paper_signals": [],
                "intra_paper_pairs": [],
                "signals": [],
                "notes": [],
            }
        if notes:
            image_reuse.setdefault("notes", []).extend(notes)

    # -- supplements ----------------------------------------------------
    if include_supplements:
        supplements = inspect_supplements(
            client, html, doi, max_bytes=max_bytes
        )
        if html is None and page_error:
            supplements.setdefault("notes", []).append(page_error)
    else:
        supplements = {
            **_not_checked_section("supplementary inspection disabled"),
            "files_found": 0,
            "files_inspected": 0,
            "files_skipped": 0,
            "files_failed": 0,
            "files": [],
        }

    signals.extend(image_reuse.get("signals", []))
    signals.extend(supplements.get("signals", []))
    unique_signals = sorted(set(signals))
    return {
        "schema_version": "1.0",
        "forensics_id": report.get("report_id"),
        "researcher_id": report.get("researcher_id"),
        "researcher_name_en": report.get("researcher_name_en"),
        "researcher_name_zh": report.get("researcher_name_zh"),
        "institution_id": report.get("institution_id"),
        "doi": report.get("doi"),
        "openalex_work_id": report.get("openalex_work_id"),
        "title": report.get("title"),
        "journal": report.get("journal"),
        "year": report.get("year"),
        "article_url": article_url,
        "checked_at": utcnow(),
        "generator": "paper-data-audit forensics",
        "image_reuse": image_reuse,
        "supplements": supplements,
        "source_data": _source_data_section(supplements),
        "signals": unique_signals,
        "review_priority": _priority(unique_signals),
        "human_review": {"status": "not_reviewed"},
        "limitations": LIMITATIONS,
    }


def _source_data_section(supplements: dict[str, Any]) -> dict[str, Any]:
    """Extract the explicitly labelled Source Data files for a review queue.

    Source Data is the publisher-hosted workbook behind a figure or table. It is
    often the best place to look for leftover formulas, generated values and
    repeated blocks, so it gets its own summary and priority queue.
    """
    all_files = supplements.get("files") or []
    files = [
        item
        for item in all_files
        if "source data" in str(item.get("label") or "").lower()
    ]
    signals: set[str] = set()
    summary_files: list[dict[str, Any]] = []
    for item in files:
        inspection = item.get("inspection") or {}
        file_signals = sorted(set(inspection.get("signals") or []))
        signals.update(file_signals)
        summary_files.append(
            {
                "label": item.get("label"),
                "filename": item.get("filename"),
                "kind": item.get("kind"),
                "status": item.get("status"),
                "bytes": item.get("bytes"),
                "sha256": item.get("sha256"),
                "signals": file_signals,
                "error": item.get("error"),
            }
        )
    if supplements.get("status") == "not_checked":
        status = "not_checked"
    elif not files:
        status = "none"
    elif supplements.get("status") == "inspected":
        status = "inspected"
    else:
        status = str(supplements.get("status") or "unknown")
    return {
        "status": status,
        "files_found": len(files),
        "files_inspected": sum(1 for f in files if f.get("status") == "inspected"),
        "files_skipped": sum(
            1 for f in files if str(f.get("status") or "").startswith("skipped")
        ),
        "files_failed": sum(1 for f in files if f.get("status") == "failed"),
        "files": summary_files,
        "signals": sorted(signals),
        "notes": [
            "Source Data files are identified by the publisher label 'Source Data'."
        ],
    }


def iter_report_files(root: Path, institution_id: str = INSTITUTION_ID) -> list[Path]:
    return sorted(
        (Path(root) / "data" / "reports" / institution_id).glob("*/*.json")
    )


def run_forensics(
    root: Path,
    client: HttpClient,
    *,
    researcher_ids: Iterable[str] | None = None,
    dois: Iterable[str] | None = None,
    limit: int | None = None,
    include_figures: bool = True,
    include_supplements: bool = True,
    max_figures: int = 40,
    max_bytes: int = 60_000_000,
    workers: int = 4,
    force: bool = False,
    progress: bool = False,
) -> dict[str, int]:
    root = Path(root)
    roster = load_roster(root)
    if roster is None:
        raise RuntimeError("roster missing; run fetch-roster first")
    if researcher_ids:
        wanted = set(researcher_ids)
        unknown = wanted - {person["id"] for person in roster["researchers"]}
        if unknown:
            raise ValueError(f"unknown researcher ids: {', '.join(sorted(unknown))}")
    wanted_dois = {
        re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi.strip().lower())
        for doi in (dois or [])
    }

    targets: list[tuple[Path, dict[str, Any]]] = []
    review_skipped = 0
    for path in iter_report_files(root):
        report = read_json(path)
        if researcher_ids and report.get("researcher_id") not in researcher_ids:
            continue
        if report.get("is_review_article"):
            review_skipped += 1
            continue
        if wanted_dois and str(report.get("doi") or "").strip().lower() not in wanted_dois:
            continue
        targets.append((path, report))
    if limit is not None:
        targets = targets[:limit]

    errors: list[str] = []
    done = 0
    progress_lock = threading.Lock()

    def work(item: tuple[Path, dict[str, Any]]) -> str:
        nonlocal done
        path, report = item
        out = forensics_output_path(root, report["researcher_id"], path.name)
        if out.exists() and not force:
            status = "skipped_existing"
        else:
            try:
                document = build_forensics_document(
                    client,
                    report,
                    include_figures=include_figures,
                    include_supplements=include_supplements,
                    max_figures=max_figures,
                    max_bytes=max_bytes,
                )
            except Exception as exc:  # noqa: BLE001 - record and continue batch
                if len(errors) < 5:
                    errors.append(
                        f"{report.get('doi')}: {type(exc).__name__}: {exc}"
                    )
                status = "failed"
            else:
                # A maintainer's manual review must survive a re-scan: machine
                # checks can be refreshed, but a recorded dismissal is a human
                # decision and is not silently overwritten.
                if out.exists():
                    try:
                        previous = read_json(out).get("human_review") or {}
                    except Exception:  # noqa: BLE001 - rewrite corrupt output
                        previous = {}
                    if previous.get("status") not in (None, "not_reviewed"):
                        document["human_review"] = previous
                write_json(out, document)
                status = "checked"
        if progress:
            with progress_lock:
                done += 1
                print(
                    f"forensics [{done}/{len(targets)}] {status} "
                    f"{report.get('researcher_id')} {report.get('doi')}",
                    file=sys.stderr,
                    flush=True,
                )
        return status

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(work, targets))
    counts = Counter(results)
    return {
        "checked": counts.get("checked", 0),
        "skipped_existing": counts.get("skipped_existing", 0),
        "failed": counts.get("failed", 0),
        "review_skipped": review_skipped,
        "total": len(targets),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Cross-paper image comparison
# ---------------------------------------------------------------------------


def _load_forensics_documents(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    documents: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(
        (Path(root) / "data" / "forensics").glob("*/*/*.json")
    ):
        try:
            doc = read_json(path)
        except Exception:  # noqa: BLE001 - validation reports broken files
            continue
        if isinstance(doc, dict) and doc.get("forensics_id"):
            documents.append((path, doc))
    return documents


def _figure_item(
    doc: dict[str, Any], figure: dict[str, Any]
) -> dict[str, Any]:
    return {
        "forensics_id": doc.get("forensics_id"),
        "researcher_id": doc.get("researcher_id"),
        "doi": doc.get("doi"),
        "title": doc.get("title"),
        "journal": doc.get("journal"),
        "year": doc.get("year"),
        "label": figure.get("label"),
        "kind": figure.get("kind"),
        "url": figure.get("url"),
        "filename": figure.get("filename"),
        "status": figure.get("status"),
        "sha256": figure.get("sha256"),
        "bytes": figure.get("bytes"),
        "width": figure.get("width"),
        "height": figure.get("height"),
        "dhash": figure.get("dhash"),
        "phash": figure.get("phash"),
        "detail_stddev": figure.get("detail_stddev"),
    }


def _comparison_ref(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "forensics_id": item.get("forensics_id"),
        "researcher_id": item.get("researcher_id"),
        "doi": item.get("doi"),
        "label": item.get("label"),
        "kind": item.get("kind"),
        "url": item.get("url"),
        "sha256": item.get("sha256"),
        "width": item.get("width"),
        "height": item.get("height"),
        "dhash": item.get("dhash"),
        "phash": item.get("phash"),
        "detail_stddev": item.get("detail_stddev"),
    }


def compare_images(
    root: Path,
    *,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    documents = _load_forensics_documents(root)
    figures: list[dict[str, Any]] = []
    researchers_by_doi: dict[str, set[str]] = defaultdict(set)
    fids_by_doi: dict[str, list[str]] = defaultdict(list)
    for _, doc in documents:
        doi = str(doc.get("doi") or "")
        if doc.get("researcher_id"):
            researchers_by_doi[doi].add(str(doc["researcher_id"]))
        if doc.get("forensics_id"):
            fids_by_doi[doi].append(str(doc["forensics_id"]))
        section = doc.get("image_reuse") or {}
        for figure in section.get("figures", []):
            if figure.get("status") in ("hashed", "exact_only") and figure.get("sha256"):
                figures.append(_figure_item(doc, figure))

    # One paper can be assigned to several faculty members in the same
    # institution. Those are duplicate *assignments* of the same figure, not
    # cross-paper image reuse, so compare each (DOI, URL) pair once.
    unique_figures: dict[tuple[str, str], dict[str, Any]] = {}
    for item in figures:
        key = (str(item.get("doi") or ""), str(item.get("url") or ""))
        unique_figures.setdefault(key, item)
    figures = list(unique_figures.values())

    by_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in figures:
        by_sha[str(item["sha256"])].append(item)
    exact_groups: list[dict[str, Any]] = []
    for sha, items in sorted(by_sha.items()):
        if len(items) < 2:
            continue
        papers = {str(item["doi"]) for item in items}
        researchers = sorted(
            {name for doi in papers for name in researchers_by_doi.get(doi, set())}
        )
        exact_groups.append(
            {
                "sha256": sha,
                "size": len(items),
                "cross_paper": len(papers) > 1,
                "researchers": researchers,
                "items": [_comparison_ref(item) for item in items],
            }
        )

    candidates = [
        item
        for item in figures
        if item.get("status") == "hashed"
        and item.get("phash")
        and item.get("dhash")
        and float(item.get("detail_stddev") or 0) >= limits["min_detail_stddev"]
    ]
    near_pairs: list[dict[str, Any]] = []
    for a, b in combinations(candidates, 2):
        if a["forensics_id"] == b["forensics_id"] or a["doi"] == b["doi"]:
            continue
        match = compare_features(a, b, limits)
        if match:
            near_pairs.append(
                {
                    "a": _comparison_ref(a),
                    "b": _comparison_ref(b),
                    **match,
                }
            )
    near_pairs_total = len(near_pairs)
    near_pairs.sort(
        key=lambda pair: (
            pair["phash_distance"] + pair["dhash_distance"],
            str(pair["a"]["forensics_id"]),
            str(pair["b"]["forensics_id"]),
            str(pair["a"]["label"]),
            str(pair["b"]["label"]),
        )
    )
    near_pairs = near_pairs[:500]

    signals_by_paper: dict[str, dict[str, Any]] = {}
    for _, doc in documents:
        fid = str(doc.get("forensics_id"))
        signals_by_paper[fid] = {
            "researcher_id": doc.get("researcher_id"),
            "doi": doc.get("doi"),
            "title": doc.get("title"),
            "signals": list(doc.get("signals") or []),
            "review_priority": doc.get("review_priority") or "info",
            "cross_paper_signals": [],
        }

    for group in exact_groups:
        if not group["cross_paper"]:
            continue
        for doi in {str(item["doi"]) for item in group["items"]}:
            for fid in fids_by_doi.get(doi, []):
                entry = signals_by_paper.get(fid)
                if entry is not None and "image_exact_duplicate_cross_paper" not in entry["cross_paper_signals"]:
                    entry["cross_paper_signals"].append("image_exact_duplicate_cross_paper")
    for pair in near_pairs:
        for side in ("a", "b"):
            for fid in fids_by_doi.get(str(pair[side]["doi"]), []):
                entry = signals_by_paper.get(fid)
                if entry is not None and "image_near_duplicate_cross_paper" not in entry["cross_paper_signals"]:
                    entry["cross_paper_signals"].append("image_near_duplicate_cross_paper")
    for entry in signals_by_paper.values():
        merged = sorted(set(entry["signals"]) | set(entry["cross_paper_signals"]))
        entry["signals"] = merged
        entry["review_priority"] = _priority(merged)

    by_researcher: dict[str, dict[str, Any]] = {}
    for _, doc in documents:
        rid = str(doc.get("researcher_id"))
        row = by_researcher.setdefault(
            rid,
            {
                "figures": 0,
                "papers": 0,
                "exact_groups": 0,
                "near_pairs": 0,
            },
        )
        row["papers"] += 1
        row["figures"] += len((doc.get("image_reuse") or {}).get("figures", []))
    for group in exact_groups:
        if not group["cross_paper"]:
            continue
        for rid in group["researchers"]:
            if rid in by_researcher:
                by_researcher[rid]["exact_groups"] += 1
    for pair in near_pairs:
        for side in ("a", "b"):
            rid = str(pair[side]["researcher_id"])
            if rid in by_researcher:
                by_researcher[rid]["near_pairs"] += 1

    return {
        "schema_version": "1.0",
        "institution_id": INSTITUTION_ID,
        "generated_at": utcnow(),
        "generator": "paper-data-audit forensics",
        "method": {
            "image_hash": "SHA-256 exact bytes; 64-bit pHash (DCT) and 64-bit dHash when Pillow is available",
            "near_pair_scope": "different papers only; same-paper pairs are in each paper's report",
            "near_pair_caps": {
                "phash_max": limits["phash_max"],
                "dhash_max": limits["dhash_max"],
                "aspect_log_max": limits["aspect_log_max"],
                "min_detail_stddev": limits["min_detail_stddev"],
            },
        },
        "figures_considered": len(figures),
        "figures_hashed": sum(1 for item in figures if item.get("phash")),
        "exact_groups": exact_groups,
        "exact_groups_cross_paper": sum(1 for group in exact_groups if group["cross_paper"]),
        "near_pairs_total": near_pairs_total,
        "near_pairs": near_pairs,
        "by_researcher": dict(sorted(by_researcher.items())),
        "signals_by_paper": signals_by_paper,
    }


def build_forensics_flags(
    root: Path, similarity: dict[str, Any] | None = None
) -> dict[str, Any]:
    root = Path(root)
    if similarity is None:
        signal_path = forensics_base(root) / "image-similarity.json"
        similarity = read_json(signal_path) if signal_path.exists() else {
            "signals_by_paper": {}
        }
    cross_by_paper = similarity.get("signals_by_paper", {})
    documents = _load_forensics_documents(root)
    roster = load_roster(root) or {}
    names = {
        person["id"]: person for person in roster.get("researchers", [])
    }
    by_researcher: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path, doc in documents:
        review = doc.get("human_review") or {}
        if review.get("status") in ("dismissed", "cleared", "rejected"):
            # Machine signal was reviewed and does not support public listing.
            # The per-paper report keeps the machine signal and the review note.
            continue
        rid = str(doc.get("researcher_id"))
        fid = str(doc.get("forensics_id"))
        cross = cross_by_paper.get(fid, {})
        signals = sorted(
            set(doc.get("signals") or []) | set(cross.get("signals") or [])
        )
        by_researcher[rid].append(
            {
                "forensics_id": fid,
                "doi": doc.get("doi"),
                "title": doc.get("title"),
                "journal": doc.get("journal"),
                "year": doc.get("year"),
                "review_priority": cross.get("review_priority") or _priority(signals),
                "signals": signals,
                "forensics_file": str(path.relative_to(root)).replace("\\", "/"),
            }
        )

    priority_order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    entries: list[dict[str, Any]] = []
    for rid, papers in by_researcher.items():
        # The public list is deliberately narrower than the per-paper report:
        # low/info observations (e.g. an ordinary formula or a constant axis
        # column) stay in the JSON reports but do not put a person on a list.
        flagged = [
            paper
            for paper in papers
            if paper["review_priority"] in ("high", "medium")
        ]
        if not flagged:
            continue
        signals = Counter(
            signal for paper in flagged for signal in paper["signals"]
        )
        highest = min(
            (paper["review_priority"] for paper in flagged),
            key=lambda value: priority_order.get(value, 9),
        )
        person = names.get(rid, {})
        entries.append(
            {
                "researcher_id": rid,
                "name_en": person.get("name_en"),
                "name_zh": person.get("name_zh"),
                "status": "machine_signal_review",
                "review_priority": highest,
                "papers_checked": len(papers),
                "papers_flagged": len(flagged),
                "signals": dict(sorted(signals.items())),
                "papers": sorted(
                    flagged,
                    key=lambda paper: (
                        priority_order.get(paper["review_priority"], 9),
                        str(paper.get("doi") or ""),
                    ),
                ),
            }
        )
    entries.sort(
        key=lambda entry: (
            priority_order.get(entry["review_priority"], 9),
            entry["researcher_id"],
        )
    )
    scope_dois: set[str] = set()
    for report_path in iter_report_files(root):
        report = read_json(report_path)
        if not report.get("is_review_article") and report.get("doi"):
            scope_dois.add(str(report["doi"]))
    scope = len(scope_dois)
    scanned = len(
        {str(doc.get("doi")) for _, doc in documents if doc.get("doi")}
    )
    assignments = len(documents)
    scanned_by_researcher = Counter(
        str(doc.get("researcher_id")) for _, doc in documents
    )
    return {
        "schema_version": "1.0",
        "institution_id": INSTITUTION_ID,
        "generated_at": utcnow(),
        "generator": "paper-data-audit forensics",
        "coverage": {
            "papers_scanned": scanned,
            "papers_in_scope": scope,
            "complete": scanned >= scope,
            "scanned_by_researcher": dict(sorted(scanned_by_researcher.items())),
        },
        "status_note": (
            f"Machine triage signals only; not a finding of misconduct. "
            f"Based on {scanned} of {scope} unique non-review target papers scanned "
            f"({assignments} researcher-paper assignments); "
            "incomplete coverage is not evidence of clean or problematic data. "
            "Human review with an evidence bundle is required before any "
            "public watchlist entry."
        ),
        "method": {
            "image_hash": "SHA-256 exact; pHash/dHash near-duplicate triage",
            "supplement_checks": "XLSX/XLSM formulas, hidden sheets/rows/columns, external links, macros and numeric structure",
        },
        "entries": entries,
    }


def build_forensics_outputs(root: Path) -> dict[str, int]:
    root = Path(root)
    similarity = compare_images(root)
    write_json(forensics_base(root) / "image-similarity.json", similarity)
    flags = build_forensics_flags(root, similarity)
    write_json(root / "data" / "lists" / "forensics-flags.json", flags)
    source_data_review = build_source_data_review(root)
    write_json(
        root / "data" / "lists" / "source-data-review.json", source_data_review
    )
    return {
        "figures_considered": similarity["figures_considered"],
        "exact_groups": len(similarity["exact_groups"]),
        "exact_groups_cross_paper": similarity["exact_groups_cross_paper"],
        "near_pairs_total": similarity["near_pairs_total"],
        "near_pairs_written": len(similarity["near_pairs"]),
        "flagged_researchers": len(flags["entries"]),
        "source_data_papers": source_data_review["coverage"]["papers_with_source_data"],
    }


def build_source_data_review(root: Path) -> dict[str, Any]:
    """Build an explicit, complete queue of papers with publisher Source Data.

    This is a prioritisation aid, not a suspicion list: every paper with a
    Source Data label is included, whether or not any machine signal fired.
    """
    root = Path(root)
    documents = _load_forensics_documents(root)
    roster = load_roster(root) or {}
    names = {
        person["id"]: person for person in roster.get("researchers", [])
    }
    priority_order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    entries: list[dict[str, Any]] = []
    source_dois: set[str] = set()
    scope_dois: set[str] = set()
    scanned_dois: set[str] = set()
    totals = {
        "files_found": 0,
        "files_inspected": 0,
        "files_skipped": 0,
        "files_failed": 0,
    }
    flagged_dois: set[str] = set()
    for path, doc in documents:
        doi = str(doc.get("doi") or "")
        if doi:
            scanned_dois.add(doi)
        section = doc.get("source_data") or {}
        found = int(section.get("files_found") or 0)
        if found <= 0:
            continue
        if doi:
            source_dois.add(doi)
        for key in totals:
            totals[key] += int(section.get(key) or 0)
        signals = sorted(set(section.get("signals") or []))
        priority = _priority(signals)
        if priority in ("high", "medium") and doi:
            flagged_dois.add(doi)
        rid = str(doc.get("researcher_id"))
        person = names.get(rid, {})
        entries.append(
            {
                "forensics_id": doc.get("forensics_id"),
                "researcher_id": rid,
                "name_en": person.get("name_en"),
                "name_zh": person.get("name_zh"),
                "doi": doc.get("doi"),
                "title": doc.get("title"),
                "journal": doc.get("journal"),
                "year": doc.get("year"),
                "review_priority": priority,
                "signals": signals,
                "source_data_files": found,
                "source_data_inspected": int(section.get("files_inspected") or 0),
                "source_data_skipped": int(section.get("files_skipped") or 0),
                "source_data_failed": int(section.get("files_failed") or 0),
                "forensics_file": str(path.relative_to(root)).replace("\\", "/"),
            }
        )
    entries.sort(
        key=lambda entry: (
            priority_order.get(entry["review_priority"], 9),
            entry["researcher_id"],
            str(entry.get("doi") or ""),
        )
    )
    for report_path in iter_report_files(root):
        report = read_json(report_path)
        if not report.get("is_review_article") and report.get("doi"):
            scope_dois.add(str(report["doi"]))
    scope = len(scope_dois)
    scanned = len(scanned_dois)
    return {
        "schema_version": "1.0",
        "institution_id": INSTITUTION_ID,
        "generated_at": utcnow(),
        "generator": "paper-data-audit forensics",
        "coverage": {
            "papers_scanned": scanned,
            "papers_in_scope": scope,
            "complete": scanned >= scope,
            "papers_with_source_data": len(source_dois),
            "source_data_files_found": totals["files_found"],
            "source_data_files_inspected": totals["files_inspected"],
            "source_data_files_skipped": totals["files_skipped"],
            "source_data_files_failed": totals["files_failed"],
            "source_data_papers_with_high_or_medium": len(flagged_dois),
        },
        "status_note": (
            "Prioritised review queue of papers whose publisher page labels "
            "Source Data files. Every such paper is included, including papers "
            "with no machine signal; inclusion is not suspicion. Source Data is "
            "emphasised because it is the most direct place to check leftover "
            "formulas, generated values and repeated blocks. Human review with "
            "an evidence bundle is required before any public watchlist entry."
        ),
        "method": {
            "selection": "publisher label contains 'Source Data'",
            "scope": "papers with at least one labelled Source Data file, all priorities",
            "priority": "highest signal on Source Data inspection (high/medium/low/info)",
        },
        "entries": entries,
    }
