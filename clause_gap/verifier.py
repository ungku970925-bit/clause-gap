"""Deterministic grounding verifier.

The vision model proposes quotes and bounding boxes. This module decides —
with plain string and geometry checks, never with a model — whether a quote
really occurs in the source text and whether a box is a sane region on the
0..1000 normalised page. Anything that fails is demoted to "Unverified" and
never shown as a finding.
"""

from __future__ import annotations

import re
import unicodedata

MIN_QUOTE_CHARS = 8  # clauses / statutes
MIN_CLAIM_CHARS = 4  # short UI labels on a checkout screen ("첫 달 0원")
BOX_BOUND = 1000
MIN_BOX_W = 8
MIN_BOX_H = 6

_FOLD = str.maketrans(
    {
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u00ab": '"',
        "\u00bb": '"',
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u2007": " ",
        "\u202f": " ",
        "\u3000": " ",
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\ufeff": "",
        "\u00ad": "",
    }
)

_FRAGMENT_SPLIT = re.compile(r"(?:\u2026|\.\.\.|\u22ef)+")
_QUOTE_PAIRS = ('"', "'", "\u300c", "\u300e")


def normalize(text: str) -> str:
    """Case/whitespace/typography-normalised form used for substring checks."""
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_FOLD)
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def effective_len(text: str) -> int:
    """Number of non-whitespace characters."""
    return len(re.sub(r"\s+", "", text or ""))


def _strip_wrapping_quotes(text: str) -> str:
    s = text.strip()
    changed = True
    while changed and len(s) >= 2:
        changed = False
        for q in _QUOTE_PAIRS:
            if s.startswith(q) and s.endswith(q):
                s = s[1:-1].strip()
                changed = True
        if s.startswith("\u201c") and s.endswith("\u201d"):
            s = s[1:-1].strip()
            changed = True
    return s


def split_fragments(quote: str) -> list[str]:
    """Split an ellipsis-joined quote into ordered fragments."""
    parts = [p.strip() for p in _FRAGMENT_SPLIT.split(quote or "")]
    return [p for p in parts if p]


def verify_quote(
    quote: str,
    source: str,
    *,
    min_chars: int = MIN_QUOTE_CHARS,
    allow_ellipsis: bool = True,
) -> dict:
    """Check that `quote` occurs in `source`.

    Returns a JSON-friendly dict:
      verified: bool
      reason:   ok | empty_quote | empty_source | too_short | not_found |
                fragment_missing | ellipsis_not_allowed
      method:   substring | ellipsis_fragments | None
      quote_chars, fragments: [{text, offset}] (offsets are -1 when missing)
    """
    q_raw = _strip_wrapping_quotes(quote or "") if isinstance(quote, str) else ""
    q_norm = normalize(q_raw)
    s_norm = normalize(source)

    result = {
        "verified": False,
        "reason": "",
        "method": None,
        "quote_chars": effective_len(q_norm),
        "fragments": [],
    }

    if not q_norm:
        result["reason"] = "empty_quote"
        return result
    if not s_norm:
        result["reason"] = "empty_source"
        return result
    if result["quote_chars"] < min_chars:
        result["reason"] = "too_short"
        result["min_chars"] = min_chars
        return result

    fragments = split_fragments(q_norm)
    if len(fragments) > 1 and not allow_ellipsis:
        result["reason"] = "ellipsis_not_allowed"
        return result

    if len(fragments) <= 1:
        idx = s_norm.find(q_norm)
        result["fragments"] = [{"text": q_norm, "offset": idx}]
        if idx >= 0:
            result["verified"] = True
            result["reason"] = "ok"
            result["method"] = "substring"
        else:
            result["reason"] = "not_found"
        return result

    pos = 0
    ok = True
    trace = []
    for frag in fragments:
        if effective_len(frag) < 2:
            trace.append({"text": frag, "offset": -1, "reason": "fragment_too_short"})
            ok = False
            break
        idx = s_norm.find(frag, pos)
        trace.append({"text": frag, "offset": idx})
        if idx < 0:
            ok = False
            break
        pos = idx + len(frag)

    result["fragments"] = trace
    if ok:
        result["verified"] = True
        result["reason"] = "ok"
        result["method"] = "ellipsis_fragments"
    else:
        result["reason"] = "fragment_missing"
    return result


def verify_box(box, *, bound: float = BOX_BOUND) -> dict:
    """Validate a [x0, y0, x1, y1] box on the 0..1000 normalised page."""
    out = {"valid": False, "reason": ""}
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        out["reason"] = "not_a_box"
        return out
    try:
        x0, y0, x1, y1 = [float(v) for v in box]
    except (TypeError, ValueError):
        out["reason"] = "not_numeric"
        return out
    if any(v != v for v in (x0, y0, x1, y1)):  # NaN
        out["reason"] = "not_numeric"
        return out
    if not (0 <= x0 < x1 <= bound and 0 <= y0 < y1 <= bound):
        out["reason"] = "out_of_bounds"
        return out
    if (x1 - x0) < MIN_BOX_W or (y1 - y0) < MIN_BOX_H:
        out["reason"] = "too_small"
        return out
    out["valid"] = True
    out["reason"] = "ok"
    out["area"] = round((x1 - x0) * (y1 - y0), 2)
    return out


