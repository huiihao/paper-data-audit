from __future__ import annotations

import json
import html
import re
from typing import Any

from .http import BROWSER_UA, HttpClient
from .util import strip_degrees, utcdate

WESTLAKE_SLS_URL = "https://sls.westlake.edu.cn/Our_Faculty/json_401.json"
WESTLAKE_FACULTY_PAGE = "https://sls.westlake.edu.cn/Our_Faculty/"
WESTLAKE_MEDICINE_PAGE = "https://medicine.westlake.edu.cn/Faculty/"
WESTLAKE_MEDICINE_EN_PAGE = "https://medicine.westlake.edu.cn/en/Faculty/"
WESTLAKE_ROR = "https://ror.org/05hfa4n20"
INSTITUTION_ID = "westlake-university"
SLS_UNIT = "School of Life Sciences"
SLS_UNIT_ZH = "生命科学学院"
MEDICINE_UNIT = "School of Medicine"
MEDICINE_UNIT_ZH = "医学院"
# The English and Chinese medicine pages use different profile slugs for a
# couple of people (including one teaching-faculty page hosted under a news
# article URL). These aliases pair the two language pages.
MEDICINE_ZH_SLUG_ALIASES = {
    "laiguan-ng": "laiyuan-huang",
    "xiaoming-zhang": "t20251205-62040",
}


def _strip_title(name: str) -> str:
    return strip_degrees(name)


def _clean_html_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<br\s*/?>", "; ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip(" ;")


def _zh_name_and_title(raw: str) -> tuple[str, str]:
    raw = re.sub(r"\s+", "", raw or "").strip()
    raw = strip_degrees(raw)
    title = raw
    name = re.sub(
        r"(?:讲席教授|特聘教授|助理教授|副教授|教授|副研究员|研究员|博士|讲师)$",
        "",
        raw,
    ).strip()
    return name, title


def _slug_from_url(url: str) -> str:
    path = url.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    slug = path.rsplit("/", 1)[-1]
    slug = re.sub(r"\.(s?html?|php|aspx)$", "", slug, flags=re.I)
    return re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")


