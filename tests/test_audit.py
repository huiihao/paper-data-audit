import unittest
from unittest.mock import patch

from paperaudit.audit import audit_work, build_summary
from paperaudit.das import classify_statement

RESEARCHER = {
    "id": "westlake-test",
    "name_en": "Test Person",
    "name_zh": "测试",
    "institution_id": "westlake-university",
}


def make_work(doi="10.1038/s41586-024-00000-0", **overrides):
    work = {
        "openalex_id": "https://openalex.org/W1",
        "doi": doi,
        "title": "A test paper",
        "year": 2024,
        "type": "article",
        "journal": "Nature",
        "issn": ["0028-0836"],
        "host_organization_names": ["Nature Portfolio"],
        "landing_page_url": "https://www.nature.com/articles/s41586-024-00000-0",
        "is_oa": True,
        "oa_status": "gold",
        "is_retracted": False,
    }
    work.update(overrides)
    return work


class FakeClient:
    def __init__(self, link_status="reachable"):
        self.link_status = link_status

    def check_url(self, url, timeout=20):
        return {
            "url": url,
            "status": self.link_status,
            "http_status": 200 if self.link_status == "reachable" else 404,
            "checked_at": "2026-01-01T00:00:00Z",
            "error": None,
        }


def statement_result(text, links=None):
    return {
        "found": True,
        "statement": text,
        "code_statement": None,
        "source": "publisher",
        "source_url": "https://www.nature.com/articles/test",
        "links": links or [],
        "attempts": [],
        "fetched_any": True,
    }


class AuditWorkTests(unittest.TestCase):
    def test_public_repository_with_reachable_link(self):
        text = "Data are in GEO under GSE12345."
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result(text),
        ):
            report = audit_work(FakeClient(), RESEARCHER, make_work())
        self.assertEqual(report["paper_status"], "verified_public")
        self.assertEqual(report["data_availability"]["classification"], "public_repository")
        self.assertIn("public_data_verified", report["signals"])
        self.assertEqual(report["human_review"]["status"], "not_reviewed")

    def test_partial_on_request_is_needs_review(self):
        text = (
            "Data are in GEO under GSE12345. All other data are available "
            "from the corresponding author upon request."
        )
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result(text),
        ):
            report = audit_work(FakeClient(), RESEARCHER, make_work())
        self.assertEqual(report["paper_status"], "needs_review")
        self.assertIn("partial_on_request_clause", report["signals"])

    def test_generic_database_links_do_not_verify_public_data(self):
        text = (
            "Protein structures were obtained from the Protein Data Bank "
            "(https://www.rcsb.org/) and sequences from UniProt "
            "(https://www.uniprot.org/). All other data are available in the "
            "Supplementary Information."
        )
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result(
                text, links=["https://www.rcsb.org/", "https://www.uniprot.org/"]
            ),
        ):
            report = audit_work(FakeClient(), RESEARCHER, make_work())
        self.assertEqual(report["paper_status"], "unverified")
        self.assertNotIn("public_data_verified", report["signals"])
        self.assertIn("repository_not_linked", report["signals"])
        self.assertEqual(report["data_availability"]["links"], [])
        self.assertTrue(report["data_availability"]["generic_resource_links"])

    def test_specific_repository_link_verifies(self):
        text = (
            "Model weights are available at "
            "https://huggingface.co/westlake-repl/Pinal. All other data are "
            "available in the Supplementary Information."
        )
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result(
                text,
                links=["https://www.uniprot.org/", "https://huggingface.co/westlake-repl/Pinal"],
            ),
        ):
            report = audit_work(FakeClient(), RESEARCHER, make_work())
        self.assertEqual(report["paper_status"], "verified_public")
        self.assertEqual(
            [x["url"] for x in report["data_availability"]["links"]],
            ["https://huggingface.co/westlake-repl/Pinal"],
        )

    def test_on_request_is_needs_review(self):
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result(
                "Data are available from the corresponding author on request."
            ),
        ):
            report = audit_work(FakeClient(), RESEARCHER, make_work())
        self.assertEqual(report["paper_status"], "needs_review")
        self.assertIn("data_on_request", report["signals"])

    def test_broken_link_is_needs_review(self):
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result(
                "Data are in GEO under GSE12345."
            ),
        ):
            report = audit_work(
                FakeClient(link_status="broken"), RESEARCHER, make_work()
            )
        self.assertEqual(report["paper_status"], "needs_review")
        self.assertIn("link_broken", report["signals"])

    def test_missing_statement_after_fetch(self):
        with patch(
            "paperaudit.audit.get_statement",
            return_value={
                "found": False,
                "statement": "",
                "code_statement": None,
                "source": None,
                "source_url": None,
                "links": [],
                "attempts": [{"url": "https://x", "error": "no section"}],
                "fetched_any": True,
            },
        ):
            report = audit_work(FakeClient(), RESEARCHER, make_work())
        self.assertEqual(report["paper_status"], "needs_review")
        self.assertIn("das_missing", report["signals"])

    def test_retracted_wins(self):
        with patch(
            "paperaudit.audit.get_statement",
            return_value=statement_result("Data are in GEO under GSE12345."),
        ):
            report = audit_work(
                FakeClient(), RESEARCHER, make_work(is_retracted=True)
            )
        self.assertEqual(report["paper_status"], "retracted")
        self.assertEqual(report["review_priority"], "high")

    def test_review_article_is_not_applicable(self):
        with patch("paperaudit.audit.get_statement") as mocked:
            report = audit_work(
                FakeClient(), RESEARCHER, make_work(type="review")
            )
        mocked.assert_not_called()
        self.assertEqual(report["paper_status"], "not_applicable")
        self.assertTrue(report["is_review_article"])


def report_with_status(status, is_review=False, retracted=False):
    return {
        "paper_status": status,
        "is_review_article": is_review,
        "is_retracted": retracted,
        "signals": [],
    }


class SummaryTests(unittest.TestCase):
    def test_all_public_is_transparent(self):
        reports = [
            report_with_status("verified_public"),
            report_with_status("controlled_access"),
            report_with_status("not_applicable"),
            report_with_status("not_applicable", is_review=True),
        ]
        summary = build_summary(RESEARCHER, reports, works_total=5)
        self.assertEqual(summary["status"], "transparent")
        self.assertEqual(summary["target_papers"], 3)
        self.assertEqual(summary["review_papers"], 1)
        self.assertEqual(summary["not_applicable"], 1)

    def test_any_needs_review_wins(self):
        reports = [
            report_with_status("verified_public"),
            report_with_status("needs_review"),
        ]
        summary = build_summary(RESEARCHER, reports, works_total=2)
        self.assertEqual(summary["status"], "needs_review")

    def test_insufficient_when_unverified(self):
        reports = [
            report_with_status("verified_public"),
            report_with_status("unverified"),
        ]
        summary = build_summary(RESEARCHER, reports, works_total=2)
        self.assertEqual(summary["status"], "insufficient_information")

    def test_no_target_papers(self):
        summary = build_summary(
            RESEARCHER, [report_with_status("not_applicable", is_review=True)], 1
        )
        self.assertEqual(summary["status"], "no_target_papers")

    def test_retracted_is_official_action(self):
        summary = build_summary(
            RESEARCHER,
            [report_with_status("retracted", retracted=True)],
            1,
        )
        self.assertEqual(summary["status"], "official_action")


if __name__ == "__main__":
    unittest.main()
