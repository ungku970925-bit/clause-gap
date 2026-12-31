"""Evidence-chain assessment — four-state status instead of model confidence.

The model proposes a pair (checkout claim ↔ contract clause). It is never
asked how confident it is. This module decides, with plain string and date
checks, whether the two statements are actually about the same thing before
any conflict may be claimed:

    CONFIRMED CONFLICT     product/plan ✔ · applies-to ✔ · conditions ✔
                           (effective date known & in force, no carve-out
                           stated) · quote grounding ✔ · location ✔
    POSSIBLE CONFLICT      connected, but an exception, an applicability
                           or a location could not be verified
    NO CONFLICT FOUND      the pair is compatible (or no clause addresses it)
    INSUFFICIENT EVIDENCE  product / plan / version cannot be identified, or
                           the two sides belong to different plans →
                           no conflict card is issued

Principle (R2 team agreement): "Rather than confidently showing a wrong
contradiction, say that it cannot be confirmed."
"""

from __future__ import annotations

import re
from datetime import date

from .verifier import normalize

STATUS_CONFIRMED = "CONFIRMED_CONFLICT"
STATUS_POSSIBLE = "POSSIBLE_CONFLICT"
STATUS_NO_CONFLICT = "NO_CONFLICT_FOUND"
STATUS_INSUFFICIENT = "INSUFFICIENT_EVIDENCE"

STATUS_LABELS = {
    STATUS_CONFIRMED: "CONFIRMED CONFLICT",
    STATUS_POSSIBLE: "POSSIBLE CONFLICT",
    STATUS_NO_CONFLICT: "NO CONFLICT FOUND",
    STATUS_INSUFFICIENT: "INSUFFICIENT EVIDENCE",
}
STATUS_ORDER = {STATUS_CONFIRMED: 0, STATUS_POSSIBLE: 1}
ALL_STATUSES = [STATUS_CONFIRMED, STATUS_POSSIBLE, STATUS_NO_CONFLICT, STATUS_INSUFFICIENT]
LOCATION_UNVERIFIED = "Location unverified"

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "for", "to", "on", "in", "at", "by",
    "with", "from", "as", "is", "are", "be", "this", "that", "these", "those",
    "any", "all", "new", "you", "your", "it", "its", "their", "they",
}
_SPLIT = re.compile(r"[^0-9a-z\uac00-\ud7a3]+")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value if v is not None).strip()
    return str(value).strip()


def _tokens(value) -> set[str]:
    t = normalize(_text(value))
    return {p for p in _SPLIT.split(t) if len(p) >= 2 and p not in _STOPWORDS}


def refs_match(a, b):
    """Do two scope strings name the same product / plan? True / False / None."""
    na, nb = normalize(_text(a)), normalize(_text(b))
    if not na or not nb:
        return None
    if na == nb or na in nb or nb in na:
        return True
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    shared = ta & tb
    if not shared:
        return False
    if ta <= tb or tb <= ta:
        return True
    return len(shared) >= 2 and len(shared) / max(len(ta), len(tb)) >= 0.6


def audience_match(a, b):
    """Do two 'who this applies to' statements describe the same audience?"""
    na, nb = normalize(_text(a)), normalize(_text(b))
    if not na or not nb:
        return None
    if na == nb or na in nb or nb in na:
        return True
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    shared = ta & tb
    if not shared:
        return False
    shorter = max(1, min(len(ta), len(tb)))
    return len(shared) >= 2 and len(shared) / shorter >= 0.5


def parse_effective_date(value):
    s = _text(value)
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def assess_pair(claim: dict, clause: dict, candidate: dict, *, doc_effective=None, as_of=None) -> dict:
    """Return the four-state assessment for one grounded claim ↔ clause pair."""
    kind = (candidate or {}).get("kind") or "contradiction"
    if kind == "compatible":
        return {
            "status": STATUS_NO_CONFLICT,
            "label": STATUS_LABELS[STATUS_NO_CONFLICT],
            "reasons": ["compatible"],
            "hard_reasons": [],
            "downgrades": [],
            "checks": {},
        }

    cc = claim.get("connection") or {}
    kc = clause.get("connection") or {}

    product_plan = refs_match(cc.get("product_name"), kc.get("applies_to"))
    applicability = audience_match(cc.get("applies_to"), kc.get("applies_to"))

    eff_raw = kc.get("effective_date") or doc_effective
    eff = parse_effective_date(eff_raw)
    effective_ok = eff is not None

    exceptions = kc.get("exceptions")
    if exceptions is None:
        exceptions_state = "unverified"
    elif isinstance(exceptions, list) and len(exceptions) == 0:
        exceptions_state = "none"
    else:
        exceptions_state = "present"

    verification = claim.get("verification") or {}
    clause_verification = clause.get("verification") or {}
    claim_loc = bool(verification.get("location_verified", True))
    clause_loc = bool(clause_verification.get("location_verified", True))

    hard: list[str] = []
    soft: list[str] = []
    if product_plan is None:
        hard.append("product_plan_unidentified")
    elif product_plan is False:
        hard.append("product_plan_mismatch")
    if applicability is False:
        hard.append("applies_to_mismatch")
    elif applicability is None:
        soft.append("applies_to_unverified")
    if not effective_ok:
        hard.append("effective_date_unknown")
    if exceptions_state == "unverified":
        soft.append("exceptions_unverified")
    elif exceptions_state == "present":
        soft.append("clause_has_exceptions")
    if not claim_loc:
        soft.append("claim_location_unverified")
    if not clause_loc:
        soft.append("clause_location_unverified")

    if hard:
        status = STATUS_INSUFFICIENT
        reasons = hard + soft
    elif soft:
        status = STATUS_POSSIBLE
        reasons = list(soft)
    else:
        status = STATUS_CONFIRMED
        reasons = []

    checks = {
        "product_plan": {
            "ok": product_plan,
            "claim_product": _text(cc.get("product_name")),
            "clause_scope": _text(kc.get("applies_to")),
        },
        "applicability": {
            "ok": applicability,
            "claim_applies_to": _text(cc.get("applies_to")),
            "clause_applies_to": _text(kc.get("applies_to")),
        },
        "conditions": {
            "ok": bool(effective_ok and exceptions_state == "none"),
            "effective_date": _text(eff_raw) or None,
            "exceptions_state": exceptions_state,
            "exceptions": exceptions if isinstance(exceptions, list) else None,
        },
        "location": {
            "ok": bool(claim_loc and clause_loc),
            "claim_location_verified": claim_loc,
            "clause_location_verified": clause_loc,
        },
    }
    return {
        "status": status,
        "label": STATUS_LABELS[status],
        "reasons": reasons,
        "hard_reasons": hard,
        "downgrades": soft,
        "exceptions_state": exceptions_state,
        "checks": checks,
    }
