from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .lists import load_lists
from .util import read_json, sha256_file

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return False


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if not ref:
        return schema
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref: {ref}")
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def validate(
    instance: Any,
    schema: dict[str, Any],
    root_schema: dict[str, Any] | None = None,
    path: str = "$",
) -> list[str]:
    root = root_schema or schema
    schema = _resolve(schema, root)
    errors: list[str] = []

    expected = schema.get("type")
    if expected:
        options = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(instance, t) for t in options):
            return [f"{path}: expected {'|'.join(options)}, got {type(instance).__name__}"]

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} not in enum")
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: does not match pattern {schema['pattern']}")
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, item in enumerate(instance):
                errors.extend(validate(item, schema["items"], root, f"{path}[{i}]"))
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required property {key!r}")
        props = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(validate(value, props[key], root, f"{path}.{key}"))
            elif additional is False:
                errors.append(f"{path}: unexpected property {key!r}")
            elif isinstance(additional, dict):
                errors.extend(validate(value, additional, root, f"{path}.{key}"))
    for sub in schema.get("allOf", []):
        errors.extend(validate(instance, sub, root, path))
    if "anyOf" in schema:
        if not any(not validate(instance, s, root, path) for s in schema["anyOf"]):
            errors.append(f"{path}: does not match anyOf")
    if "oneOf" in schema:
        matches = sum(not validate(instance, s, root, path) for s in schema["oneOf"])
        if matches != 1:
            errors.append(f"{path}: matches {matches} oneOf branches")
    return errors


def load_schema(name: str) -> dict[str, Any]:
    return read_json(SCHEMA_DIR / name)


def _validate_evidence_bundle(
    root: Path, entry: dict[str, Any], errors: list[str]
) -> None:
    bundle = entry.get("evidence_bundle")
    if not isinstance(bundle, str) or not bundle:
        return
    bundle_dir = (root / bundle).resolve()
    try:
        bundle_dir.relative_to(root.resolve())
    except ValueError:
        errors.append(f"watchlist {entry.get('id')}: evidence bundle escapes repo")
        return
    if not bundle_dir.is_dir():
        errors.append(f"watchlist {entry.get('id')}: missing bundle {bundle}")
        return
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.exists():
        errors.append(f"watchlist {entry.get('id')}: missing manifest.json")
        return
    manifest = read_json(manifest_path)
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        errors.append(f"watchlist {entry.get('id')}: manifest has no files")
        return
    for item in files:
        rel = str(item.get("path", "")).replace("\\", "/")
        target = (bundle_dir / rel).resolve()
        try:
            target.relative_to(bundle_dir)
        except ValueError:
            errors.append(f"watchlist {entry.get('id')}: manifest path escapes bundle")
            continue
        if not target.is_file():
            errors.append(f"watchlist {entry.get('id')}: missing evidence file {rel}")
            continue
        expected = item.get("sha256")
        if not expected or sha256_file(target) != expected:
            errors.append(f"watchlist {entry.get('id')}: sha256 mismatch for {rel}")
    for ref in [r for c in entry.get("claims", []) for r in c.get("evidence_refs", [])]:
        target = (bundle_dir / ref).resolve()
        try:
            target.relative_to(bundle_dir)
        except ValueError:
            errors.append(f"watchlist {entry.get('id')}: claim ref escapes bundle")
            continue
        if not target.is_file():
            errors.append(f"watchlist {entry.get('id')}: missing claim evidence {ref}")


