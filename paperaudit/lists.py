from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import read_json, write_json


def _researcher_index(root: Path) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for path in sorted((root / "data" / "institutions").glob("*/roster.json")):
        roster = read_json(path)
        for person in roster.get("researchers", []):
            index[person["id"]] = person
    return index


def _summary_paths(root: Path) -> list[Path]:
    return sorted((root / "data" / "summaries").glob("*/*.json"))


def _summary_list(root: Path) -> list[dict[str, Any]]:
    return [read_json(p) for p in _summary_paths(root)]


def build_lists(root: Path) -> dict[str, Any]:
    root = Path(root)
    people = _researcher_index(root)
    summaries = _summary_list(root)

    whitelist: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []
    official: list[dict[str, Any]] = []
    insufficient: list[dict[str, Any]] = []
    no_target: list[dict[str, Any]] = []

    for s in summaries:
        person = people.get(s["researcher_id"], {})
        base = {
            "researcher_id": s["researcher_id"],
            "name_en": s.get("name_en"),
            "name_zh": s.get("name_zh"),
            "lab": s.get("lab"),
            "profile_url": s.get("profile_url"),
            "last_checked": s.get("last_checked"),
        }
        if s["status"] == "transparent":
            whitelist.append(
                {
                    **base,
                    "status": "transparent",
                    "target_papers": s["target_papers"],
                    "verified_public": s["verified_public"],
                    "controlled_access": s["controlled_access"],
                    "not_applicable": s["not_applicable"],
                    "scope": s.get("scope"),
                    "caveat": s.get("caveat"),
                }
            )
        elif s["status"] == "needs_review":
            flags.append(
                {
                    **base,
                    "status": "needs_review",
                    "target_papers": s["target_papers"],
                    "needs_review": s["needs_review"],
                    "unverified": s["unverified"],
                    "not_checked": s["not_checked"],
                    "signal_counts": s.get("signal_counts", {}),
                    "caveat": s.get("caveat"),
                    "note": (
                        "Machine-generated transparency signal only. "
                        "Not a finding of misconduct."
                    ),
                }
            )
        elif s["status"] == "official_action":
            official.append({**base, "status": "official_action"})
        elif s["status"] == "no_target_papers":
            no_target.append(
                {
                    **base,
                    "status": "no_target_papers",
                    "works_total": s.get("works_total"),
                    "caveat": s.get("caveat"),
                }
            )
        else:
            insufficient.append(
                {
                    **base,
                    "status": s["status"],
                    "target_papers": s["target_papers"],
                    "not_checked": s["not_checked"],
                    "unverified": s["unverified"],
                    "supplementary_only": s["supplementary_only"],
                    "caveat": s.get("caveat"),
                }
            )

    # Researchers who are resolved to an OpenAlex author but have not been
    # audited yet must remain visible: silence would look like a clean result.
    audited_ids = {s["researcher_id"] for s in summaries}
    for rid, person in sorted(people.items()):
        if person.get("openalex_author_id") and rid not in audited_ids:
            insufficient.append(
                {
                    "researcher_id": rid,
                    "name_en": person.get("name_en"),
                    "name_zh": person.get("name_zh"),
                    "lab": person.get("lab"),
                    "profile_url": person.get("profile_url"),
                    "status": "not_audited",
                    "target_papers": 0,
                    "not_checked": 0,
                    "unverified": 0,
                    "supplementary_only": 0,
                    "caveat": (
                        "OpenAlex author is resolved, but works/audit have not "
                        "been run for this researcher yet."
                    ),
                }
            )

    # Researchers whose OpenAlex identity could not be resolved.
    unresolved = []
    for rid, person in sorted(people.items()):
        if not person.get("openalex_author_id"):
            unresolved.append(
                {
                    "researcher_id": rid,
                    "name_en": person.get("name_en"),
                    "name_zh": person.get("name_zh"),
                    "profile_url": person.get("profile_url"),
                    "openalex_match": person.get("openalex_match"),
                }
            )

    # Human-reviewed watchlist entries are curated files under data/watchlist.
    watchlist: list[dict[str, Any]] = []
    watchlist_dir = root / "data" / "watchlist"
    if watchlist_dir.exists():
        for path in sorted(watchlist_dir.glob("*.json")):
            entry = read_json(path)
            review = entry.get("maintainer_review") or {}
            if review.get("decision") != "accepted":
                continue
            if entry.get("status") == "cleared":
                continue
            person = people.get(entry.get("researcher_id"), {})
            watchlist.append(
                {
                    "researcher_id": entry.get("researcher_id"),
                    "name_en": person.get("name_en"),
                    "name_zh": person.get("name_zh"),
                    "profile_url": person.get("profile_url"),
                    "status": entry.get("status"),
                    "claims": entry.get("claims", []),
                    "evidence_bundle": entry.get("evidence_bundle"),
                    "submitted_by": entry.get("submitted_by"),
                    "right_of_reply": entry.get("right_of_reply"),
                    "maintainer_review": review,
                    "caveat": (
                        "Human-reviewed entry. Status describes an open "
                        "evidence review, not a legal or institutional finding."
                    ),
                }
            )

    data = {
        "schema_version": "1.0",
        "generated_at": _now(),
        "whitelist": sorted(whitelist, key=lambda x: x["researcher_id"]),
        "transparency_flags": sorted(flags, key=lambda x: x["researcher_id"]),
        "official_actions": sorted(official, key=lambda x: x["researcher_id"]),
        "insufficient_information": sorted(
            insufficient, key=lambda x: x["researcher_id"]
        ),
        "no_target_papers": sorted(no_target, key=lambda x: x["researcher_id"]),
        "unresolved_authors": sorted(unresolved, key=lambda x: x["researcher_id"]),
        "watchlist": sorted(watchlist, key=lambda x: x.get("researcher_id") or ""),
    }
    return data


