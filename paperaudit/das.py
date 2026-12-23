from __future__ import annotations

import html as html_lib
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any
from xml.etree import ElementTree as ET

from .http import BROWSER_UA, FetchError, HttpClient
from .util import dedupe, truncate

_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_CREDENTIAL_RE = re.compile(
    r"(?i)\b(token|password|passwd|pwd|username|user name)\b\s*[:=]?\s*"
    r"([^\s,;)]{3,})"
)


def redact_sensitive_text(text: str | None) -> tuple[str | None, bool]:
    """Remove emails and credential-like values from quoted public statements.

    Data availability statements are published verbatim, but they sometimes
    contain author emails or reviewer-account credentials. Republishing those
    in a transparency database is unnecessary, so they are replaced and the
    report records that redaction happened.
    """
    if not text:
        return text, False
    original = text
    text = _EMAIL_RE.sub("[redacted-email]", text)
    text = _CREDENTIAL_RE.sub(
        lambda m: f"{m.group(1)} [redacted-credential]", text
    )
    return text, text != original


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.parts)).strip()


def strip_tags(fragment: str) -> str:
    parser = _TextExtractor()
    parser.feed(fragment)
    parser.close()
    return parser.text()


_SECTION_RE = re.compile(
    r'<section[^>]*data-title="([^"]+)"[^>]*>(.*?)</section>', re.S | re.I
)


def extract_nature_sections(html_text: str) -> dict[str, dict[str, Any]]:
    """Extract 'Data availability' / 'Code availability' blocks from nature.com HTML."""
    out: dict[str, dict[str, Any]] = {}
    for match in _SECTION_RE.finditer(html_text):
        title = html_lib.unescape(match.group(1)).strip()
        if not re.search(
            r"(data|code).{0,30}availab|availab.{0,30}(data|code)", title, re.I
        ):
            continue
        block = match.group(2)
        block = re.sub(
            r"<h[1-6][^>]*>.*?</h[1-6]>", " ", block, count=1, flags=re.S | re.I
        )
        links = [
            html_lib.unescape(x)
            for x in re.findall(r'href="([^"]+)"', block, flags=re.I)
        ]
        out[title] = {"text": strip_tags(block), "links": links}
    return out


def extract_pmc_statement(xml_text: str) -> dict[str, Any] | None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    for sec in root.iter("sec"):
        title_el = sec.find("title")
        title = "".join(title_el.itertext()) if title_el is not None else ""
        if not re.search(
            r"data (availability|accessibility)|availability of data|"
            r"data and code availability",
            title,
            re.I,
        ):
            continue
        text = re.sub(r"\s+", " ", "".join(sec.itertext())).strip()
        links: list[str] = []
        for el in sec.iter():
            href = el.attrib.get(_XLINK_HREF)
            if href:
                links.append(href)
            if el.tag == "uri" and el.text:
                links.append(el.text.strip())
        return {"title": title, "text": text, "links": dedupe(links)}
    return None


def _normalize_links(links: list[str], base_url: str) -> list[str]:
    out = []
    for raw in links:
        raw = (raw or "").strip()
        if not raw or raw.startswith("#") or raw.lower().startswith("javascript:"):
            continue
        absolute = urllib.parse.urljoin(base_url, raw)
        if not absolute.startswith(("http://", "https://")):
            continue
        out.append(absolute.split("#", 1)[0])
    return dedupe(out)


def _search_pmc(client: HttpClient, doi: str) -> str | None:
    query = urllib.parse.urlencode(
        {
            "query": f'DOI:"{doi}"',
            "format": "json",
            "resultType": "core",
            "pageSize": "5",
        }
    )
    data = client.get_json(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + query
    )
    for result in data.get("resultList", {}).get("result", []):
        if result.get("pmcid"):
            return str(result["pmcid"])
    return None