def _js_array(page: str, name: str) -> list[dict[str, Any]]:
    """Extract a simple object array embedded in a page's inline JavaScript."""
    marker = re.search(rf"\b{re.escape(name)}\s*:\s*\[", page)
    if not marker:
        return []
    start = page.find("[", marker.start())
    depth = 0
    quote: str | None = None
    escaped = False
    end = -1
    for index in range(start, len(page)):
        char = page[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                end = index
                break
    if end < 0:
        return []
    items: list[dict[str, Any]] = []
    for obj in re.finditer(r"\{([^{}]*)\}", page[start:end + 1], re.S):
        body = obj.group(1)
        item: dict[str, Any] = {}
        for field in ("name", "job", "classfity", "url"):
            match = re.search(
                rf"""(?<![\w]){field}\s*:\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""",
                body,
            )
            if not match:
                continue
            raw = match.group(1)
            if raw.startswith('"'):
                try:
                    value = json.loads(raw)
                except json.JSONDecodeError:
                    value = raw.strip('"')
            else:
                value = raw[1:-1]
            item[field] = value
        if item.get("url") and item.get("name"):
            item["name"] = _clean_html_text(item["name"])
            item["job"] = _clean_html_text(item.get("job") or "")
            item["classfity"] = _clean_html_text(item.get("classfity") or "")
            items.append(item)
    return items


def _fetch_page(client: HttpClient, url: str) -> str:
    raw = client.get(
        url,
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    return raw.decode("utf-8", errors="replace")


def fetch_medicine_items(
    client: HttpClient,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    en_page = _fetch_page(client, WESTLAKE_MEDICINE_EN_PAGE)
    zh_page = _fetch_page(client, WESTLAKE_MEDICINE_PAGE)
    en_items: list[dict[str, Any]] = []
    for item in _js_array(en_page, "facultyList") + _js_array(en_page, "facultyList2"):
        item["_teaching"] = False
        en_items.append(item)
    # Re-mark the second English array as teaching faculty.
    teaching_urls = {i["url"] for i in _js_array(en_page, "facultyList2")}
    for item in en_items:
        item["_teaching"] = item["url"] in teaching_urls
    zh_items = _js_array(zh_page, "facultyList") + _js_array(zh_page, "facultyList2")
    return en_items, zh_items


def _merge_medicine(
    roster: dict[str, Any],
    en_items: list[dict[str, Any]],
    zh_items: list[dict[str, Any]],
) -> dict[str, Any]:
    by_slug = {p["id"].removeprefix("westlake-"): p for p in roster["researchers"]}
    zh_by_slug = {_slug_from_url(i["url"]): i for i in zh_items}
    seen: set[str] = set()
    for en in en_items:
        slug = _slug_from_url(en.get("url") or "")
        if not slug or slug in seen:
            continue
        seen.add(slug)
        zh = zh_by_slug.get(MEDICINE_ZH_SLUG_ALIASES.get(slug, slug), {})
        name_en = _strip_title(en.get("name") or "")
        name_zh, title_zh = _zh_name_and_title(zh.get("name") or "")
        if slug in by_slug:
            person = by_slug[slug]
            if not person.get("name_en") and name_en:
                person["name_en"] = name_en
            if name_zh and (
                not person.get("name_zh")
                or re.search(r"\b(?:M\.?D|Ph\.?D)\.?", person.get("name_zh") or "")
            ):
                person["name_zh"] = name_zh
            if MEDICINE_UNIT not in (person.get("unit") or ""):
                person["unit"] = "; ".join(
                    x for x in (person.get("unit"), MEDICINE_UNIT) if x
                )
            if MEDICINE_UNIT_ZH not in (person.get("unit_zh") or ""):
                person["unit_zh"] = "；".join(
                    x for x in (person.get("unit_zh"), MEDICINE_UNIT_ZH) if x
                )
            notes = person.get("appointment_notes") or ""
            if MEDICINE_UNIT_ZH not in notes:
                person["appointment_notes"] = (
                    f"{notes}；{MEDICINE_UNIT_ZH}" if notes else MEDICINE_UNIT_ZH
                )
            continue
        if not name_en and not name_zh:
            continue
        person = {
            "id": f"westlake-{slug}",
            "institution_id": INSTITUTION_ID,
            "name_en": name_en or name_zh,
            "name_zh": name_zh or name_en,
            "title_zh": title_zh or (zh.get("name") or "").strip(),
            "affiliation": "Westlake University",
            "unit": MEDICINE_UNIT,
            "unit_zh": MEDICINE_UNIT_ZH,
            "appointment_notes": (
                "医学院教学师资" if en.get("_teaching") else "医学院教研师资"
            ),
            "lab": en.get("job") or "",
            "subject": en.get("classfity") or "",
            "website": None,
            "profile_url": en.get("url") or "",
            "openalex_author_id": None,
            "openalex_match": None,
            "status": "unreviewed",
        }
        roster["researchers"].append(person)
        by_slug[slug] = person
    roster["researchers"].sort(key=lambda r: r["id"])
    roster["count"] = len(roster["researchers"])
    inst = roster["institution"]
    inst["unit"] = f"{SLS_UNIT}; {MEDICINE_UNIT}"
    inst["unit_zh"] = f"{SLS_UNIT_ZH}；{MEDICINE_UNIT_ZH}"
    inst["source_urls"] = [
        WESTLAKE_FACULTY_PAGE,
        WESTLAKE_MEDICINE_PAGE,
        WESTLAKE_MEDICINE_EN_PAGE,
    ]
    inst["retrieved_at"] = utcdate()
    return roster


def fetch_roster(client: HttpClient, *, include_medicine: bool = True) -> dict[str, Any]:
    raw_bytes = client.get(
        WESTLAKE_SLS_URL,
        headers={
            "User-Agent": BROWSER_UA,
            "Referer": WESTLAKE_FACULTY_PAGE,
            "Accept": "application/json, text/plain, */*",
        },
    )
    raw = json.loads(raw_bytes.decode("utf-8"))
    items = raw["data"]["ldata"]
    seen: set[str] = set()
    researchers: list[dict[str, Any]] = []
    for item in items:
        profile_url = (item.get("recurl") or "").strip()
        if not profile_url:
            continue
        slug = profile_url.rsplit("/", 1)[-1]
        slug = re.sub(r"\.(s?html?|php|aspx)$", "", slug, flags=re.I)
        slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
        rid = f"westlake-{slug}"
        if rid in seen:
            continue
        seen.add(rid)
        school = (item.get("school") or "").strip()
        name_en = _strip_title(item.get("en_name") or "")
        name_zh = strip_degrees(
            re.sub(r"博士$", "", item.get("doctitle") or "").strip()
        )
        # A few SLS records have an empty en_name and put the Latin-script
        # name in doctitle (e.g. Kiryl D. Piatkevich). Use it as the English
        # name so author resolution is not run with an empty search string.
        if not name_en and name_zh and not re.search(r"[\u4e00-\u9fff]", name_zh):
            name_en = name_zh
        researchers.append(
            {
                "id": rid,
                "institution_id": "westlake-university",
                "name_en": name_en,
                "name_zh": name_zh,
                "title_zh": (item.get("doctitle") or "").strip(),
                "affiliation": "Westlake University",
                "unit": "School of Life Sciences",
                "unit_zh": "生命科学学院",
                "appointment_notes": school,
                "lab": (item.get("Subject2") or "").strip(),
                "subject": (item.get("subject") or "").strip(),
                "website": (item.get("website") or "").strip() or None,
                "profile_url": profile_url,
                "openalex_author_id": None,
                "openalex_match": None,
                "status": "unreviewed",
            }
        )
    researchers.sort(key=lambda r: r["id"])
    roster = {
        "schema_version": "1.0",
        "institution": {
            "id": INSTITUTION_ID,
            "name": "Westlake University",
            "name_zh": "西湖大学",
            "unit": SLS_UNIT,
            "unit_zh": SLS_UNIT_ZH,
            "ror": WESTLAKE_ROR,
            "source_url": WESTLAKE_FACULTY_PAGE,
            "source_json": WESTLAKE_SLS_URL,
            "retrieved_at": utcdate(),
        },
        "count": len(researchers),
        "researchers": researchers,
    }
    if include_medicine:
        en_items, zh_items = fetch_medicine_items(client)
        roster = _merge_medicine(roster, en_items, zh_items)
    return roster