def _now() -> str:
    from .util import utcnow

    return utcnow()


def render_lists_markdown(data: dict[str, Any]) -> str:
    lines = [
        "# 名单说明 (auto-generated)",
        "",
        f"Generated at: {data['generated_at']}",
        "",
        "> 这些名单是**数据透明度检查结果**，不是造假认定，也不是科研诚信担保。",
        "",
        "| 名单 | 含义 | 数量 |",
        "| --- | --- | --- |",
        f"| whitelist | 检查范围内的论文均可核验到公开数据（或受控访问） | {len(data['whitelist'])} |",
        f"| transparency_flags | 论文存在数据可得性缺口，需人工复核，**不等于指控** | {len(data['transparency_flags'])} |",
        f"| official_actions | 已撤稿/更正等官方记录 | {len(data['official_actions'])} |",
        f"| insufficient_information | 信息不足或尚未审计，暂不能判断 | {len(data['insufficient_information'])} |",
        f"| no_target_papers | 身份已确认，但 2015 年以来在范围内没有目标论文 | {len(data['no_target_papers'])} |",
        f"| unresolved_authors | OpenAlex 作者身份未能自动确认 | {len(data['unresolved_authors'])} |",
        f"| watchlist | 人工复核后的证据包列表（需 PR + 证据） | {len(data['watchlist'])} |",
        "",
    ]
    if data["whitelist"]:
        lines += ["## 白名单 (transparent)", "", "| 研究者 | 实验室 | 已核验论文 | 最后检查 |", "| --- | --- | --- | --- |"]
        for e in data["whitelist"]:
            lines.append(
                f"| {e.get('name_zh') or ''} {e.get('name_en') or ''} | {e.get('lab') or ''} | {e.get('target_papers')} | {e.get('last_checked')} |"
            )
        lines.append("")
    if data["transparency_flags"]:
        lines += ["## 数据可得性待核验 (transparency_flags)", "", "| 研究者 | 实验室 | 目标论文 | 待核验 | 信号 |", "| --- | --- | --- | --- | --- |"]
        for e in data["transparency_flags"]:
            signals = ", ".join(f"{k}×{v}" for k, v in e.get("signal_counts", {}).items() if k not in ("link_reachable", "public_data_verified"))
            lines.append(
                f"| {e.get('name_zh') or ''} {e.get('name_en') or ''} | {e.get('lab') or ''} | {e.get('target_papers')} | {e.get('needs_review')} | {signals} |"
            )
        lines.append("")
    if data["watchlist"]:
        lines += ["## 人工复核观察名单 (watchlist)", "", "| 研究者 | 状态 | 提交者 | 证据包 |", "| --- | --- | --- | --- |"]
        for e in data["watchlist"]:
            lines.append(
                f"| {e.get('name_zh') or ''} {e.get('name_en') or ''} | {e.get('status')} | {(e.get('submitted_by') or {}).get('github') or ''} | {e.get('evidence_bundle')} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def write_lists(root: Path, data: dict[str, Any]) -> None:
    root = Path(root)
    out_dir = root / "data" / "lists"
    out_dir.mkdir(parents=True, exist_ok=True)
    mapping = {
        "whitelist.json": data["whitelist"],
        "transparency-flags.json": data["transparency_flags"],
        "official-actions.json": data["official_actions"],
        "insufficient-information.json": data["insufficient_information"],
        "no-target-papers.json": data["no_target_papers"],
        "unresolved-authors.json": data["unresolved_authors"],
        "watchlist.json": data["watchlist"],
    }
    for filename, payload in mapping.items():
        write_json(
            out_dir / filename,
            {
                "schema_version": "1.0",
                "generated_at": data["generated_at"],
                "entries": payload,
            },
        )
    (out_dir / "README.md").write_text(
        render_lists_markdown(data), encoding="utf-8"
    )


def list_files(root: Path) -> list[Path]:
    out_dir = Path(root) / "data" / "lists"
    if not out_dir.exists():
        return []
    return sorted(out_dir.glob("*"))


def load_lists(root: Path) -> dict[str, Any]:
    out_dir = Path(root) / "data" / "lists"
    names = {
        "whitelist": "whitelist.json",
        "transparency_flags": "transparency-flags.json",
        "official_actions": "official-actions.json",
        "insufficient_information": "insufficient-information.json",
        "no_target_papers": "no-target-papers.json",
        "unresolved_authors": "unresolved-authors.json",
        "watchlist": "watchlist.json",
    }
    out: dict[str, Any] = {}
    for key, filename in names.items():
        path = out_dir / filename
        out[key] = read_json(path).get("entries", []) if path.exists() else []
    return out
