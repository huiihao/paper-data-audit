from __future__ import annotations

import re
from typing import Any

# Fallback list used only when OpenAlex did not provide a host organization.
NATURE_PORTFOLIO_EXACT = {
    "nature",
    "nature communications",
    "nature cell biology",
    "nature medicine",
    "nature genetics",
    "nature biotechnology",
    "nature methods",
    "nature neuroscience",
    "nature immunology",
    "nature microbiology",
    "nature structural & molecular biology",
    "nature chemical biology",
    "nature metabolism",
    "nature ecology & evolution",
    "nature plants",
    "nature physics",
    "nature chemistry",
    "nature materials",
    "nature nanotechnology",
    "nature photonics",
    "nature electronics",
    "nature energy",
    "nature climate change",
    "nature sustainability",
    "nature food",
    "nature human behaviour",
    "nature aging",
    "nature cardiovascular research",
    "nature mental health",
    "nature machine intelligence",
    "nature computational science",
    "nature water",
    "nature cities",
    "nature protocols",
    "nature chemical engineering",
    "communications biology",
    "communications medicine",
    "communications chemistry",
    "communications physics",
    "communications earth & environment",
    "communications materials",
    "communications engineering",
    "scientific reports",
    "scientific data",
    "signal transduction and targeted therapy",
    "cell death & disease",
    "cell death & differentiation",
    "light: science & applications",
    "bone research",
    "blood cancer journal",
    "leukemia",
    "npj digital medicine",
    "npj precision oncology",
    "npj genomic medicine",
    "npj vaccines",
    "npj biofilms and microbiomes",
    "npj science of food",
    "npj climate and atmospheric science",
}


def is_nature_portfolio(work: dict[str, Any]) -> bool:
    hosts = [str(h).strip().lower() for h in work.get("host_organization_names") or []]
    if "nature portfolio" in hosts:
        return True
    name = (work.get("journal") or "").strip().lower()
    if not name:
        return False
    if name in NATURE_PORTFOLIO_EXACT:
        return True
    if name.startswith("nature ") or name.startswith("npj "):
        return True
    return False


def is_review_article(work: dict[str, Any]) -> bool:
    if (work.get("type") or "").lower() == "review":
        return True
    return (work.get("journal") or "").strip().lower().startswith("nature reviews")


# OpenAlex work types that represent primary research outputs.
PRIMARY_RESEARCH_TYPES = {"article", "letter", "data-paper"}

# Corrections, retraction notices, editorials and opinion pieces are indexed
# as articles by some sources but do not carry original data.
NON_RESEARCH_TITLE_RE = re.compile(
    r"^(?:Author Correction|Publisher Correction|Retraction Note|Correction to|"
    r"Erratum|Editorial|News & Views|Matters Arising|Correspondence|"
    r"Comment on|Reply to)\b",
    re.I,
)


def is_primary_research(work: dict[str, Any]) -> bool:
    """Whether a work is a primary research output with auditable data."""
    if (work.get("type") or "").lower() not in PRIMARY_RESEARCH_TYPES:
        return False
    title = (work.get("title") or "").strip()
    if NON_RESEARCH_TITLE_RE.match(title):
        return False
    return True