def get_statement(
    client: HttpClient,
    work: dict[str, Any],
) -> dict[str, Any]:
    """Fetch a data availability statement from the publisher or Europe PMC."""
    doi = work.get("doi") or ""
    landing = work.get("landing_page_url") or ""
    urls: list[str] = []
    if doi.startswith("10.1038/"):
        urls.append("https://www.nature.com/articles/" + doi.split("/", 1)[1])
    if "nature.com/articles/" in landing:
        urls.append(landing.split("#", 1)[0])
    urls = dedupe(urls)

    attempts: list[dict[str, Any]] = []
    fetched_any = False
    for url in urls:
        try:
            page = client.get(
                url, headers={"User-Agent": BROWSER_UA}, accept="text/html"
            ).decode("utf-8", "ignore")
        except FetchError as exc:
            attempts.append({"url": url, "error": str(exc)})
            continue
        fetched_any = True
        sections = extract_nature_sections(page)
        data_section = None
        code_section = None
        for title, section in sections.items():
            if re.search(r"code", title, re.I):
                code_section = section
            elif re.search(r"data", title, re.I):
                data_section = section
        if data_section and data_section.get("text"):
            return {
                "found": True,
                "statement": truncate(data_section["text"], 8000),
                "code_statement": truncate(code_section["text"], 4000)
                if code_section
                else None,
                "source": "publisher",
                "source_url": url,
                "links": _normalize_links(data_section.get("links", []), url),
                "attempts": attempts,
                "fetched_any": True,
            }
        attempts.append({"url": url, "error": "no non-empty data availability section"})

    if doi:
        try:
            pmcid = _search_pmc(client, doi)
        except FetchError as exc:
            attempts.append({"url": "europepmc-search", "error": str(exc)})
            pmcid = None
        if pmcid:
            url = (
                "https://www.ebi.ac.uk/europepmc/webservices/rest/"
                f"{pmcid}/fullTextXML"
            )
            try:
                xml_text = client.get(
                    url, headers={"User-Agent": BROWSER_UA}, accept="application/xml"
                ).decode("utf-8", "ignore")
                fetched_any = True
                section = extract_pmc_statement(xml_text)
                if section:
                    return {
                        "found": True,
                        "statement": truncate(section["text"], 8000),
                        "code_statement": None,
                        "source": "europepmc",
                        "source_url": url,
                        "links": _normalize_links(section.get("links", []), url),
                        "attempts": attempts,
                        "fetched_any": True,
                    }
                attempts.append({"url": url, "error": "no data availability section"})
            except FetchError as exc:
                attempts.append({"url": url, "error": str(exc)})

    return {
        "found": False,
        "statement": "",
        "code_statement": None,
        "source": None,
        "source_url": None,
        "links": [],
        "attempts": attempts,
        "fetched_any": fetched_any,
    }


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

REPO_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "SRA",
        re.compile(
            r"\bSRA\b|Sequence Read Archive|\b(?:PRJNA|PRJEB|PRJDB|SRP|SRR|SRX)\d+\b",
            re.I,
        ),
    ),
    (
        "GEO",
        re.compile(r"\bGEO\b|Gene Expression Omnibus|\bGSE\d+\b", re.I),
    ),
    (
        "GenBank",
        re.compile(r"\bGenBank\b|NCBI Nucleotide|\bBioProject\b", re.I),
    ),
    (
        "DDBJ",
        re.compile(
            r"\bDDBJ\b|DNA Data Bank of Japan|\bDRA\d+\b|\bE-GEAD-\d+\b",
            re.I,
        ),
    ),
    (
        "GSA",
        re.compile(r"Genome Sequence Archive|\bGSA\b|\bCRA\d+\b|\bHRA\d+\b", re.I),
    ),
    ("CNGB", re.compile(r"China National GeneBank|\bCNGB\b|\bCNP\d+\b", re.I)),
    (
        "ENA",
        re.compile(r"European Nucleotide Archive|\bE-MTAB-\d+\b|\bERS\d+\b", re.I),
    ),
    ("PRIDE", re.compile(r"\bPRIDE\b|\bPXD\d+\b|ProteomeXchange", re.I)),
    ("MetaboLights", re.compile(r"MetaboLights|\bMTBLS\d+\b", re.I)),
    ("Zenodo", re.compile(r"\bZenodo\b", re.I)),
    ("figshare", re.compile(r"\bfigshare\b", re.I)),
    ("Dryad", re.compile(r"\bDryad\b", re.I)),
    ("OSF", re.compile(r"\bOSF\b|Open Science Framework", re.I)),
    ("PDB", re.compile(r"\bProtein Data Bank\b|\bRCSB PDB\b|\bPDB\b", re.I)),
    ("dbGaP", re.compile(r"\bdbGaP\b|\bphs\d+\b", re.I)),
    ("EGA", re.compile(r"European Genome-phenome Archive|\bEGA\b|\bEGAS\d+\b", re.I)),
    ("Mendeley Data", re.compile(r"Mendeley Data", re.I)),
    ("Dataverse", re.compile(r"\bDataverse\b", re.I)),
    ("Code Ocean", re.compile(r"Code Ocean", re.I)),
    ("Hugging Face", re.compile(r"Hugging ?Face", re.I)),
    ("Kaggle", re.compile(r"\bKaggle\b", re.I)),
]

