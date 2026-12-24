"""Low-signal checks on numeric columns.

These checks describe simple structure (constant columns, evenly spaced
values, heavy repetition, repeated blocks, digit distributions). They are
triage hints for human review, not evidence that data were fabricated: real
measurements, decoded categories and exported tables can legitimately show
the same structure. Digit tests use a conservative alpha and fixed
assumptions (see docs/forensics.md); many columns will not be suitable.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


EXACT_ALPHA = 1e-4
MIN_TERMINAL_DIGIT_ROWS = 50
MIN_BENFORD_ROWS = 100
MIN_REPEATED_BLOCK = 5
MAX_REPEATED_BLOCKS = 3
_DECIMAL_TEXT_RE = re.compile(r"^[+-]?\d+(?:\.(\d+))?$")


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


def _gser(a: float, x: float) -> float:
    """Regularized lower incomplete gamma P(a, x), series expansion."""
    ap = a
    total = 1.0 / a
    delta = total
    for _ in range(1000):
        ap += 1.0
        delta *= x / ap
        total += delta
        if abs(delta) < abs(total) * 1e-15:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gcf(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x), continued fraction."""
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b if abs(b) > tiny else 1.0 / tiny
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gammaincc(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x)."""
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        return 1.0 - _gser(a, x)
    return _gcf(a, x)


def _chi_square(counts: list[int], expected: list[float]) -> tuple[float, float]:
    """Chi-square statistic and survival p-value for observed counts."""
    total = sum(counts)
    if total <= 0:
        return 0.0, 1.0
    statistic = 0.0
    for observed, probability in zip(counts, expected):
        expected_count = total * probability
        if expected_count > 0:
            statistic += (observed - expected_count) ** 2 / expected_count
    degrees = len(counts) - 1
    p_value = _gammaincc(degrees / 2.0, statistic / 2.0)
    return statistic, p_value


def _numeric_text(value: Any) -> str | None:
    """Canonical non-scientific decimal text used for digit extraction.

    Trailing zeros in original *strings* are retained (``"1.230"`` would
    otherwise hide a recorded final zero). For Python floats they are just
    binary representation noise, so they are removed.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        if not math.isfinite(number):
            return None
    elif isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        text = str(value) if isinstance(value, int) else repr(round(value, 10))
    else:
        return None
    try:
        decimal = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not decimal.is_finite():
        return None
    fixed = format(decimal, "f")
    if not isinstance(value, str) and "." in fixed:
        fixed = fixed.rstrip("0").rstrip(".")
    return fixed or "0"


def _last_digit(value: Any) -> int | None:
    text = _numeric_text(value)
    if not text:
        return None
    return int(text[-1]) if text[-1].isdigit() else None


def _leading_digit(value: Any) -> int | None:
    text = _numeric_text(value)
    if not text:
        return None
    digits = text.lstrip("+-").replace(".", "").lstrip("0")
    return int(digits[0]) if digits and digits[0].isdigit() else None


def _p_text(p_value: float) -> str:
    if p_value <= 0.0:
        return "<1e-300"
    return f"{p_value:.3g}"


