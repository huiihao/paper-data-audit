import unittest

from paperaudit.das import (
    accession_url,
    classify_statement,
    extract_nature_sections,
    extract_pmc_statement,
    is_specific_repository_url,
    redact_sensitive_text,
)


class NatureSectionTests(unittest.TestCase):
    def test_extracts_data_and_code_sections(self):
        html = """
        <section data-title="Data availability">
          <h2>Data availability</h2>
          <div class="c-article-section__content">
            <p>Data are in <a href="https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345">GEO</a>.</p>
          </div>
        </section>
        <section data-title="Code availability">
          <p>Code is on <a href="https://github.com/example/repo">GitHub</a>.</p>
        </section>
        <section data-title="References"><p>ignored</p></section>
        """
        sections = extract_nature_sections(html)
        self.assertIn("Data availability", sections)
        self.assertIn("Code availability", sections)
        self.assertNotIn("References", sections)
        self.assertIn("GEO", sections["Data availability"]["text"])
        self.assertIn(
            "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345",
            sections["Data availability"]["links"],
        )
        self.assertEqual(
            sections["Data availability"]["links"],
            ["https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345"],
        )

    def test_pmc_xml(self):
        xml = """
        <article><body><sec>
          <title>Data availability</title>
          <p>Data are available at <ext-link xmlns:xlink="http://www.w3.org/1999/xlink"
             xlink:href="https://zenodo.org/records/1">Zenodo</ext-link>.</p>
        </sec></body></article>
        """
        section = extract_pmc_statement(xml)
        self.assertIsNotNone(section)
        self.assertIn("https://zenodo.org/records/1", section["links"])


class ClassifyTests(unittest.TestCase):
    def test_geo_is_public_repository(self):
        c = classify_statement(
            "Data have been deposited in GEO under accession GSE12345."
        )
        self.assertEqual(c["classification"], "public_repository")
        self.assertEqual(c["accessions"], ["GSE12345"])
        self.assertIn(
            "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345",
            c["links"],
        )

    def test_public_plus_on_request_records_partial(self):
        c = classify_statement(
            "Data are in DDBJ under DRA017669. All other raw data are "
            "available from the corresponding author upon reasonable request."
        )
        self.assertEqual(c["classification"], "public_repository")
        self.assertTrue(c["on_request_clause"])
        self.assertEqual(c["repositories"], ["DDBJ"])
        self.assertIn("DRA017669", c["accessions"])

    def test_controlled_access(self):
        c = classify_statement(
            "Individual-level data are available through dbGaP under phs000001."
        )
        self.assertEqual(c["classification"], "controlled_access")
        self.assertEqual(c["accessions"], ["phs000001"])

    def test_generic_resource_homepages_are_not_study_data_links(self):
        self.assertFalse(is_specific_repository_url("https://www.uniprot.org/"))
        self.assertFalse(is_specific_repository_url("https://alphafold.ebi.ac.uk/"))
        self.assertFalse(is_specific_repository_url("https://www.ebi.ac.uk/interpro/"))
        self.assertFalse(is_specific_repository_url("https://www.rcsb.org/"))
        self.assertFalse(
            is_specific_repository_url("https://www.ncbi.nlm.nih.gov/")
        )
        self.assertFalse(
            is_specific_repository_url("https://www.ebi.ac.uk/")
        )
        self.assertFalse(is_specific_repository_url("https://github.com/"))

    def test_specific_repository_records_are_recognized(self):
        self.assertTrue(
            is_specific_repository_url(
                "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345"
            )
        )
        self.assertTrue(
            is_specific_repository_url("https://zenodo.org/records/123456")
        )
        self.assertTrue(
            is_specific_repository_url(
                "https://huggingface.co/westlake-repl/Pinal"
            )
        )
        self.assertTrue(
            is_specific_repository_url("https://github.com/owner/repo")
        )
        self.assertTrue(
            is_specific_repository_url(
                "https://www.rcsb.org/structure/1ABC"
            )
        )

    def test_on_request(self):
        c = classify_statement(
            "All data are available from the corresponding author on request."
        )
        self.assertEqual(c["classification"], "on_request")

    def test_not_applicable(self):
        c = classify_statement("No new data were generated in this study.")
        self.assertEqual(c["classification"], "not_applicable")

    def test_supplementary_only(self):
        c = classify_statement(
            "All data are provided in the Supplementary Information."
        )
        self.assertEqual(c["classification"], "supplementary_only")

    def test_unclear(self):
        c = classify_statement("Data are described in the Methods.")
        self.assertEqual(c["classification"], "unclear")

    def test_ddbj_accession_urls(self):
        self.assertEqual(
            accession_url("DRA017669"),
            "https://ddbj.nig.ac.jp/resource/dra/DRA017669",
        )
        self.assertEqual(
            accession_url("E-GEAD-666"),
            "https://ddbj.nig.ac.jp/resource/gea/E-GEAD-666",
        )


class RedactionTests(unittest.TestCase):
    def test_redacts_emails_and_credentials(self):
        text = (
            "Requests to alice@example.org. The token SECRET123 is for "
            "reviewers; password Hunter2! and username reviewer_x."
        )
        redacted, changed = redact_sensitive_text(text)
        self.assertTrue(changed)
        self.assertNotIn("alice@example.org", redacted)
        self.assertNotIn("SECRET123", redacted)
        self.assertNotIn("Hunter2!", redacted)
        self.assertNotIn("reviewer_x", redacted)
        self.assertIn("[redacted-email]", redacted)

    def test_leaves_plain_statement_alone(self):
        text = "Data are available in GEO under accession GSE12345."
        redacted, changed = redact_sensitive_text(text)
        self.assertFalse(changed)
        self.assertEqual(redacted, text)


if __name__ == "__main__":
    unittest.main()