CODE_REPO_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub", re.compile(r"\bGitHub\b|github\.com", re.I)),
    ("GitLab", re.compile(r"\bGitLab\b|gitlab\.com", re.I)),
    ("Zenodo", re.compile(r"\bZenodo\b", re.I)),
    ("Code Ocean", re.compile(r"Code Ocean", re.I)),
]

REPOSITORY_HOSTS = (
    "ncbi.nlm.nih.gov",
    "ncbi.nih.gov",
    "ebi.ac.uk",
    "zenodo.org",
    "figshare.com",
    "datadryad.org",
    "osf.io",
    "rcsb.org",
    "pdb.org",
    "proteomecentral.proteomexchange.org",
    "mendeley.com",
    "dataverse.harvard.edu",
    "codeocean.com",
    "huggingface.co",
    "kaggle.com",
    "doi.org",
    "ddbj.nig.ac.jp",
    "ngdc.cncb.ac.cn",
    "db.cngb.org",
)

CONTROLLED_RE = re.compile(
    r"\bdbGaP\b|European Genome-phenome Archive|\bEGA\b|\bEGAS\d+\b|"
    r"\bphs\d+\b|controlled[- ]access",
    re.I,
)
ON_REQUEST_RE = re.compile(
    r"upon (?:a )?(?:reasonable )?request|on (?:reasonable )?request|"
    r"from the corresponding auth(?:or|ors)|available from the lead contact|"
    r"available (?:upon|on) request",
    re.I,
)
NOT_APPLICABLE_RE = re.compile(
    r"\bnot applicable\b|no (?:new )?(?:data|datasets) were "
    r"(?:generated|collected|produced)|no data (?:were|was) generated|"
    r"does not apply|no primary data",
    re.I,
)
SUPPLEMENTARY_RE = re.compile(
    r"supplementary (?:information|material|table|data|file)|source data",
    re.I,
)

ACCESSION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SRA", re.compile(r"\b(PRJNA\d+|PRJEB\d+|PRJDB\d+|SRP\d+|SRR\d+|SRX\d+)\b")),
    ("GEO", re.compile(r"\b(GSE\d+)\b")),
    ("PRIDE", re.compile(r"\b(PXD\d+)\b")),
    ("ENA", re.compile(r"\b(E-MTAB-\d+)\b")),
    ("EGA", re.compile(r"\b(EGAS\d+)\b")),
    ("dbGaP", re.compile(r"\b(phs\d+)\b")),
    ("MetaboLights", re.compile(r"\b(MTBLS\d+)\b")),
    ("DDBJ-DRA", re.compile(r"\b(DRA\d+)\b")),
    ("DDBJ-GEA", re.compile(r"\b(E-GEAD-\d+)\b")),
    ("GSA", re.compile(r"\b(CRA\d+|HRA\d+|CNP\d+)\b")),
]


def is_repository_url(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in REPOSITORY_HOSTS)


def is_specific_repository_url(url: str) -> bool:
    """True only for links that point at a specific record/dataset.

    Homepages of resources that papers *use* (UniProt, AlphaFold DB, InterPro,
    RCSB PDB root, ...) are not evidence that the study's own data are public.
    """
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path.lower()
    segs = [s for s in path.split("/") if s]

    def host_is(domain: str) -> bool:
        return host == domain or host.endswith("." + domain)

    if host_is("ncbi.nlm.nih.gov") or host_is("ncbi.nih.gov"):
        return any(
            path.startswith(prefix)
            for prefix in (
                "/bioproject/",
                "/geo/",
                "/sra/",
                "/nuccore/",
                "/assembly/",
                "/genome/",
                "/projects/",
                "/biosample/",
                "/pmc/",
            )
        )
    if host_is("ebi.ac.uk"):
        return any(
            marker in path
            for marker in (
                "/pride/archive/projects/",
                "/biostudies/",
                "/metabolights/",
                "/ena/browser/",
                "/arrayexpress/",
            )
        )
    if host_is("uniprot.org") or host_is("alphafold.ebi.ac.uk"):
        return False
    if host_is("rcsb.org") or host_is("pdb.org"):
        return path.startswith("/structure/")
    if host_is("github.com") or host_is("gitlab.com"):
        return len(segs) >= 2
    if host_is("huggingface.co"):
        return len(segs) >= 2
    if host_is("zenodo.org"):
        return bool(segs) and segs[0] in ("record", "records", "doi")
    if host_is("figshare.com"):
        return len(segs) >= 2
    if host_is("datadryad.org"):
        return bool(segs)
    if host_is("osf.io"):
        return bool(segs)
    if host_is("mendeley.com"):
        return "datasets" in segs
    if host_is("dataverse.harvard.edu"):
        return "dataset.xhtml" in path
    if host_is("codeocean.com"):
        return len(segs) >= 2
    if host_is("kaggle.com"):
        return len(segs) >= 2
    if host_is("ddbj.nig.ac.jp"):
        return "resource" in segs
    if host_is("ngdc.cncb.ac.cn") or host_is("db.cngb.org"):
        return len(segs) >= 2
    if host_is("doi.org"):
        return len(segs) >= 2
    return False


