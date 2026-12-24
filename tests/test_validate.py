import json
import tempfile
import unittest
import uuid
from pathlib import Path

from paperaudit.lists import build_lists
from paperaudit.util import read_json, sha256_file, write_json
from paperaudit.validate import validate, validate_repository

REPO_ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = REPO_ROOT / ".test-tmp"
TMP_ROOT.mkdir(exist_ok=True)


class _TempDir:
    """Workspace-local temp dir; intentionally not removed.

    The host sandbox denies deleting directories created here, so cleanup is
    skipped. `.test-tmp/` is ignored by git.
    """

    def __enter__(self):
        # mkdtemp uses mode 0o700, which the host sandbox cannot traverse on
        # Windows; a plain mkdir keeps the inherited permissions.
        self.path = TMP_ROOT / ("tmp-" + uuid.uuid4().hex[:12])
        self.path.mkdir()
        return str(self.path)

    def __exit__(self, *exc):
        return False


def temp_dir():
    return _TempDir()


ROOT_SCHEMA = {
    "$defs": {"name": {"type": "string", "minLength": 2}},
    "type": "object",
    "required": ["name"],
    "additionalProperties": False,
    "properties": {"name": {"$ref": "#/$defs/name"}},
}


def sample_report(status="verified_public", classification="public_repository"):
    return {
        "schema_version": "1.0",
        "report_id": "westlake-test::w1",
        "researcher_id": "westlake-test",
        "researcher_name_en": "Test Person",
        "researcher_name_zh": "测试",
        "institution_id": "westlake-university",
        "doi": "10.1038/s41586-024-00000-0",
        "openalex_work_id": "https://openalex.org/W1",
        "title": "Test paper",
        "journal": "Nature",
        "issn": ["0028-0836"],
        "year": 2024,
        "work_type": "article",
        "is_nature_portfolio": True,
        "is_review_article": False,
        "is_retracted": False,
        "open_access": "gold",
        "landing_page_url": "https://www.nature.com/articles/x",
        "data_availability": {
            "present": True,
            "statement": "Data are in GEO under GSE1.",
            "code_statement": None,
            "source": "publisher",
            "source_url": "https://www.nature.com/articles/x",
            "classification": classification,
            "repositories": ["GEO"],
            "code_repositories": [],
            "accessions": ["GSE1"],
            "on_request_clause": False,
            "links": [
                {
                    "url": "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE1",
                    "status": "reachable",
                    "http_status": 200,
                    "checked_at": "2026-01-01T00:00:00Z",
                    "error": None,
                }
            ],
            "all_links": [],
            "retrieval_attempts": [],
        },
        "signals": ["public_data_verified"],
        "paper_status": status,
        "review_priority": "info",
        "human_review": {"status": "not_reviewed"},
        "generated_at": "2026-01-01T00:00:00Z",
        "generator": "test",
        "sources": [],
    }


def sample_summary():
    return {
        "schema_version": "1.0",
        "researcher_id": "westlake-test",
        "institution_id": "westlake-university",
        "name_en": "Test Person",
        "name_zh": "测试",
        "lab": "测试实验室",
        "profile_url": "https://sls.westlake.edu.cn/Our_Faculty/test.shtml",
        "openalex_author_id": "https://openalex.org/A1",
        "status": "transparent",
        "works_total": 1,
        "reports_total": 1,
        "target_papers": 1,
        "review_papers": 0,
        "verified_public": 1,
        "controlled_access": 0,
        "not_applicable": 0,
        "needs_review": 0,
        "not_checked": 0,
        "unverified": 0,
        "supplementary_only": 0,
        "retracted": 0,
        "signal_counts": {},
        "scope": {},
        "last_checked": "2026-01-01T00:00:00Z",
        "review_status": "machine_only",
        "caveat": "Not a finding of misconduct.",
    }


def make_repo(root: Path) -> None:
    write_json(
        root / "data" / "institutions" / "westlake-university" / "roster.json",
        {
            "schema_version": "1.0",
            "institution": {
                "id": "westlake-university",
                "name": "Westlake University",
                "ror": "https://ror.org/05hfa4n20",
                "source_url": "https://sls.westlake.edu.cn/Our_Faculty/",
                "retrieved_at": "2026-01-01",
            },
            "count": 1,
            "researchers": [
                {
                    "id": "westlake-test",
                    "name_en": "Test Person",
                    "name_zh": "测试",
                    "affiliation": "Westlake University",
                    "unit": "School of Life Sciences",
                    "profile_url": "https://sls.westlake.edu.cn/Our_Faculty/test.shtml",
                    "website": None,
                    "subject": "",
                    "lab": "测试实验室",
                    "appointment_notes": "",
                    "status": "resolved",
                    "openalex_author_id": "https://openalex.org/A1",
                    "openalex_match": None,
                    "institution_id": "westlake-university",
                }
            ],
        },
    )
    write_json(
        root / "data" / "reports" / "westlake-university" / "westlake-test" / "paper.json",
        sample_report(),
    )
    write_json(
        root / "data" / "summaries" / "westlake-university" / "westlake-test.json",
        sample_summary(),
    )


