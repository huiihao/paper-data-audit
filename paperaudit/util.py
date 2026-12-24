from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utcnow() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def utcdate() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ascii_fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def name_key(name: str) -> str:
    """Comparison key for person names: alphanumerics only, case-insensitive.

    'Kun-Liang Guan' and 'Kunliang Guan' both become 'kunliangguan'.
    """
    name = ascii_fold(name).lower()
    return re.sub(r"[^a-z0-9]+", "", name)


def strip_degrees(name: str) -> str:
    """Remove trailing degree/honorific fragments such as 'M.D. Ph.D.'."""
    name = (name or "").strip()
    while True:
        cleaned = re.sub(
            r"(?i)[,，;；\s]*(?:Ph\.?\s*D\.?|M\.?\s*D\.?|M\.?B\.?B\.?S\.?)\s*$",
            "",
            name,
        ).strip()
        cleaned = re.sub(r"[,，;；\s]+$", "", cleaned).strip()
        if cleaned == name:
            return cleaned
        name = cleaned


def slugify(text: str, max_len: int = 80) -> str:
    text = ascii_fold(text).lower()
    text = re.sub(r"[^a-z0-9._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-.")
    return text[:max_len] or "item"


def truncate(text: str, limit: int = 4000) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def dedupe(items: list[Any]) -> list[Any]:
    seen: set[Any] = set()
    out: list[Any] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out
