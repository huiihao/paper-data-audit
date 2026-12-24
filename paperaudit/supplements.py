"""Supplementary-file inspection for Nature Portfolio articles.

The high-value check is an XLSX/XLSM workbook that still contains volatile
random-number formulas (for example RAND or RANDBETWEEN), or otherwise
reveals the machinery used to produce submitted values.  Formula text is
read directly from the OOXML package with the standard library; no macro is
executed and no workbook is opened by Excel.

Ordinary formulas, hidden rows and external links are recorded as lower
priority context because they are also common in legitimate source data.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from .http import BROWSER_UA, FetchError, HttpClient, PayloadTooLarge
from .numeric import MAX_REPEATED_BLOCKS, analyze_series, find_cross_column_blocks

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

RNG_FUNCTIONS = {
    "RAND",
    "RANDBETWEEN",
    "RANDARRAY",
    "RANDOM",
    "RANDOMBETWEEN",
    "RANDNORM",
    "RANDPOISSON",
    "RANDEXP",
    "RANDNORMAL",
}

INSPECTABLE_KINDS = {"xlsx", "xlsm", "csv", "tsv"}
DOWNLOADEABLE_KINDS = INSPECTABLE_KINDS | {"xls"}
XLSX_KINDS = {"xlsx", "xlsm"}

MAX_UNCOMPRESSED_XLSX = 512 * 1024 * 1024
MAX_ZIP_MEMBER = 128 * 1024 * 1024
MAX_SHEET_XML = 64 * 1024 * 1024
MAX_CSV_ROWS = 5000
MAX_NUMERIC_CELLS_PER_SHEET = 5000
MAX_NUMERIC_FINDINGS = 40


def _doi_suffix(doi: str) -> str:
    value = (doi or "").strip().lower()
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value)
    if not value.startswith("10.1038/"):
        return ""
    return value[len("10.1038/") :]


def supplement_kind(filename: str) -> str:
    lower = filename.lower()
    for ext in (
        "xlsx",
        "xlsm",
        "xls",
        "csv",
        "tsv",
        "pdf",
        "docx",
        "doc",
        "zip",
        "mov",
        "mp4",
        "avi",
        "tif",
        "tiff",
        "txt",
    ):
        if lower.endswith("." + ext):
            return ext
    return "other"


def extract_supplements(html: str, doi: str) -> list[dict[str, Any]]:
    """Extract static-content MOESM links for this article."""
    suffix = _doi_suffix(doi)
    if not suffix or not html:
        return []
    found: dict[str, dict[str, Any]] = {}
    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html, re.I | re.S):
        attrs: dict[str, str] = {}
        for attr in re.finditer(
            r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>`]+))""",
            match.group(1),
        ):
            value = attr.group(2) or attr.group(3) or attr.group(4) or ""
            attrs[attr.group(1).lower()] = (
                value.replace("&amp;", "&").strip()
            )
        href = attrs.get("href") or ""
        if not href:
            continue
        url = urllib.parse.urljoin("https://www.nature.com", href)
        parts = urllib.parse.urlsplit(url)
        if parts.netloc.lower() != "static-content.springer.com":
            continue
        path = urllib.parse.unquote(parts.path)
        media = re.search(
            r"/esm/art:10\.1038/([^/]+)/MediaObjects/([^/]+)$", path, re.I
        )
        if not media or media.group(1).lower() != suffix:
            continue
        filename = media.group(2)
        label = re.sub(r"<[^>]+>", " ", match.group(2))
        label = re.sub(r"\s+", " ", label).strip()
        kind = supplement_kind(filename)
        found.setdefault(
            url,
            {
                "url": url,
                "label": label,
                "filename": filename,
                "kind": kind,
                "inspectable": kind in INSPECTABLE_KINDS,
            },
        )
    return list(found.values())


# ---------------------------------------------------------------------------
# OOXML helpers
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(element: ET.Element, name: str) -> ET.Element | None:
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _parse_xml(raw: bytes, *, what: str) -> ET.Element:
    head = raw[:200_000].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise ValueError(f"{what}: XML entity declarations are not accepted")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"{what}: {exc}") from exc