def add_watchlist(root: Path) -> None:
    bundle = root / "data" / "evidence" / "WL-2026-0001"
    bundle.mkdir(parents=True, exist_ok=True)
    evidence = bundle / "screenshot.txt"
    evidence.write_text("evidence v1", encoding="utf-8")
    write_json(
        bundle / "manifest.json",
        {
            "bundle_id": "WL-2026-0001",
            "files": [
                {
                    "path": "screenshot.txt",
                    "sha256": sha256_file(evidence),
                    "bytes": evidence.stat().st_size,
                }
            ],
        },
    )
    write_json(
        root / "data" / "watchlist" / "WL-2026-0001.json",
        {
            "schema_version": "1.0",
            "id": "WL-2026-0001",
            "researcher_id": "westlake-test",
            "status": "under_review",
            "claims": [
                {
                    "paper_doi": "10.1038/s41586-024-00000-0",
                    "claim": "A figure appears duplicated.",
                    "evidence_refs": ["screenshot.txt"],
                }
            ],
            "submitted_by": {"github": "someone", "contact": "someone@example.org"},
            "created_at": "2026-01-01T00:00:00Z",
            "evidence_bundle": "data/evidence/WL-2026-0001",
            "right_of_reply": {"notified_at": None, "response": None},
            "maintainer_review": {
                "decision": "accepted",
                "reviewer": "maintainer",
                "reviewed_at": "2026-01-02T00:00:00Z",
                "notes": "Check figures.",
            },
        },
    )


class SchemaTests(unittest.TestCase):
    def test_ref_and_required(self):
        self.assertEqual(validate({"name": "ab"}, ROOT_SCHEMA), [])
        errors = validate({"name": "a"}, ROOT_SCHEMA)
        self.assertTrue(any("shorter" in e for e in errors))
        errors = validate({"name": "ab", "extra": 1}, ROOT_SCHEMA)
        self.assertTrue(any("unexpected" in e for e in errors))


class RepositoryValidationTests(unittest.TestCase):
    def test_valid_repository(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            self.assertEqual(validate_repository(root), [])

    def test_summary_count_mismatch_detected(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            summary = read_json(
                root / "data" / "summaries" / "westlake-university" / "westlake-test.json"
            )
            summary["verified_public"] = 9
            write_json(
                root / "data" / "summaries" / "westlake-university" / "westlake-test.json",
                summary,
            )
            errors = validate_repository(root)
            self.assertTrue(any("reports give 1" in e for e in errors))

    def test_verified_public_requires_public_classification(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            path = (
                root
                / "data"
                / "reports"
                / "westlake-university"
                / "westlake-test"
                / "paper.json"
            )
            report = read_json(path)
            report["data_availability"]["classification"] = "on_request"
            write_json(path, report)
            errors = validate_repository(root)
            self.assertTrue(any("verified_public requires" in e for e in errors))

    def test_api_key_in_data_is_rejected(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            path = (
                root
                / "data"
                / "reports"
                / "westlake-university"
                / "westlake-test"
                / "paper.json"
            )
            report = read_json(path)
            report["landing_page_url"] = "https://example.org/x?api_key=test"
            write_json(path, report)
            errors = validate_repository(root)
            self.assertTrue(any("API key" in error for error in errors))

    def test_watchlist_evidence_hash(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            add_watchlist(root)
            self.assertEqual(validate_repository(root), [])
            evidence = root / "data" / "evidence" / "WL-2026-0001" / "screenshot.txt"
            evidence.write_text("tampered", encoding="utf-8")
            errors = validate_repository(root)
            self.assertTrue(any("sha256 mismatch" in e for e in errors))

    def test_watchlist_requires_contact(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            add_watchlist(root)
            path = root / "data" / "watchlist" / "WL-2026-0001.json"
            entry = read_json(path)
            del entry["submitted_by"]["contact"]
            write_json(path, entry)
            errors = validate_repository(root)
            self.assertTrue(any("contact" in e for e in errors))

    def test_resolved_but_unaudited_researcher_is_listed(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            make_repo(root)
            roster_path = (
                root / "data" / "institutions" / "westlake-university" / "roster.json"
            )
            roster = read_json(roster_path)
            extra = dict(roster["researchers"][0])
            extra["id"] = "westlake-other"
            extra["name_en"] = "Other Person"
            roster["researchers"].append(extra)
            roster["count"] = 2
            write_json(roster_path, roster)
            lists = build_lists(root)
            ids = [e["researcher_id"] for e in lists["insufficient_information"]]
            self.assertIn("westlake-other", ids)
            row = next(
                e
                for e in lists["insufficient_information"]
                if e["researcher_id"] == "westlake-other"
            )
            self.assertEqual(row["status"], "not_audited")


if __name__ == "__main__":
    unittest.main()
