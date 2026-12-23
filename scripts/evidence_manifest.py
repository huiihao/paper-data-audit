#!/usr/bin/env python3
"""Seal or verify an evidence bundle used by watchlist entries.

Usage:
  python scripts/evidence_manifest.py seal data/evidence/WL-2026-0001
  python scripts/evidence_manifest.py check data/evidence/WL-2026-0001
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from paperaudit.util import read_json, sha256_file, utcnow, write_json


def collect(bundle: Path) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for path in sorted(bundle.rglob("*")):
        if not path.is_file() or path.name == "manifest.json":
            continue
        rel = path.relative_to(bundle).as_posix()
        entries.append(
            {
                "path": rel,
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
        )
    return entries


def seal(bundle: Path, bundle_id: str | None) -> int:
    bundle = bundle.resolve()
    if not bundle.is_dir():
        print(f"not a directory: {bundle}", file=sys.stderr)
        return 1
    files = collect(bundle)
    if not files:
        print("bundle has no evidence files", file=sys.stderr)
        return 1
    manifest_path = bundle / "manifest.json"
    existing = read_json(manifest_path) if manifest_path.exists() else {}
    write_json(
        manifest_path,
        {
            "schema_version": "1.0",
            "bundle_id": bundle_id or existing.get("bundle_id") or bundle.name,
            "sealed_at": utcnow(),
            "files": files,
        },
    )
    print(f"sealed {len(files)} file(s) in {bundle}")
    return 0


def check(bundle: Path) -> int:
    bundle = bundle.resolve()
    manifest_path = bundle / "manifest.json"
    if not manifest_path.exists():
        print("missing manifest.json", file=sys.stderr)
        return 1
    manifest = read_json(manifest_path)
    files = manifest.get("files") or []
    errors: list[str] = []
    listed: set[str] = set()
    for item in files:
        rel = str(item.get("path", ""))
        listed.add(rel)
        target = bundle / rel
        if not target.is_file():
            errors.append(f"missing file: {rel}")
        elif sha256_file(target) != item.get("sha256"):
            errors.append(f"sha256 mismatch: {rel}")
    for path in sorted(bundle.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            rel = path.relative_to(bundle).as_posix()
            if rel not in listed:
                errors.append(f"unlisted file: {rel}")
    if errors:
        for err in errors:
            print(f"ERROR {err}")
        return 1
    print(f"evidence bundle OK ({len(files)} file(s))")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("seal", help="(re)compute manifest.json for a bundle")
    p.add_argument("bundle")
    p.add_argument("--bundle-id")
    p = sub.add_parser("check", help="verify manifest.json against bundle files")
    p.add_argument("bundle")
    args = parser.parse_args(argv)
    bundle = Path(args.bundle)
    if args.command == "seal":
        return seal(bundle, args.bundle_id)
    return check(bundle)


if __name__ == "__main__":
    raise SystemExit(main())