def extract_accessions(text: str) -> list[str]:
    found: list[str] = []
    for _name, pattern in ACCESSION_PATTERNS:
        found.extend(pattern.findall(text))
    return dedupe([f for f in found if f])


def accession_url(accession: str) -> str | None:
    if re.fullmatch(r"(PRJNA|PRJEB|PRJDB)\d+", accession):
        return f"https://www.ncbi.nlm.nih.gov/bioproject/{accession}"
    if re.fullmatch(r"GSE\d+", accession):
        return f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}"
    if re.fullmatch(r"PXD\d+", accession):
        return f"https://www.ebi.ac.uk/pride/archive/projects/{accession}"
    if re.fullmatch(r"E-MTAB-\d+", accession):
        return f"https://www.ebi.ac.uk/biostudies/arrayexpress/studies/{accession}"
    if re.fullmatch(r"EGAS\d+", accession):
        return f"https://ega-archive.org/studies/{accession}"
    if re.fullmatch(r"MTBLS\d+", accession):
        return f"https://www.ebi.ac.uk/metabolights/{accession}"
    if re.fullmatch(r"SR[PXR]\d+", accession) or re.fullmatch(r"SRR\d+", accession):
        return f"https://www.ncbi.nlm.nih.gov/sra/{accession}"
    if re.fullmatch(r"phs\d+", accession):
        return f"https://www.ncbi.nlm.nih.gov/projects/gap/cgi-bin/study.cgi?study_id={accession}"
    if re.fullmatch(r"DRA\d+", accession):
        return f"https://ddbj.nig.ac.jp/resource/dra/{accession}"
    if re.fullmatch(r"E-GEAD-\d+", accession):
        return f"https://ddbj.nig.ac.jp/resource/gea/{accession}"
    if re.fullmatch(r"CRA\d+", accession):
        return f"https://ngdc.cncb.ac.cn/gsa/browse/{accession}"
    if re.fullmatch(r"HRA\d+", accession):
        return f"https://ngdc.cncb.ac.cn/gsa-human/browse/{accession}"
    return None


def classify_statement(text: str, links: list[str] | None = None) -> dict[str, Any]:
    text = re.sub(r"\s+", " ", text or "").strip()
    links = dedupe([u for u in (links or []) if u.startswith(("http://", "https://"))])
    repositories = [name for name, rx in REPO_PATTERNS if rx.search(text)]
    code_repositories = [name for name, rx in CODE_REPO_PATTERNS if rx.search(text)]
    accessions = extract_accessions(text)
    repo_links = [u for u in links if is_specific_repository_url(u)]
    generic_resource_links = [
        u for u in links if is_repository_url(u) and not is_specific_repository_url(u)
    ]
    if repo_links:
        repositories = dedupe(repositories + ["linked repository"])
    controlled = bool(CONTROLLED_RE.search(text))
    on_request = bool(ON_REQUEST_RE.search(text))
    not_applicable = bool(NOT_APPLICABLE_RE.search(text))
    supplementary = bool(SUPPLEMENTARY_RE.search(text))

    if controlled:
        classification = "controlled_access"
    elif repositories or repo_links:
        classification = "public_repository"
    elif on_request:
        classification = "on_request"
    elif not_applicable:
        classification = "not_applicable"
    elif supplementary:
        classification = "supplementary_only"
    elif len(text) < 5:
        classification = "missing"
    else:
        classification = "unclear"

    auto_links: list[str] = []
    for acc in accessions:
        url = accession_url(acc)
        if url:
            auto_links.append(url)
    auto_links = dedupe(auto_links)
    candidate_links = dedupe(links + auto_links)

    return {
        "classification": classification,
        "repositories": repositories,
        "code_repositories": code_repositories,
        "accessions": accessions,
        "on_request_clause": on_request,
        "controlled_access_clause": controlled,
        "not_applicable_clause": not_applicable,
        "supplementary_clause": supplementary,
        "links": candidate_links,
        "repo_links": repo_links,
        "generic_resource_links": generic_resource_links,
        "auto_links": auto_links,
    }