def validate_repository(root: Path | str) -> list[str]:
    root = Path(root)
    errors: list[str] = []
    roster_schema = load_schema("institution-roster.schema.json")
    report_schema = load_schema("report.schema.json")
    summary_schema = load_schema("summary.schema.json")
    watch_schema = load_schema("watchlist.schema.json")
    forensics_schema = load_schema("forensics.schema.json")
    similarity_schema = load_schema("image-similarity.schema.json")
    flags_schema = load_schema("forensics-flags.schema.json")
    source_data_schema = load_schema("source-data-review.schema.json")

    # Never publish credentials that may have been captured in request metadata.
    for path in sorted((root / "data").rglob("*.json")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if re.search(r"[?&]api_key=", text) or "OPENALEX_API_KEY=" in text:
            errors.append(
                f"{path}: looks like it contains an API key (remove the credential "
                "from data files before publishing)"
            )

    roster_paths = sorted((root / "data" / "institutions").glob("*/roster.json"))
    if not roster_paths:
        errors.append("no institution roster found")
    people: dict[str, dict[str, Any]] = {}
    for path in roster_paths:
        try:
            roster = read_json(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: cannot read JSON ({exc})")
            continue
        for err in validate(roster, roster_schema):
            errors.append(f"{path}: {err}")
        researchers = roster.get("researchers", [])
        if roster.get("count") != len(researchers):
            errors.append(f"{path}: count does not match researchers length")
        seen: set[str] = set()
        for person in researchers:
            rid = person.get("id")
            if rid in seen:
                errors.append(f"{path}: duplicate researcher id {rid}")
            seen.add(rid)
            people[rid] = person

    reports: dict[str, list[dict[str, Any]]] = {}
    seen_report_ids: set[str] = set()
    seen_doi_per_person: set[tuple[str, str]] = set()
    for path in sorted((root / "data" / "reports").glob("**/*.json")):
        try:
            report = read_json(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: cannot read JSON ({exc})")
            continue
        for err in validate(report, report_schema):
            errors.append(f"{path}: {err}")
        rid = report.get("researcher_id")
        if rid not in people:
            errors.append(f"{path}: unknown researcher_id {rid!r}")
        if report.get("report_id") in seen_report_ids:
            errors.append(f"{path}: duplicate report_id")
        seen_report_ids.add(report.get("report_id"))
        key = (rid, report.get("doi"))
        if key in seen_doi_per_person:
            errors.append(f"{path}: duplicate DOI for researcher")
        seen_doi_per_person.add(key)
        reports.setdefault(rid, []).append(report)
        if not report.get("is_nature_portfolio"):
            errors.append(f"{path}: report is not a Nature Portfolio paper")
        if report.get("paper_status") == "verified_public":
            classification = report.get("data_availability", {}).get("classification")
            if classification != "public_repository":
                errors.append(
                    f"{path}: verified_public requires public_repository classification"
                )

    for path in sorted((root / "data" / "summaries").glob("*/*.json")):
        try:
            summary = read_json(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: cannot read JSON ({exc})")
            continue
        for err in validate(summary, summary_schema):
            errors.append(f"{path}: {err}")
        rid = summary.get("researcher_id")
        if rid not in people:
            errors.append(f"{path}: unknown researcher_id {rid!r}")
            continue
        person_reports = reports.get(rid, [])
        target = [r for r in person_reports if not r.get("is_review_article")]
        counts = Counter(r.get("paper_status") for r in target)
        expected = {
            "reports_total": len(person_reports),
            "target_papers": len(target),
            "review_papers": len(person_reports) - len(target),
            "verified_public": counts.get("verified_public", 0),
            "controlled_access": counts.get("controlled_access", 0),
            "not_applicable": counts.get("not_applicable", 0),
            "needs_review": counts.get("needs_review", 0),
            "not_checked": counts.get("not_checked", 0),
            "unverified": counts.get("unverified", 0),
            "supplementary_only": counts.get("supplementary_only", 0),
            "retracted": counts.get("retracted", 0),
        }
        for field, value in expected.items():
            if summary.get(field) != value:
                errors.append(
                    f"{path}: {field}={summary.get(field)} but reports give {value}"
                )

    lists = load_lists(root)
    for key in (
        "whitelist",
        "transparency_flags",
        "official_actions",
        "insufficient_information",
        "no_target_papers",
        "unresolved_authors",
    ):
        for entry in lists[key]:
            if entry.get("researcher_id") not in people:
                errors.append(f"lists/{key}: unknown researcher {entry.get('researcher_id')}")

    for path in sorted((root / "data" / "watchlist").glob("*.json")):
        try:
            entry = read_json(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: cannot read JSON ({exc})")
            continue
        for err in validate(entry, watch_schema):
            errors.append(f"{path}: {err}")
        if entry.get("researcher_id") not in people:
            errors.append(f"{path}: unknown researcher_id")
        _validate_evidence_bundle(root, entry, errors)

    # -- forensic triage (machine signals, never a misconduct finding) ----
    forensics_ids: set[str] = set()
    for path in sorted((root / "data" / "forensics").glob("*/*/*.json")):
        try:
            document = read_json(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: cannot read JSON ({exc})")
            continue
        for err in validate(document, forensics_schema):
            errors.append(f"{path}: {err}")
        rid = document.get("researcher_id")
        if rid not in people:
            errors.append(f"{path}: unknown researcher_id {rid!r}")
        fid = document.get("forensics_id")
        if fid in forensics_ids:
            errors.append(f"{path}: duplicate forensics_id {fid!r}")
        forensics_ids.add(fid)
        if fid not in seen_report_ids:
            errors.append(f"{path}: forensics_id {fid!r} has no matching report")
        if rid in reports and fid is None:
            errors.append(f"{path}: missing forensics_id")

    for path in sorted((root / "data" / "forensics").glob("*/image-similarity.json")):
        try:
            similarity = read_json(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: cannot read JSON ({exc})")
            continue
        for err in validate(similarity, similarity_schema):
            errors.append(f"{path}: {err}")
        for fid in (similarity.get("signals_by_paper") or {}):
            if fid not in forensics_ids:
                errors.append(f"{path}: signals_by_paper references unknown {fid!r}")

    flags_path = root / "data" / "lists" / "forensics-flags.json"
    if flags_path.exists():
        try:
            flags = read_json(flags_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{flags_path}: cannot read JSON ({exc})")
            flags = None
        if isinstance(flags, dict):
            for err in validate(flags, flags_schema):
                errors.append(f"{flags_path}: {err}")
            for entry in flags.get("entries", []):
                rid = entry.get("researcher_id")
                if rid not in people:
                    errors.append(f"{flags_path}: unknown researcher {rid!r}")
                papers = entry.get("papers", [])
                if entry.get("papers_flagged") != len(papers):
                    errors.append(
                        f"{flags_path}: {rid} papers_flagged does not match papers length"
                    )
                counts = Counter(
                    signal
                    for paper in papers
                    for signal in paper.get("signals", [])
                )
                if entry.get("signals") != dict(sorted(counts.items())):
                    errors.append(
                        f"{flags_path}: {rid} signal counts do not match its papers"
                    )
                for paper in papers:
                    if paper.get("forensics_id") not in forensics_ids:
                        errors.append(
                            f"{flags_path}: {rid} references unknown forensics "
                            f"{paper.get('forensics_id')!r}"
                        )
                    if paper.get("forensics_id") not in seen_report_ids:
                        errors.append(
                            f"{flags_path}: {rid} references unknown report "
                            f"{paper.get('forensics_id')!r}"
                        )

    source_review_path = root / "data" / "lists" / "source-data-review.json"
    if source_review_path.exists():
        try:
            review = read_json(source_review_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{source_review_path}: cannot read JSON ({exc})")
            review = None
        if isinstance(review, dict):
            for err in validate(review, source_data_schema):
                errors.append(f"{source_review_path}: {err}")
            entries = review.get("entries", [])
            coverage = review.get("coverage", {})
            review_dois = {
                str(entry.get("doi")) for entry in entries if entry.get("doi")
            }
            if coverage.get("papers_with_source_data") != len(review_dois):
                errors.append(
                    f"{source_review_path}: papers_with_source_data does not "
                    "match the unique DOIs in entries"
                )
            for field, entry_field in (
                ("source_data_files_found", "source_data_files"),
                ("source_data_files_inspected", "source_data_inspected"),
                ("source_data_files_skipped", "source_data_skipped"),
                ("source_data_files_failed", "source_data_failed"),
            ):
                observed = sum(
                    int(entry.get(entry_field) or 0) for entry in entries
                )
                if coverage.get(field) != observed:
                    errors.append(
                        f"{source_review_path}: {field} does not match entries"
                    )
            for entry in entries:
                rid = entry.get("researcher_id")
                if rid not in people:
                    errors.append(
                        f"{source_review_path}: unknown researcher {rid!r}"
                    )
                if entry.get("forensics_id") not in forensics_ids:
                    errors.append(
                        f"{source_review_path}: unknown forensics "
                        f"{entry.get('forensics_id')!r}"
                    )

    return errors
