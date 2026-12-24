"""Figure extraction and whole-figure duplicate checks.

Whole-figure SHA-256 catches exact byte reuse.  When Pillow is available a
dHash and a pHash are added for near-duplicate triage across the corpus.
These hashes do not detect cropped, rotated or sub-panel reuse; they are
deliberately conservative triage signals, not findings of misconduct.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
import urllib.parse
from itertools import combinations
from typing import Any

from .http import BROWSER_UA, FetchError, HttpClient, PayloadTooLarge

FIGURE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

DEFAULT_THRESHOLDS: dict[str, float] = {
    "phash_max": 6,
    "dhash_max": 6,
    "aspect_log_max": 0.25,
    "min_detail_stddev": 5.0,
}


def _strip_tags(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


def _attrs(tag: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in re.finditer(
        r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>`]+))""",
        tag,
    ):
        value = match.group(2)
        if value is None:
            value = match.group(3)
        if value is None:
            value = match.group(4) or ""
        attrs[match.group(1).lower()] = (
            value.replace("&amp;", "&").replace("&quot;", '"').strip()
        )
    return attrs


def _natural_key(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def _canonical_media_url(url: str, size: str = "lw1200") -> str:
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    parts = urllib.parse.urlsplit(url)
    path = re.sub(
        r"/(?:lw\d+|m\d+|w\d+|full|original)(?=/)",
        f"/{size}",
        parts.path,
        count=1,
        flags=re.I,
    )
    return urllib.parse.urlunsplit((parts.scheme or "https", parts.netloc, path, "", ""))


def _doi_suffix(doi: str) -> str:
    doi = (doi or "").strip().lower()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
    if not doi.startswith("10.1038/"):
        return ""
    return doi[len("10.1038/") :]


def nature_article_url(doi: str) -> str | None:
    suffix = _doi_suffix(doi)
    if not suffix:
        return None
    return "https://www.nature.com/articles/" + urllib.parse.quote(suffix, safe=".-_") 


def _media_match(url: str, doi_suffix: str) -> tuple[str, str] | None:
    """Return (path_kind, filename) for an article figure, else None."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.netloc.lower() != "media.springernature.com":
        return None
    path = urllib.parse.unquote(parts.path)
    match = re.search(
        r"/springer-static/(image|esm)/art:10\.1038/([^/]+)/MediaObjects/([^/]+)$",
        path,
        re.I,
    )
    if not match:
        return None
    if match.group(2).lower() != doi_suffix:
        return None
    return match.group(1).lower(), match.group(3)


def _figure_label(alt: str, filename: str, kind: str, anchor_text: str = "") -> str:
    text = anchor_text if kind == "extended_data" and anchor_text else alt
    match = re.search(
        r"(Extended Data\s+)?Fig(?:ure)?\.?\s*([A-Za-z0-9]+)", text or "", re.I
    )
    if match:
        prefix = "Extended Data Fig. " if kind == "extended_data" else "Fig. "
        return prefix + match.group(2).upper()
    file_match = re.search(r"_(Fig[^_]+)_(?:HTML|ESM)", filename, re.I)
    if file_match:
        value = file_match.group(1)
        number = re.sub(r"^Fig", "", value, flags=re.I) or value
        prefix = "Extended Data Fig. " if kind == "extended_data" else "Fig. "
        return prefix + number.upper()
    return ("Extended Data " if kind == "extended_data" else "") + filename


def extract_figures(html: str, doi: str) -> list[dict[str, Any]]:
    """Extract main and Extended Data figure URLs for the given article DOI."""
    suffix = _doi_suffix(doi)
    if not suffix or not html:
        return []
    found: list[dict[str, Any]] = []

    def add(
        url: str,
        *,
        kind: str,
        alt: str = "",
        anchor_text: str = "",
    ) -> None:
        match = _media_match(url, suffix)
        if not match:
            return
        path_kind, filename = match
        lower = filename.lower()
        if "moesm" in lower or "fig" not in lower:
            return
        if path_kind == "image" and kind != "main":
            return
        if path_kind == "esm" and kind != "extended_data":
            return
        if not lower.endswith(FIGURE_EXTENSIONS):
            return
        # Nature reuses a page thumbnail named ``..._Figa_HTML.png`` (often a
        # duplicate of one main figure) that has no figure caption.  It is not
        # a numbered article figure and would create false within-paper
        # duplicate pairs.
        if not re.search(r"Fig(?:ure)?\d", filename, re.I):
            return
        canonical = _canonical_media_url(url)
        found.append(
            {
                "label": _figure_label(alt, filename, kind, anchor_text),
                "kind": kind,
                "url": canonical,
                "filename": filename,
            }
        )

    for match in re.finditer(r"<img\b([^>]*)>", html, re.I):
        attrs = _attrs("<img " + match.group(1) + ">")
        url = attrs.get("src") or attrs.get("data-src") or ""
        if url:
            add(url, kind="main", alt=attrs.get("alt", ""))

    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html, re.I | re.S):
        attrs = _attrs("<a " + match.group(1) + ">")
        url = attrs.get("data-supp-info-image") or ""
        if url:
            add(
                url,
                kind="extended_data",
                anchor_text=_strip_tags(match.group(2)),
            )

    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for item in found:
        deduped.setdefault((item["kind"], item["label"]), item)
    order = {"main": 0, "extended_data": 1}
    return sorted(
        deduped.values(),
        key=lambda item: (order.get(item["kind"], 9), _natural_key(item["label"])),
    )


def _pil_modules():
    try:
        from PIL import Image, ImageOps, ImageStat
    except Exception:  # noqa: BLE001 - optional dependency
        return None
    return Image, ImageOps, ImageStat


def _resampling(Image) -> Any:
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def _dhash(gray, image_module) -> str:
    small = gray.resize((9, 8), _resampling(image_module))
    pixels = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def _phash(gray, image_module) -> str:
    small = gray.resize((32, 32), _resampling(image_module))
    pixels = small.load()
    cos_u = [
        [math.cos(math.pi * (2 * x + 1) * u / 64.0) for x in range(32)]
        for u in range(8)
    ]
    cos_v = [
        [math.cos(math.pi * (2 * y + 1) * v / 64.0) for y in range(32)]
        for v in range(8)
    ]
    rows = [[float(pixels[x, y]) for x in range(32)] for y in range(32)]
    partial = [[0.0] * 32 for _ in range(8)]
    for u in range(8):
        cu = cos_u[u]
        for y in range(32):
            row = rows[y]
            partial[u][y] = sum(row[x] * cu[x] for x in range(32))
    coeffs: list[float] = []
    for u in range(8):
        for v in range(8):
            cv = cos_v[v]
            coeffs.append(sum(partial[u][y] * cv[y] for y in range(32)))
    median = sorted(coeffs)[len(coeffs) // 2]
    bits = 0
    for value in coeffs:
        bits = (bits << 1) | (1 if value > median else 0)
    return f"{bits:016x}"


def hash_image(data: bytes) -> dict[str, Any]:
    """Return dimensions, detail level and perceptual hashes for image bytes."""
    modules = _pil_modules()
    if modules is None:
        raise RuntimeError("Pillow is not installed")
    Image, ImageOps, ImageStat = modules
    with Image.open(io.BytesIO(data)) as opened:
        opened.load()
        fmt = opened.format or ""
        image = ImageOps.exif_transpose(opened)
        if image.mode in ("RGBA", "LA") or "transparency" in image.info:
            rgba = image.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            image = Image.alpha_composite(background, rgba)
        gray = image.convert("L")
        width, height = gray.size
        if width <= 0 or height <= 0:
            raise ValueError("image has no pixels")
        detail = float(ImageStat.Stat(gray).stddev[0])
        return {
            "format": fmt,
            "width": width,
            "height": height,
            "detail_stddev": round(detail, 3),
            "dhash": _dhash(gray, Image),
            "phash": _phash(gray, Image),
        }


def hamming_hex(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 64
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except ValueError:
        return 64


def compare_features(
    a: dict[str, Any],
    b: dict[str, Any],
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any] | None:
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    if not a.get("phash") or not b.get("phash") or not a.get("dhash") or not b.get("dhash"):
        return None
    if a.get("sha256") and a.get("sha256") == b.get("sha256"):
        return None
    width_a, height_a = a.get("width"), a.get("height")
    width_b, height_b = b.get("width"), b.get("height")
    if not all(isinstance(v, int) and v > 0 for v in (width_a, height_a, width_b, height_b)):
        return None
    if (
        float(a.get("detail_stddev") or 0) < limits["min_detail_stddev"]
        or float(b.get("detail_stddev") or 0) < limits["min_detail_stddev"]
    ):
        return None
    aspect_delta = abs(
        math.log((width_a / height_a) / (width_b / height_b))
    )
    if aspect_delta > limits["aspect_log_max"]:
        return None
    phash_distance = hamming_hex(a["phash"], b["phash"])
    dhash_distance = hamming_hex(a["dhash"], b["dhash"])
    if (
        phash_distance <= limits["phash_max"]
        and dhash_distance <= limits["dhash_max"]
    ):
        return {
            "phash_distance": phash_distance,
            "dhash_distance": dhash_distance,
            "aspect_log_delta": round(aspect_delta, 4),
        }
    return None


def _figure_ref(fig: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": fig.get("label"),
        "kind": fig.get("kind"),
        "url": fig.get("url"),
        "filename": fig.get("filename"),
        "status": fig.get("status"),
        "sha256": fig.get("sha256"),
        "bytes": fig.get("bytes"),
        "width": fig.get("width"),
        "height": fig.get("height"),
        "dhash": fig.get("dhash"),
        "phash": fig.get("phash"),
        "detail_stddev": fig.get("detail_stddev"),
        "error": fig.get("error"),
    }


def inspect_figures(
    client: HttpClient,
    figures: list[dict[str, Any]],
    *,
    max_bytes: int = 30_000_000,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Fetch figures, hash them, and compare figures inside one paper."""
    records: list[dict[str, Any]] = []
    notes: list[str] = []
    has_pil = _pil_modules() is not None
    if not has_pil and figures:
        notes.append(
            "Pillow is not installed; only exact SHA-256 duplicates were checked. "
            "Install Pillow for perceptual hashes."
        )

    for figure in figures:
        record: dict[str, Any] = {
            "label": figure.get("label"),
            "kind": figure.get("kind"),
            "url": figure.get("url"),
            "filename": figure.get("filename"),
            "status": "failed",
            "sha256": None,
            "bytes": None,
            "width": None,
            "height": None,
            "dhash": None,
            "phash": None,
            "detail_stddev": None,
            "error": None,
        }
        try:
            data = client.get(
                str(figure.get("url") or ""),
                headers={"User-Agent": BROWSER_UA},
                accept="image/avif,image/webp,image/png,image/jpeg,image/gif,*/*;q=0.8",
                max_bytes=max_bytes,
            )
            record["sha256"] = hashlib.sha256(data).hexdigest()
            record["bytes"] = len(data)
            if has_pil:
                features = hash_image(data)
                record.update(
                    {
                        "status": "hashed",
                        "width": features["width"],
                        "height": features["height"],
                        "detail_stddev": features["detail_stddev"],
                        "dhash": features["dhash"],
                        "phash": features["phash"],
                    }
                )
            else:
                record["status"] = "exact_only"
        except PayloadTooLarge as exc:
            record["status"] = "too_large"
            record["error"] = str(exc)
        except FetchError as exc:
            record["status"] = "failed"
            record["error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - malformed images vary
            record["status"] = "failed"
            record["error"] = f"{type(exc).__name__}: {exc}"
        records.append(record)

    usable = [r for r in records if r["status"] in ("hashed", "exact_only") and r["sha256"]]
    exact_pairs: list[dict[str, Any]] = []
    by_sha: dict[str, list[dict[str, Any]]] = {}
    for record in usable:
        by_sha.setdefault(record["sha256"], []).append(record)
    for sha, group in by_sha.items():
        if len(group) < 2:
            continue
        for a, b in combinations(group, 2):
            exact_pairs.append(
                {
                    "a": a["label"],
                    "b": b["label"],
                    "a_kind": a["kind"],
                    "b_kind": b["kind"],
                    "evidence": "exact_sha256",
                    "sha256": sha,
                    "phash_distance": 0,
                    "dhash_distance": 0,
                    "aspect_log_delta": 0.0,
                }
            )

    near_pairs: list[dict[str, Any]] = []
    if has_pil:
        for a, b in combinations(
            [r for r in usable if r["status"] == "hashed" and r["phash"]], 2
        ):
            if a["sha256"] == b["sha256"]:
                continue
            match = compare_features(a, b, thresholds)
            if match:
                near_pairs.append(
                    {
                        "a": a["label"],
                        "b": b["label"],
                        "a_kind": a["kind"],
                        "b_kind": b["kind"],
                        "evidence": "perceptual_hash",
                        "sha256": None,
                        **match,
                    }
                )
    pairs = (exact_pairs + near_pairs)[:200]
    signals: list[str] = []
    if exact_pairs:
        signals.append("image_exact_duplicate_within_paper")
    if near_pairs:
        signals.append("image_near_duplicate_within_paper")
    failed = [r for r in records if r["status"] == "failed"]
    too_large = [r for r in records if r["status"] == "too_large"]
    if failed:
        signals.append("image_fetch_failed")
    if too_large:
        signals.append("image_too_large")
    status = "no_figures"
    if figures:
        status = "partial" if (failed or too_large) else "checked"
    return {
        "status": status,
        "figures_found": len(figures),
        "figures_fetched": len(usable),
        "figures_failed": len(failed) + len(too_large),
        "figures": [_figure_ref(r) for r in records],
        "intra_paper_signals": signals[:2],
        "intra_paper_pairs": pairs,
        "signals": signals,
        "notes": notes + (
            ["Some figures could not be fetched or were over the size limit."]
            if failed or too_large
            else []
        ),
    }