def _informative_block(block: list[Any]) -> bool:
    """A repeated block must contain a real pattern, not mostly one filler."""
    length = len(block)
    if length < MIN_REPEATED_BLOCK:
        return False
    distinct = len(set(block))
    needed = max(3, min(5, length // 2))
    if distinct < needed:
        return False
    top = max(Counter(block).values())
    return top / length <= 0.7


def _terminal_digit_suitable(raw_values: list[Any]) -> bool:
    """Only test last digits when the recorded precision is meaningful.

    Writer software commonly drops trailing zeros (for example ``1.230`` is
    saved as ``1.23``). A uniform last-digit null is then false because 0 can
    never appear. Requiring one fixed decimal width, plain decimal text, at
    most eight decimals, and few exact zeros removes that artifact. CSV/TSV
    strings are the main intended input; binary floats are excluded because
    their stored tail digits are representation noise.
    """
    if len(raw_values) < MIN_TERMINAL_DIGIT_ROWS:
        return False
    decimal_widths: set[int] = set()
    zeros = 0
    for value in raw_values:
        if not isinstance(value, str):
            return False
        text = value.strip().replace(",", "")
        match = _DECIMAL_TEXT_RE.match(text)
        if not match:
            return False
        width = len(match.group(1) or "")
        if width > 8:
            return False
        decimal_widths.add(width)
        if float(text) == 0.0:
            zeros += 1
    if len(decimal_widths) != 1:
        return False
    return zeros / len(raw_values) <= 0.1


def _benford_suitable(raw_values: list[Any], numbers: list[float]) -> bool:
    """Benford applies to positive magnitudes across orders, not ranks/zeros."""
    if len(numbers) < MIN_BENFORD_ROWS:
        return False
    if any(value <= 0.0 for value in numbers):
        return False
    if max(numbers) / min(numbers) < 10.0:
        return False
    if all(abs(value - round(value)) < 1e-9 for value in numbers):
        unique = len({int(round(value)) for value in numbers})
        # Dense integer ranges are usually row indices, ranks or IDs.
        if unique >= 0.5 * len(numbers):
            return False
        if max(numbers) - min(numbers) + 1 <= 2 * unique:
            return False
    return True


def _repeated_block_findings(values: list[float]) -> list[dict[str, Any]]:
    """Find long identical consecutive blocks at non-overlapping positions.

    Only exact (rounded) repeats of at least ``MIN_REPEATED_BLOCK`` values are
    considered. A run of one repeated value is not a copied *pattern* (that is
    covered by ``repeated_values``), and overlapping matches are ignored: two
    intervals must be disjoint. The comparison budget keeps highly repetitive
    columns bounded.
    """
    sequence = [round(value, 9) for value in values]
    rows = len(sequence)
    if rows < 2 * MIN_REPEATED_BLOCK:
        return []
    if max(Counter(sequence).values()) / rows >= 0.5:
        # Sparse matrices (e.g. gene-expression tables with thousands of
        # zeros) otherwise produce blocks of filler values that are not
        # copied patterns.
        return []
    buckets: dict[tuple[float, ...], list[int]] = {}
    candidates: list[tuple[int, int, int]] = []
    comparisons = 0
    for start in range(rows - MIN_REPEATED_BLOCK + 1):
        key = tuple(sequence[start : start + MIN_REPEATED_BLOCK])
        previous = buckets.setdefault(key, [])
        for other in previous[-50:]:
            if start - other < MIN_REPEATED_BLOCK:
                continue
            if not _informative_block(sequence[other : other + MIN_REPEATED_BLOCK]):
                continue
            length = MIN_REPEATED_BLOCK
            while (
                length < 2000
                and start + length < rows
                and other + length < rows
                and sequence[start + length] == sequence[other + length]
            ):
                length += 1
            if start - other < length:
                continue
            if not _informative_block(sequence[start : start + length]):
                continue
            candidates.append((length, other, start))
            comparisons += 1
            if comparisons >= 20000:
                break
        previous.append(start)
        if comparisons >= 20000:
            break
    if not candidates:
        return []
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    selected: list[tuple[int, int, int]] = []

    def overlaps(left: tuple[int, int], right: tuple[int, int]) -> bool:
        return left[0] < right[1] and right[0] < left[1]

    for length, first, second in candidates:
        if length < MIN_REPEATED_BLOCK:
            continue
        current = ((first, first + length), (second, second + length))
        if any(
            overlaps(current[0], (other_first, other_first + other_length))
            or overlaps(current[0], (other_second, other_second + other_length))
            or overlaps(current[1], (other_first, other_first + other_length))
            or overlaps(current[1], (other_second, other_second + other_length))
            for other_length, other_first, other_second in selected
        ):
            continue
        selected.append((length, first, second))
        if len(selected) >= MAX_REPEATED_BLOCKS:
            break
    findings: list[dict[str, Any]] = []
    for length, first, second in selected:
        findings.append(
            {
                "kind": "repeated_value_block",
                "rows": rows,
                "detail": (
                    f"block of {length} consecutive values repeats at "
                    f"positions {first + 1}-{first + length} and "
                    f"{second + 1}-{second + length} (numeric series order)"
                ),
                "sample": _sample(sequence[first : first + length]),
                "block_length": length,
                "positions": [first + 1, second + 1],
            }
        )
    return findings


def find_cross_column_blocks(
    columns: dict[str, Iterable[Any]],
    *,
    min_len: int = MIN_REPEATED_BLOCK,
    max_findings: int = MAX_REPEATED_BLOCKS,
) -> list[dict[str, Any]]:
    """Find a contiguous block of values that appears in two different columns.

    This is deliberately separate from ``analyze_series``: copying a block
    from one column to another is a different pattern from repeating a block
    down a column. Only exact normalized values are compared, blocks must
    contain at least two distinct values, and the 5-gram index is capped so a
    highly repetitive sheet cannot exhaust memory. A global comparison budget
    bounds work on wide sheets.
    """
    sequences: dict[str, list[str]] = {}
    for column, values in columns.items():
        sequence: list[str] = []
        for value in values:
            text = _numeric_text(value)
            if text is not None:
                sequence.append(text)
        if len(sequence) >= min_len:
            if max(Counter(sequence).values()) / len(sequence) >= 0.5:
                continue
            sequences[str(column)] = sequence
    if len(sequences) < 2 or max_findings <= 0:
        return []

    buckets: dict[tuple[str, ...], list[tuple[str, int]]] = {}
    candidates: list[tuple[int, str, int, str, int]] = []
    comparisons = 0
    for column in sorted(sequences):
        sequence = sequences[column]
        for start in range(len(sequence) - min_len + 1):
            gram = tuple(sequence[start : start + min_len])
            if len(set(gram)) < 2:
                continue
            bucket = buckets.setdefault(gram, [])
            for other_column, other_start in bucket[-50:]:
                if other_column == column:
                    continue
                other = sequences[other_column]
                length = min_len
                while (
                    start + length < len(sequence)
                    and other_start + length < len(other)
                    and sequence[start + length] == other[other_start + length]
                ):
                    length += 1
                if not _informative_block(
                    sequence[start : start + length]
                ):
                    continue
                candidates.append((length, column, start, other_column, other_start))
                comparisons += 1
                if comparisons >= 20000:
                    break
            bucket.append((column, start))
            # Keep the index bounded on sheets with thousands of repeated rows.
            if len(bucket) > 200:
                del bucket[:100]
            if comparisons >= 20000:
                break
        if comparisons >= 20000:
            break
    if not candidates:
        return []

    candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3], item[4]))
    selected: list[tuple[int, str, int, str, int]] = []
    used_intervals: dict[str, list[tuple[int, int]]] = {}
    for length, first_column, first_start, second_column, second_start in candidates:
        first_end = first_start + length
        second_end = second_start + length
        if any(
            first_start < end and start < first_end
            for start, end in used_intervals.get(first_column, [])
        ):
            continue
        if any(
            second_start < end and start < second_end
            for start, end in used_intervals.get(second_column, [])
        ):
            continue
        selected.append(
            (length, first_column, first_start, second_column, second_start)
        )
        used_intervals.setdefault(first_column, []).append((first_start, first_end))
        used_intervals.setdefault(second_column, []).append((second_start, second_end))
        if len(selected) >= max_findings:
            break

    findings: list[dict[str, Any]] = []
    for length, first_column, first_start, second_column, second_start in selected:
        if first_column <= second_column:
            left_column, left_start = first_column, first_start
            right_column, right_start = second_column, second_start
        else:
            left_column, left_start = second_column, second_start
            right_column, right_start = first_column, first_start
        values = sequences[left_column][left_start : left_start + length]
        findings.append(
            {
                "kind": "repeated_value_block",
                "scope": "cross_column",
                "columns": [left_column, right_column],
                "positions": [left_start + 1, right_start + 1],
                "block_length": length,
                "rows": min(
                    len(sequences[left_column]), len(sequences[right_column])
                ),
                "sample": _sample([float(value) for value in values]),
                "detail": (
                    f"block of {length} consecutive values appears in columns "
                    f"{left_column} (rows {left_start + 1}-{left_start + length}) "
                    f"and {right_column} (rows {right_start + 1}-{right_start + length})"
                ),
            }
        )
    return findings


