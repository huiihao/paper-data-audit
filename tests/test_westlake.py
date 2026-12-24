import json
import unittest

from paperaudit.westlake import fetch_roster


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def get(self, url, **kwargs):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class RosterTests(unittest.TestCase):
    def test_parses_names_slugs_and_drops_contact_fields(self):
        payload = {
            "data": {
                "ldata": [
                    {
                        "recurl": "https://sls.westlake.edu.cn/Our_Faculty/John-Doe.shtml",
                        "en_name": "John Doe, PhD",
                        "doctitle": "张三博士",
                        "school": "生命科学学院",
                        "Subject2": "Doe Lab",
                        "subject": "Biology",
                        "website": "https://example.org",
                        "email": "john@example.org",
                        "docphoto": "https://example.org/photo.jpg",
                    }
                ]
            }
        }
        roster = fetch_roster(FakeClient(payload))
        self.assertEqual(roster["count"], 1)
        person = roster["researchers"][0]
        self.assertEqual(person["id"], "westlake-john-doe")
        self.assertEqual(person["name_en"], "John Doe")
        self.assertEqual(person["name_zh"], "张三")
        self.assertNotIn("email", person)
        self.assertNotIn("photo_url", person)
        self.assertIsNone(person["openalex_author_id"])

    def test_uses_latin_doctitle_when_english_name_is_empty(self):
        payload = {
            "data": {
                "ldata": [
                    {
                        "recurl": "https://sls.westlake.edu.cn/Our_Faculty/Kiryl-D-Piatkevich.shtml",
                        "en_name": "",
                        "doctitle": "Kiryl D. Piatkevich, Ph. D.",
                        "school": "生命科学学院",
                    }
                ]
            }
        }
        roster = fetch_roster(FakeClient(payload))
        person = roster["researchers"][0]
        self.assertEqual(person["name_en"], "Kiryl D. Piatkevich")


if __name__ == "__main__":
    unittest.main()
