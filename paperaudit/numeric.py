"""Low-signal checks on numeric columns.

These checks describe simple structure (constant columns, evenly spaced
values, heavy repetition). They are triage hints for human review, not
evidence that data were fabricated: real measurements, decoded categories
and exported tables can legitimately show the same structure.
"""

from __future__ import annotations

import math
from typing import Any, Iterable


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isfinite(float(value)):
            return float(value)
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _sample(values: list[float]) -> list[float]:
    out: list[float] = []
    for value in values[:8]:
        rounded = round(value, 9)
        out.append(int(rounded) if rounded.is_integer() else rounded)
    return out


def _is_constant(values: list[float], tolerance: float) -> bool:
    first = values[0]
    scale = max(1.0, abs(first), max(abs(v) for v in values))
    return all(abs(v - first) <= tolerance * scale for v in values)


def _common_step(values: list[float]) -> tuple[float, float] | None:
    diffs = [b - a for a, b in zip(values, values[1:])]
    if not diffs:
        return None
    step = sum(diffs) / len(diffs)
    if abs(step) <= 1e-12:
        return None
    scale = max(1.0, abs(step), max(abs(v) for v in values))
    tolerance = max(1e-9, scale * 1e-7)
    if all(abs(diff - step) <= tolerance for diff in diffs):
        return step, tolerance
    return None


def analyze_series(
    values: Iterable[Any],
    *,
    min_rows: int = 8,
) -> list[dict[str, Any]]:
    """Return structure findings for a numeric column.

    Each finding is ``{"kind", "rows", "detail", "sample"}``. Only findings
    that meet conservative minimum-length thresholds are returned.
    """

    numbers = [n for n in (_num(v) for v in values) if n is not None]
    rows = len(numbers)
    if rows < min_rows:
        return []
    findings: list[dict[str, Any]] = []

    scale = max(1.0, max(abs(v) for v in numbers))
    tolerance = max(1e-9, scale * 1e-9)
    if _is_constant(numbers, tolerance):
        findings.append(
            {
                "kind": "constant",
                "rows": rows,
                "detail": "all numeric values are equal",
                "sample": _sample(numbers),
            }
        )
        return findings

    step_info = _common_step(numbers)
    if step_info is not None:
        step, _ = step_info
        findings.append(
            {
                "kind": "arithmetic_sequence",
                "rows": rows,
                "detail": f"consecutive difference is approximately {round(step, 9)}",
                "sample": _sample(numbers),
            }
        )

    rounded = [round(v, 9) for v in numbers]
    unique = len(set(rounded))
    counts: dict[float, int] = {}
    for value in rounded:
        counts[value] = counts.get(value, 0) + 1
    max_count = max(counts.values())
    # Binary/indicator columns are excluded (unique <= 2); repeated
    # categories or rounded random draws can still trigger the finding.
    if (
        rows >= 12
        and unique >= 3
        and unique <= max(2, int(rows * 0.25))
        and max_count >= max(3, int(rows * 0.25))
    ):
        most_common = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        findings.append(
            {
                "kind": "repeated_values",
                "rows": rows,
                "detail": (
                    f"{unique} unique values among {rows} rows; "
                    f"most common value occurs {max_count} times"
                ),
                "sample": _sample([value for value, _ in most_common] + numbers[:3]),
            }
        )

    return findings


def count_unique(values: Iterable[Any]) -> int:
    return len({round(v, 9) for v in (_num(x) for x in values) if v is not None})