def _safe_member(zf: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise ValueError(f"missing package member {name}") from exc
    if info.file_size > MAX_ZIP_MEMBER:
        raise ValueError(f"package member {name} is too large")
    return zf.read(name)


def _resolve_sheet_target(target: str) -> str:
    target = target.replace("\\", "/")
    if target.startswith("/"):
        path = target.lstrip("/")
    else:
        path = posixpath.join("xl", target)
    path = posixpath.normpath(path)
    if not path.startswith("xl/") or ".." in path.split("/"):
        raise ValueError(f"sheet target escapes workbook directory: {target}")
    return path


def _function_names(formula: str) -> list[str]:
    names: list[str] = []
    for match in re.finditer(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\(", formula):
        name = match.group(1).upper()
        for prefix in ("_XLFN._XLWS.", "_XLFN.", "_XLWS."):
            if name.startswith(prefix):
                name = name[len(prefix) :]
                break
        names.append(name)
    return names


def _cell_column(reference: str) -> str | None:
    match = re.match(r"([A-Z]+)\d+", reference or "")
    return match.group(1) if match else None


_SHEET_PREFIX_RE = re.compile(r"(?:'[^']+'|[A-Za-z_][A-Za-z0-9_.]*)!")
_CELL_REFERENCE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\$?[A-Z]{1,3}\$?[0-9]+)(?![A-Za-z0-9_])"
)
_FORMULA_TOKEN_RE = re.compile(
    r"__REF__|[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|[+\-*/^()\s]"
)


def _simple_derived_formula(
    formula: str, function_names: list[str]
) -> dict[str, str] | None:
    """Recognise a formula that simply derives one cell from one other cell.

    Examples: ``A1``, ``B3=A1+0.3`` (stored as ``A1+0.3``), ``A1*2``,
    ``(A1-1)/4``. Functions, ranges, strings and multiple references are
    deliberately excluded: those are common in legitimate calculation sheets
    and are already listed as ordinary formula residue.
    """
    text = (formula or "").strip()
    if not text or function_names or '"' in text or ":" in text:
        return None
    cleaned = _SHEET_PREFIX_RE.sub("", text)
    references = _CELL_REFERENCE_RE.findall(cleaned)
    if len(references) != 1:
        return None
    masked = _CELL_REFERENCE_RE.sub("__REF__", cleaned).strip()
    if "__REF__" not in masked:
        return None
    if "".join(_FORMULA_TOKEN_RE.findall(masked)) != masked:
        return None
    if masked == "__REF__":
        kind = "direct_reference"
    elif any(operator in masked for operator in "+-*/^"):
        kind = "single_reference_arithmetic"
    else:
        return None
    return {"source_cell": references[0].replace("$", ""), "kind": kind}


def _hidden(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "on", "yes")


def inspect_xlsx(data: bytes) -> dict[str, Any]:
    """Inspect an OOXML workbook. Raises ValueError on unreadable input."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("not a ZIP/OOXML workbook") from exc

    with zf:
        infos = zf.infolist()
        total_uncompressed = sum(info.file_size for info in infos if not info.is_dir())
        if total_uncompressed > MAX_UNCOMPRESSED_XLSX:
            raise ValueError(
                f"workbook expands to {total_uncompressed} bytes, over the inspection limit"
            )
        if any(info.flag_bits & 0x1 for info in infos):
            raise ValueError("encrypted workbook is not supported")
        names = {info.filename for info in infos}
        if "xl/workbook.xml" not in names:
            raise ValueError("workbook part xl/workbook.xml is missing")

        workbook = _parse_xml(_safe_member(zf, "xl/workbook.xml"), what="workbook")
        rels: dict[str, str] = {}
        rels_name = "xl/_rels/workbook.xml.rels"
        if rels_name in names:
            rels_root = _parse_xml(
                _safe_member(zf, rels_name), what="workbook relationships"
            )
            for rel in rels_root:
                if _local(rel.tag) != "Relationship":
                    continue
                if (rel.get("TargetMode") or "").lower() == "external":
                    continue
                rel_id = rel.get("Id")
                target = rel.get("Target")
                if rel_id and target:
                    rels[rel_id] = target

        sheets_element = _child(workbook, "sheets")
        sheet_defs: list[tuple[str, str, str | None]] = []
        if sheets_element is not None:
            for index, sheet in enumerate(sheets_element, start=1):
                name = sheet.get("name") or f"Sheet{index}"
                state = sheet.get("state") or "visible"
                rel_id = None
                for key, value in sheet.attrib.items():
                    if _local(key) == "id":
                        rel_id = value
                        break
                sheet_defs.append((name, state, rels.get(rel_id) if rel_id else None))
        if not sheet_defs:
            raise ValueError("workbook declares no worksheets")

        has_macros = "xl/vbaProject.bin" in names
        external_links = sum(
            1
            for name in names
            if re.fullmatch(r"xl/externalLinks/externalLink\d+\.xml", name)
        )
        defined_names = 0
        defined = _child(workbook, "definedNames")
        if defined is not None:
            defined_names = sum(
                1 for item in defined if _local(item.tag) == "definedName"
            )

        formula_cells = 0
        rng_formula_cells = 0
        derived_formula_cells = 0
        rng_functions: dict[str, int] = {}
        formula_functions: dict[str, int] = {}
        rng_samples: list[dict[str, Any]] = []
        formula_samples: list[dict[str, Any]] = []
        derived_formula_samples: list[dict[str, Any]] = []
        hidden_rows_total = 0
        hidden_columns_total = 0
        hidden_sheets: list[str] = []
        sheet_summaries: list[dict[str, Any]] = []
        numeric_findings: list[dict[str, Any]] = []
        protected_sheets: list[str] = []
        notes: list[str] = []
        numeric_checked_total = 0

        for position, (name, state, target) in enumerate(sheet_defs, start=1):
            if not target:
                target = f"xl/worksheets/sheet{position}.xml"
            sheet_path = _resolve_sheet_target(target)
            if sheet_path not in names:
                notes.append(f"sheet {name!r}: part missing ({sheet_path})")
                continue
            raw = _safe_member(zf, sheet_path)
            if len(raw) > MAX_SHEET_XML:
                raise ValueError(f"worksheet {name!r} XML is too large")
            root = _parse_xml(raw, what=f"worksheet {name}")
            if state != "visible":
                hidden_sheets.append(name)
            if _child(root, "sheetProtection") is not None:
                protected_sheets.append(name)

            hidden_rows = 0
            hidden_cols: set[int] = set()
            for col in root.iter():
                if _local(col.tag) != "col" or not _hidden(col.get("hidden")):
                    continue
                try:
                    start = int(col.get("min", "0"))
                    end = int(col.get("max", "0"))
                except ValueError:
                    continue
                if start > 0 and end >= start:
                    hidden_cols.update(range(start, min(end, start + 2000) + 1))

            sheet_formula_cells = 0
            sheet_rng_cells = 0
            sheet_derived_cells = 0
            sheet_numeric_columns: dict[str, list[Any]] = {}
            numeric_cells_seen = 0
            for row in root.iter():
                if _local(row.tag) != "row":
                    continue
                if _hidden(row.get("hidden")):
                    hidden_rows += 1
                for cell in row:
                    if _local(cell.tag) != "c":
                        continue
                    reference = cell.get("r") or ""
                    formula_el = _child(cell, "f")
                    value_el = _child(cell, "v")
                    if formula_el is not None:
                        sheet_formula_cells += 1
                        formula_text = (formula_el.text or "").strip()
                        if formula_text:
                            names_in_formula = _function_names(formula_text)
                            for function in names_in_formula:
                                formula_functions[function] = (
                                    formula_functions.get(function, 0) + 1
                                )
                            rng_hits = sorted(
                                {fn for fn in names_in_formula if fn in RNG_FUNCTIONS}
                            )
                            cached = (value_el.text or "").strip() if value_el is not None else ""
                            derived = None
                            if not rng_hits:
                                derived = _simple_derived_formula(
                                    formula_text, names_in_formula
                                )
                            if rng_hits:
                                sheet_rng_cells += 1
                                for function in rng_hits:
                                    rng_functions[function] = (
                                        rng_functions.get(function, 0) + 1
                                    )
                                if len(rng_samples) < 100:
                                    rng_samples.append(
                                        {
                                            "sheet": name,
                                            "cell": reference,
                                            "formula": formula_text[:300],
                                            "cached_value": cached[:120],
                                        }
                                    )
                            else:
                                if derived is not None:
                                    sheet_derived_cells += 1
                                    if len(derived_formula_samples) < 50:
                                        derived_formula_samples.append(
                                            {
                                                "sheet": name,
                                                "cell": reference,
                                                "formula": formula_text[:300],
                                                "cached_value": cached[:120],
                                                "source_cell": derived["source_cell"],
                                                "kind": derived["kind"],
                                            }
                                        )
                                if len(formula_samples) < 30:
                                    formula_samples.append(
                                        {
                                            "sheet": name,
                                            "cell": reference,
                                            "formula": formula_text[:300],
                                            "cached_value": cached[:120],
                                        }
                                    )
                        continue
                    if cell.get("t") not in (None, "", "n") or value_el is None:
                        continue
                    value_text = (value_el.text or "").strip()
                    if not value_text:
                        continue
                    try:
                        number = float(value_text)
                    except ValueError:
                        continue
                    if not math.isfinite(number):
                        continue
                    column = _cell_column(reference)
                    if column and numeric_cells_seen < MAX_NUMERIC_CELLS_PER_SHEET:
                        sheet_numeric_columns.setdefault(column, []).append(value_text)
                        numeric_cells_seen += 1

            formula_cells += sheet_formula_cells
            rng_formula_cells += sheet_rng_cells
            derived_formula_cells += sheet_derived_cells
            hidden_rows_total += hidden_rows
            hidden_columns_total += len(hidden_cols)
            sheet_findings = 0
            for column in sorted(sheet_numeric_columns):
                findings = analyze_series(sheet_numeric_columns[column])
                numeric_checked_total += 1
                for finding in findings:
                    if len(numeric_findings) >= MAX_NUMERIC_FINDINGS:
                        break
                    numeric_findings.append(
                        {
                            "sheet": name,
                            "column": column,
                            **finding,
                        }
                    )
                    sheet_findings += 1
            remaining = max(0, MAX_NUMERIC_FINDINGS - len(numeric_findings))
            if remaining and len(sheet_numeric_columns) >= 2:
                cross_findings = find_cross_column_blocks(
                    sheet_numeric_columns,
                    max_findings=min(MAX_REPEATED_BLOCKS, remaining),
                )
                for finding in cross_findings:
                    numeric_findings.append({"sheet": name, **finding})
                    sheet_findings += 1
            sheet_summaries.append(
                {
                    "name": name,
                    "state": state,
                    "formula_cells": sheet_formula_cells,
                    "rng_formula_cells": sheet_rng_cells,
                    "derived_formula_cells": sheet_derived_cells,
                    "hidden_rows": hidden_rows,
                    "hidden_columns": len(hidden_cols),
                    "numeric_columns_checked": len(sheet_numeric_columns),
                    "numeric_findings": sheet_findings,
                    "protected": name in protected_sheets,
                }
            )

        signals: list[str] = []
        numeric_kinds = {str(item.get("kind")) for item in numeric_findings}
        if rng_formula_cells:
            signals.append("supplement_formula_rng")
        if derived_formula_cells:
            signals.append("supplement_formula_derived_values")
        if formula_cells:
            signals.append("supplement_formula_present")
        if hidden_sheets:
            signals.append("supplement_hidden_sheets")
        if hidden_rows_total or hidden_columns_total:
            signals.append("supplement_hidden_rows_columns")
        if external_links:
            signals.append("supplement_external_links")
        if has_macros:
            signals.append("supplement_macro_enabled")
        if numeric_findings:
            signals.append("supplement_numeric_anomalies")
        if "repeated_value_block" in numeric_kinds:
            signals.append("supplement_repeated_value_blocks")
        if numeric_kinds & {"terminal_digit_bias", "benford_leading_digit_bias"}:
            signals.append("supplement_digit_bias")

        top_functions = sorted(
            formula_functions.items(), key=lambda item: (-item[1], item[0])
        )[:60]
        return {
            "sheets": sheet_summaries,
            "sheet_count": len(sheet_summaries),
            "formula_cells": formula_cells,
            "rng_formula_cells": rng_formula_cells,
            "derived_formula_cells": derived_formula_cells,
            "rng_functions": dict(sorted(rng_functions.items())),
            "formula_functions": dict(top_functions),
            "rng_samples": rng_samples,
            "formula_samples": formula_samples,
            "derived_formula_samples": derived_formula_samples,
            "hidden_sheets": hidden_sheets,
            "hidden_rows": hidden_rows_total,
            "hidden_columns": hidden_columns_total,
            "external_links": external_links,
            "has_macros": has_macros,
            "defined_names": defined_names,
            "protected_sheets": protected_sheets,
            "numeric_columns_checked": numeric_checked_total,
            "numeric_findings": numeric_findings,
            "signals": signals,
            "notes": notes,
        }


# ---------------------------------------------------------------------------
# CSV/TSV and download orchestration
# ---------------------------------------------------------------------------


def _to_number(value: str) -> float | None:
    text = (value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def inspect_csv(data: bytes, delimiter: str | None = None) -> dict[str, Any]:
    text = None
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    if text is None:
        raise ValueError("cannot decode delimited text")
    if delimiter is None:
        first_line = text.splitlines()[0] if text.splitlines() else ""
        delimiter = "\t" if first_line.count("\t") > first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[str]] = []
    for index, row in enumerate(reader):
        if index >= MAX_CSV_ROWS:
            break
        rows.append(row)
    if not rows:
        return {
            "rows": 0,
            "columns": 0,
            "numeric_columns_checked": 0,
            "numeric_findings": [],
            "notes": ["empty table"],
            "signals": [],
        }
    width = max(len(row) for row in rows)
    first = rows[0] if rows else []
    nonempty_first = [value for value in first if value.strip()]
    first_numeric = sum(1 for value in nonempty_first if _to_number(value) is not None)
    has_header = bool(nonempty_first) and first_numeric < len(nonempty_first) * 0.8
    header = first if has_header else [f"col_{i + 1}" for i in range(width)]
    data_rows = rows[1:] if has_header else rows
    findings: list[dict[str, Any]] = []
    checked = 0
    for column_index in range(width):
        label = header[column_index] if column_index < len(header) else f"col_{column_index + 1}"
        values: list[Any] = []
        nonempty = 0
        for row in data_rows:
            if column_index >= len(row):
                continue
            value = row[column_index]
            if not value.strip():
                continue
            nonempty += 1
            number = _to_number(value)
            if number is not None:
                values.append(value.strip())
        if nonempty < 8 or len(values) < 8 or len(values) < nonempty * 0.8:
            continue
        checked += 1
        for finding in analyze_series(values):
            if len(findings) < MAX_NUMERIC_FINDINGS:
                findings.append({"column": label, **finding})
    numeric_kinds = {str(item.get("kind")) for item in findings}
    signals = ["supplement_numeric_anomalies"] if findings else []
    if "repeated_value_block" in numeric_kinds:
        signals.append("supplement_repeated_value_blocks")
    if numeric_kinds & {"terminal_digit_bias", "benford_leading_digit_bias"}:
        signals.append("supplement_digit_bias")
    return {
        "rows": len(data_rows),
        "columns": width,
        "numeric_columns_checked": checked,
        "numeric_findings": findings,
        "notes": ["header row used"] if has_header else ["no header row detected"],
        "signals": signals,
    }


def _base_file(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "url": item.get("url"),
        "label": item.get("label"),
        "filename": item.get("filename"),
        "kind": item.get("kind"),
        "status": "skipped_type",
        "sha256": None,
        "bytes": None,
        "error": None,
        "inspection": None,
    }


def inspect_supplement(
    client: HttpClient,
    item: dict[str, Any],
    *,
    max_bytes: int = 60_000_000,
) -> dict[str, Any]:
    record = _base_file(item)
    kind = str(item.get("kind") or "other")
    if kind not in DOWNLOADEABLE_KINDS:
        return record
    try:
        data = client.get(
            str(item.get("url") or ""),
            headers={"User-Agent": BROWSER_UA},
            accept="*/*",
            max_bytes=max_bytes,
        )
        record["sha256"] = hashlib.sha256(data).hexdigest()
        record["bytes"] = len(data)
    except PayloadTooLarge as exc:
        record["status"] = "too_large"
        record["error"] = str(exc)
        return record
    except FetchError as exc:
        record["status"] = "download_failed"
        record["error"] = str(exc)
        return record
    except Exception as exc:  # noqa: BLE001
        record["status"] = "download_failed"
        record["error"] = f"{type(exc).__name__}: {exc}"
        return record

    if kind == "xls":
        record["status"] = "unsupported_format"
        record["error"] = "legacy .xls is not parsed; use the original file and inspect manually"
        return record
    try:
        if kind in XLSX_KINDS:
            inspection = inspect_xlsx(data)
            record["status"] = "inspected"
        elif kind in ("csv", "tsv"):
            inspection = inspect_csv(data, "\t" if kind == "tsv" else ",")
            record["status"] = "inspected"
        else:
            record["status"] = "skipped_type"
            return record
    except Exception as exc:  # noqa: BLE001 - parsing failures belong in report
        record["status"] = "parse_error"
        record["error"] = f"{type(exc).__name__}: {exc}"
        return record
    record["inspection"] = inspection
    return record

def inspect_supplements(
    client: HttpClient,
    html: str | None,
    doi: str,
    *,
    max_bytes: int = 60_000_000,
) -> dict[str, Any]:
    if html is None:
        return {
            "status": "not_checked",
            "files_found": 0,
            "files_inspected": 0,
            "files_skipped": 0,
            "files_failed": 0,
            "files": [],
            "signals": [],
            "notes": ["article page was not available"],
        }
    items = extract_supplements(html, doi)
    records = [
        inspect_supplement(client, item, max_bytes=max_bytes) for item in items
    ]
    inspectable = [item for item in items if item["kind"] in INSPECTABLE_KINDS]
    failed = [
        record
        for record in records
        if record["status"] in ("download_failed", "too_large", "parse_error")
    ]
    inspected = [record for record in records if record["status"] == "inspected"]
    skipped = [
        record
        for record in records
        if record["status"] in ("skipped_type", "unsupported_format")
    ]
    signals: list[str] = []
    for record in inspected:
        inspection = record.get("inspection") or {}
        for signal in inspection.get("signals", []):
            if signal not in signals:
                signals.append(signal)
    if not items:
        status = "no_supplements"
    elif not inspectable:
        status = "no_inspectable_files"
    elif failed:
        status = "partial"
    else:
        status = "checked"
    notes: list[str] = []
    if any(record["status"] == "unsupported_format" for record in records):
        notes.append("Legacy .xls supplements were downloaded but not parsed.")
    if skipped and inspected:
        notes.append("PDFs, movies and other non-tabular supplements are not inspected.")
    return {
        "status": status,
        "files_found": len(items),
        "files_inspected": len(inspected),
        "files_skipped": len(skipped),
        "files_failed": len(failed),
        "files": records,
        "signals": signals,
        "notes": notes,
    }
