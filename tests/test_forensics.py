import io
import json
import struct
import unittest
import zipfile
import zlib
from pathlib import Path

from paperaudit.figures import extract_figures
from paperaudit.forensics import (
    build_forensics_document,
    build_forensics_outputs,
    run_forensics,
)
from paperaudit.http import FetchError
from paperaudit.numeric import analyze_series
from paperaudit.supplements import extract_supplements, inspect_xlsx
from paperaudit.util import read_json, write_json
from paperaudit.validate import load_schema, validate

from test_validate import temp_dir


def _png(width=32, height=32):
    rows = []
    for y in range(height):
        rows.append(b"\x00" + bytes((x * 255 // max(1, width - 1) for x in range(width))))
    raw = b"".join(rows)

    def chunk(name, data):
        body = name + data
        return struct.pack(">I", len(data)) + body + struct.pack(
            ">I", zlib.crc32(body) & 0xFFFFFFFF
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _xlsx(formula="RANDBETWEEN(1,100)", hidden=True):
    workbook = (
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/>'
        + (
            '<sheet name="Hidden" sheetId="2" state="hidden" r:id="rId2"/>'
            if hidden
            else ""
        )
        + "</sheets></workbook>"
    )
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet2.xml"/>'
        "</Relationships>"
    )
    sheet1 = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1">'
        '<c r="A1"><v>1</v></c>'
        f'<c r="B1"><f>{formula}</f><v>42</v></c>'
        "</row></sheetData></worksheet>"
    )
    sheet2 = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="A1"><v>1</v></c></row></sheetData></worksheet>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        archive.writestr("xl/worksheets/sheet1.xml", sheet1)
        archive.writestr("xl/worksheets/sheet2.xml", sheet2)
    return buffer.getvalue()


class FakeClient:
    def __init__(self, routes):
        self.routes = routes

    def get(self, url, **kwargs):
        if url in self.routes:
            return self.routes[url]
        raise FetchError(f"HTTP 404 for {url}", status=404)


def _page(doi_suffix, include_xlsx=True):
    media = (
        "https://media.springernature.com/lw685/springer-static/image/"
        f"art%3A10.1038%2F{doi_suffix}/MediaObjects/{doi_suffix}_Fig1_HTML.png"
    )
    html = f'<img src="{media}" alt="Fig. 1">'
    if include_xlsx:
        html += (
            '<a href="https://static-content.springer.com/esm/'
            f'art%3A10.1038%2F{doi_suffix}/MediaObjects/{doi_suffix}_MOESM1_ESM.xlsx">'
            "Source Data</a>"
        )
    return html


def _report(root, rid, suffix, index):
    report = {
        "report_id": f"westlake-test::{suffix}",
        "researcher_id": rid,
        "researcher_name_en": f"Person {index}",
        "researcher_name_zh": f"测试 {index}",
        "institution_id": "westlake-university",
        "doi": f"10.1038/{suffix}",
        "openalex_work_id": f"W{index}",
        "title": f"Paper {index}",
        "journal": "Nature Communications",
        "year": 2025,
        "landing_page_url": f"https://www.nature.com/articles/{suffix}",
        "is_review_article": False,
    }
    path = (
        Path(root)
        / "data"
        / "reports"
        / "westlake-university"
        / rid
        / f"{suffix.replace('/', '-')}.json"
    )
    write_json(path, report)
    return report


class NumericTests(unittest.TestCase):
    def test_constant_and_arithmetic_windows(self):
        self.assertEqual(analyze_series([7.0] * 10)[0]["kind"], "constant")
        findings = analyze_series([float(i) for i in range(1, 13)])
        self.assertIn("arithmetic_sequence", [f["kind"] for f in findings])

    def test_repeated_values_need_enough_rows(self):
        self.assertEqual(analyze_series([1.0, 2.0] * 3), [])
        values = [1.0, 2.0, 3.0] * 5
        kinds = [f["kind"] for f in analyze_series(values)]
        self.assertIn("repeated_values", kinds)


class ExtractionTests(unittest.TestCase):
    def test_extract_figures_filters_doi_and_handles_extended_data(self):
        html = (
            '<img src="//media.springernature.com/lw685/springer-static/image/'
            'art%3A10.1038%2Fs41467-022-29216-5/MediaObjects/41467_2022_29216_Fig1_HTML.png" '
            'alt="Fig. 1">'
            '<img src="//media.springernature.com/lw685/springer-static/image/'
            'art%3A10.1038%2Fs41467-99999-00000-0/MediaObjects/other_Fig1_HTML.png" alt="other">'
            '<a data-supp-info-image="//media.springernature.com/lw685/springer-static/esm/'
            'art%3A10.1038%2Fs41467-022-29216-5/MediaObjects/41467_2022_29216_Fig2_ESM.jpg">'
            "Extended Data Fig. 2</a>"
        )
        figures = extract_figures(html, "10.1038/s41467-022-29216-5")
        self.assertEqual(len(figures), 2)
        self.assertEqual(figures[0]["kind"], "main")
        self.assertIn("/lw1200/", figures[0]["url"])
        self.assertEqual(figures[1]["kind"], "extended_data")
        self.assertEqual(figures[1]["label"], "Extended Data Fig. 2")

    def test_extract_supplements_and_inspect_xlsx(self):
        html = _page("s41467-022-29216-5")
        items = extract_supplements(html, "10.1038/s41467-022-29216-5")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "xlsx")
        inspection = inspect_xlsx(_xlsx())
        self.assertIn("supplement_formula_rng", inspection["signals"])
        self.assertEqual(inspection["rng_functions"]["RANDBETWEEN"], 1)
        self.assertEqual(inspection["hidden_sheets"], ["Hidden"])


class ForensicsTests(unittest.TestCase):
    def test_single_paper_document_flags_formula_and_duplicate(self):
        suffix = "s41467-022-29216-5"
        image = _png()
        figure_url = (
            "https://media.springernature.com/lw1200/springer-static/image/"
            f"art%3A10.1038%2F{suffix}/MediaObjects/{suffix}_Fig1_HTML.png"
        )
        supplement_url = (
            "https://static-content.springer.com/esm/"
            f"art%3A10.1038%2F{suffix}/MediaObjects/{suffix}_MOESM1_ESM.xlsx"
        )
        html = _page(suffix)
        html += (
            f'<img src="{figure_url}" alt="Fig. 2">'  # same bytes, different label
        )
        client = FakeClient(
            {
                f"https://www.nature.com/articles/{suffix}": html.encode(),
                figure_url: image,
                supplement_url: _xlsx(),
            }
        )
        report = {
            "report_id": "westlake-test::w1",
            "researcher_id": "westlake-test",
            "researcher_name_en": "Test",
            "researcher_name_zh": "测试",
            "institution_id": "westlake-university",
            "doi": f"10.1038/{suffix}",
            "title": "Test",
            "journal": "Nature Communications",
            "year": 2025,
            "landing_page_url": f"https://www.nature.com/articles/{suffix}",
        }
        document = build_forensics_document(client, report, max_bytes=1_000_000)
        self.assertIn("image_exact_duplicate_within_paper", document["signals"])
        self.assertIn("supplement_formula_rng", document["signals"])
        self.assertEqual(document["review_priority"], "high")
        self.assertEqual(validate(document, load_schema("forensics.schema.json")), [])

    def test_cross_paper_pipeline_and_flags(self):
        with temp_dir() as root:
            root = Path(root)
            suffix_a = "s41467-022-29216-5"
            suffix_b = "s41467-022-29216-6"
            roster = {
                "schema_version": "1.0",
                "institution_id": "westlake-university",
                "count": 2,
                "researchers": [
                    {"id": "westlake-a", "name_en": "A", "name_zh": "甲"},
                    {"id": "westlake-b", "name_en": "B", "name_zh": "乙"},
                ],
            }
            write_json(
                root / "data" / "institutions" / "westlake-university" / "roster.json",
                roster,
            )
            _report(root, "westlake-a", suffix_a, 1)
            _report(root, "westlake-b", suffix_b, 2)
            image = _png()
            invoice = _xlsx()
            routes = {}
            for suffix in (suffix_a, suffix_b):
                routes[f"https://www.nature.com/articles/{suffix}"] = _page(suffix).encode()
                routes[
                    "https://media.springernature.com/lw1200/springer-static/image/"
                    f"art%3A10.1038%2F{suffix}/MediaObjects/{suffix}_Fig1_HTML.png"
                ] = image
                routes[
                    "https://static-content.springer.com/esm/"
                    f"art%3A10.1038%2F{suffix}/MediaObjects/{suffix}_MOESM1_ESM.xlsx"
                ] = invoice
            client = FakeClient(routes)
            stats = run_forensics(root, client, workers=1)
            self.assertEqual(stats["checked"], 2)
            stats = build_forensics_outputs(root)
            self.assertEqual(stats["exact_groups_cross_paper"], 1)
            flags = read_json(root / "data" / "lists" / "forensics-flags.json")
            self.assertEqual(len(flags["entries"]), 2)
            self.assertEqual(
                validate(flags, load_schema("forensics-flags.schema.json")), []
            )
            self.assertEqual(
                validate(
                    read_json(
                        root
                        / "data"
                        / "forensics"
                        / "westlake-university"
                        / "image-similarity.json"
                    ),
                    load_schema("image-similarity.schema.json"),
                ),
                [],
            )

    def test_low_priority_signal_stays_out_of_flags_list(self):
        with temp_dir() as root:
            root = Path(root)
            suffix = "s41467-022-29216-5"
            roster = {
                "schema_version": "1.0",
                "institution_id": "westlake-university",
                "count": 1,
                "researchers": [
                    {"id": "westlake-a", "name_en": "A", "name_zh": "甲"}
                ],
            }
            write_json(
                root / "data" / "institutions" / "westlake-university" / "roster.json",
                roster,
            )
            _report(root, "westlake-a", suffix, 1)
            client = FakeClient(
                {
                    f"https://www.nature.com/articles/{suffix}": _page(
                        suffix
                    ).encode(),
                    (
                        "https://static-content.springer.com/esm/"
                        f"art%3A10.1038%2F{suffix}/MediaObjects/"
                        f"{suffix}_MOESM1_ESM.xlsx"
                    ): _xlsx(formula="A1+B1", hidden=False),
                }
            )
            run_forensics(
                root,
                client,
                workers=1,
                include_figures=False,
            )
            build_forensics_outputs(root)
            document = read_json(
                root
                / "data"
                / "forensics"
                / "westlake-university"
                / "westlake-a"
                / f"{suffix.replace('/', '-')}.json"
            )
            self.assertIn("supplement_formula_present", document["signals"])
            self.assertEqual(document["review_priority"], "info")
            flags = read_json(root / "data" / "lists" / "forensics-flags.json")
            self.assertEqual(flags["entries"], [])


if __name__ == "__main__":
    unittest.main()