def analyze_series(
    values: Iterable[Any],
    *,
    min_rows: int = 8,
    alpha: float = EXACT_ALPHA,
) -> list[dict[str, Any]]:
    """Return structure findings for a numeric column.

    Each finding is ``{"kind", "rows", "detail", "sample"}``. Only findings
    that meet conservative minimum-length thresholds are returned.
    """

    raw_values = list(values)
    raw_numbers = [value for value in raw_values if _num(value) is not None]
    numbers = [n for value in raw_numbers if (n := _num(value)) is not None]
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

    findings.extend(_repeated_block_findings(numbers))

    # Terminal-digit test: under a roughly continuous measurement rounded to a
    # fixed precision, the last printed digit should be about uniform. Requiring
    # many rows and at least 7 distinct digits avoids obvious quantization.
    if _terminal_digit_suitable(raw_values):
        digits = [_last_digit(value) for value in raw_numbers]
        if all(digit is not None for digit in digits):
            digit_values = [digit for digit in digits if digit is not None]
            if len(set(digit_values)) >= 7:
                digit_counts = [digit_values.count(digit) for digit in range(10)]
                statistic, p_value = _chi_square(digit_counts, [0.1] * 10)
                if p_value < alpha:
                    findings.append(
                        {
                            "kind": "terminal_digit_bias",
                            "rows": len(digit_values),
                            "detail": (
                                "last-digit counts "
                                f"{digit_counts}; chi-square={statistic:.3g}, "
                                f"p={_p_text(p_value)} under a uniform 0-9 null "
                                f"(alpha={alpha:g})"
                            ),
                            "sample": digit_counts,
                            "test": "chi_square_terminal_digit_uniformity",
                            "statistic": round(statistic, 6),
                            "p_value": p_value,
                            "counts": digit_counts,
                        }
                    )

    # Benford's law concerns the *leading* digit of positive magnitudes spread
    # over multiple orders of magnitude. It is not a general last-digit rule.
    positive_raw = [value for value in raw_numbers if (_num(value) or 0.0) > 0]
    if _benford_suitable(raw_values, numbers):
        positive_numbers = [_num(value) for value in positive_raw]
        positives = [value for value in positive_numbers if value is not None]
        if (
            positives
            and max(positives) / min(positives) >= 10.0
        ):
            leads = [_leading_digit(value) for value in positive_raw]
            lead_values = [digit for digit in leads if digit in range(1, 10)]
            if len(lead_values) >= MIN_BENFORD_ROWS and len(set(lead_values)) >= 8:
                lead_counts = [lead_values.count(digit) for digit in range(1, 10)]
                expected = [math.log10(1.0 + 1.0 / digit) for digit in range(1, 10)]
                statistic, p_value = _chi_square(lead_counts, expected)
                if p_value < alpha:
                    findings.append(
                        {
                            "kind": "benford_leading_digit_bias",
                            "rows": len(lead_values),
                            "detail": (
                                "leading-digit counts "
                                f"{lead_counts}; chi-square={statistic:.3g}, "
                                f"p={_p_text(p_value)} under Benford's law "
                                f"(alpha={alpha:g})"
                            ),
                            "sample": lead_counts,
                            "test": "chi_square_benford_leading_digit",
                            "statistic": round(statistic, 6),
                            "p_value": p_value,
                            "counts": lead_counts,
                        }
                    )

    return findings


def count_unique(values: Iterable[Any]) -> int:
    return len({round(v, 9) for v in (_num(x) for x in values) if v is not None})