def box_intersection(a, b) -> float:
    ax0, ay0, ax1, ay1 = [float(v) for v in a]
    bx0, by0, bx1, by1 = [float(v) for v in b]
    w = min(ax1, bx1) - max(ax0, bx0)
    h = min(ay1, by1) - max(ay0, by0)
    if w <= 0 or h <= 0:
        return 0.0
    return w * h


def box_coverage(candidate, region) -> float:
    """Fraction of `candidate`'s area that falls inside `region`."""
    try:
        area = (float(candidate[2]) - float(candidate[0])) * (float(candidate[3]) - float(candidate[1]))
    except (TypeError, ValueError, IndexError):
        return 0.0
    if area <= 0:
        return 0.0
    return round(box_intersection(candidate, region) / area, 4)


def verify_evidence(quote: str, source: str, box=None, *, min_chars: int = MIN_QUOTE_CHARS) -> dict:
    """Combined quote + optional box check used for clause/claim evidence."""
    q = verify_quote(quote, source, min_chars=min_chars)
    result = {"verified": bool(q["verified"]), "quote": q, "box": None, "reason": q["reason"]}
    if box is not None:
        b = verify_box(box)
        result["box"] = b
        if not b["valid"]:
            result["verified"] = False
            result["reason"] = f"box_{b['reason']}"
    return result


# ---------------------------------------------------------------------------
# Text-based location snap (R2 guardrail)
#
# The model's box is a hint, never evidence. Code locates the quote inside the
# page text by line, derives the line band on the 0..1000 page grid, and only
# keeps a box that agrees with that band. On failure the box is hidden and
# callers show a `Location unverified` chip instead of drawing a wrong box.
# ---------------------------------------------------------------------------

LOCATION_UNVERIFIED_CHIP = "Location unverified"
_LOCATE_MAX_LINES = 12
_LOCATE_GROW_CHARS = 600


def _norm_lines(text: str) -> list[str]:
    return [normalize(line) for line in (text or "").split("\n")]


def locate_quote_lines(text: str, quote: str):
    """Return the (first_line, last_line) 0-based span of `quote` in `text`."""
    if not isinstance(text, str) or not text:
        return None
    q = normalize(_strip_wrapping_quotes(quote or "") if isinstance(quote, str) else "")
    if not q:
        return None
    lines = _norm_lines(text)
    n = len(lines)
    if n == 0:
        return None
    frags = [f for f in split_fragments(q) if effective_len(f) >= 2] or [q]

    def find(frag: str, start_at: int = 0):
        best = None
        for i in range(start_at, n):
            acc = ""
            for j in range(i, min(n, i + _LOCATE_MAX_LINES)):
                if lines[j]:
                    acc = (acc + " " + lines[j]).strip()
                if frag in acc:
                    if best is None or (j - i) < (best[1] - best[0]):
                        best = (i, j)
                    break
                if len(acc) > len(frag) + _LOCATE_GROW_CHARS:
                    break
        return best

    first = find(frags[0])
    if first is None:
        return None
    if len(frags) == 1:
        return first
    last = find(frags[-1], first[0])
    if last is None or last[1] < first[1]:
        return None
    return first[0], last[1]


def line_band(text: str, first_line: int, last_line: int) -> list[float]:
    """Vertical band [y0, y1] on the 0..1000 grid for a line span."""
    n = max(1, len((text or "").split("\n")))
    h = 1000.0 / n
    return [round(first_line * h, 1), round((last_line + 1) * h, 1)]


def snap_box_to_lines(quote: str, text: str, box) -> dict:
    """Check the model box against the text-derived line band and snap it.

    Returns {verified, box, model_box, band, coverage, reason}. `box` is the
    snapped box when verified and None when the model box cannot be located
    (out of bounds, off its own line, or the quote is not in the text).
    """
    out = {
        "verified": False,
        "box": None,
        "model_box": box,
        "band": None,
        "coverage": None,
        "reason": "",
    }
    if box is None:
        out["reason"] = "no_box"
        return out
    b = verify_box(box)
    if not b["valid"]:
        out["reason"] = f"box_{b['reason']}"
        return out
    loc = locate_quote_lines(text, quote)
    if loc is None:
        out["reason"] = "quote_not_located"
        return out
    band = line_band(text, loc[0], loc[1])
    out["band"] = band
    coverage = box_coverage(box, [0.0, band[0], 1000.0, band[1]])
    out["coverage"] = coverage
    y0, y1 = float(box[1]), float(box[3])
    center = (y0 + y1) / 2.0
    if not (band[0] <= center <= band[1] or coverage >= 0.5):
        out["reason"] = "box_off_line"
        return out
    snapped = [float(box[0]), max(y0, band[0]), float(box[2]), min(y1, band[1])]
    sb = verify_box(snapped)
    if not sb["valid"]:
        out["reason"] = f"snapped_box_{sb['reason']}"
        return out
    out["verified"] = True
    out["reason"] = "ok"
    out["box"] = snapped
    return out
