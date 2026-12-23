import unittest

from paperaudit.journals import is_primary_research


class PrimaryResearchTests(unittest.TestCase):
    def test_primary_types(self):
        self.assertTrue(is_primary_research({"type": "article", "title": "A study"}))
        self.assertTrue(is_primary_research({"type": "letter", "title": "A letter"}))
        self.assertTrue(
            is_primary_research({"type": "data-paper", "title": "A dataset"})
        )

    def test_non_primary_types(self):
        self.assertFalse(is_primary_research({"type": "review", "title": "A review"}))
        self.assertFalse(
            is_primary_research({"type": "erratum", "title": "Author Correction: X"})
        )
        self.assertFalse(
            is_primary_research({"type": "retraction", "title": "Retraction Note: X"})
        )
        self.assertFalse(
            is_primary_research({"type": "other", "title": "News & Views"})
        )

    def test_titles_that_disguise_non_research(self):
        self.assertFalse(
            is_primary_research(
                {"type": "article", "title": "Author Correction: A study"}
            )
        )
        self.assertFalse(
            is_primary_research(
                {"type": "article", "title": "Publisher Correction: A study"}
            )
        )
        self.assertFalse(
            is_primary_research(
                {"type": "article", "title": "Retraction Note: A study"}
            )
        )
        self.assertFalse(
            is_primary_research({"type": "article", "title": "News & Views: X"})
        )


if __name__ == "__main__":
    unittest.main()
