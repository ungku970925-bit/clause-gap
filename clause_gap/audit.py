"""Missing-clause audit: four-state rulebook over grounded clauses.

States: present_valid | potentially_invalid | missing | unverified (+ hold for
rules where no rule in force exists to quote).

The rulebook and statute snapshot are split by jurisdiction:
  * US (default) — FTC Act §5 (15 U.S.C. §45(a)(1)) · ROSCA §4/§5
  * KR (preset)  — 전자상거래법 · 약관법 · 개인정보 보호법

The model never states the law. Statute text comes from a snapshot of the
verified primary-source text (offline) or a Tavily search (live), and
`verify_quote` must find the quoted article text inside the fetched source
before it is marked verified. A candidate clause whose quote failed grounding
makes the rule `unverified` rather than relying on it.

The 2024 Click-to-Cancel amendments to 16 CFR Part 425 are VACATED (8th Cir.
2025-07-08). The US snapshot carries explicit status badges and never shows
that rule as a current duty.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import adapters
from .verifier import normalize, verify_quote

BASE_DIR = Path(__file__).resolve().parent
RULES_PATH = BASE_DIR / "rules_book.json"
STATUTES_PATH = BASE_DIR / "statutes_snapshot.json"

DEFAULT_JURISDICTION = "US"
JURISDICTION_ALIASES = {
    "US": "US",
    "US-FTC": "US",
    "US_FTC": "US",
    "FTC": "US",
    "KR": "KR",
    "KR-PRESET": "KR",
}

STATUS_LABELS = {
    "present_valid": "Present & Valid",
    "potentially_invalid": "Potentially Invalid",
    "missing": "Missing",
    "unverified": "Unverified",
    "hold": "Hold",
}
STATUS_ORDER = ["present_valid", "potentially_invalid", "missing", "unverified", "hold"]


def normalize_jurisdiction(jurisdiction: str | None) -> str | None:
    if jurisdiction is None or str(jurisdiction).strip() == "":
        return None
    key = str(jurisdiction).strip().upper()
    return JURISDICTION_ALIASES.get(key, key)


def _load_jurisdiction_block(path: Path | str, jurisdiction: str | None, *, kind: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if "jurisdictions" not in raw:
        return raw
    jur = normalize_jurisdiction(jurisdiction) or normalize_jurisdiction(raw.get("default_jurisdiction")) or DEFAULT_JURISDICTION
    jurisdictions = raw.get("jurisdictions") or {}
    block = jurisdictions.get(jur)
    if block is None:
        available = ", ".join(sorted(jurisdictions))
        raise ValueError(f"unknown jurisdiction {jur!r} for {kind} (available: {available})")
    out = dict(block)
    out.setdefault("jurisdiction", jur)
    if raw.get("version") is not None:
        out["version"] = raw["version"]
    return out


def load_rules_book(path: Path | str = RULES_PATH, jurisdiction: str | None = None) -> dict:
    return _load_jurisdiction_block(path, jurisdiction, kind="rules_book")


def load_statutes(path: Path | str = STATUTES_PATH, jurisdiction: str | None = None) -> dict:
    return _load_jurisdiction_block(path, jurisdiction, kind="statutes_snapshot")


def available_jurisdictions(path: Path | str = RULES_PATH) -> list[str]:
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if "jurisdictions" in raw:
        return sorted(raw["jurisdictions"].keys())
    return [normalize_jurisdiction(raw.get("jurisdiction")) or DEFAULT_JURISDICTION]


def clause_matches_rule(clause: dict, rule: dict) -> bool:
    topic = (clause.get("topic") or "").strip().lower()
    if topic and topic in {t.strip().lower() for t in rule.get("match_topics", [])}:
        return True
    quote = normalize(clause.get("quote") or "")
    if not quote:
        return False
    return any(normalize(k) in quote for k in rule.get("match_keywords", []) if k)


def clause_has_risk(clause: dict, rule: dict) -> bool:
    quote = normalize(clause.get("quote") or "")
    return any(normalize(k) in quote for k in rule.get("risk_keywords", []) if k)


def resolve_statute(
    statute_id: str,
    snapshots: dict,
    *,
    tavily=None,
    query: str | None = None,
    include_domains: list[str] | None = None,
) -> dict:
    """Resolve one statute id to a verified quote card."""
    entry = (snapshots.get("entries") or {}).get(statute_id)
    if not entry:
        return {
            "id": statute_id,
            "law": None,
            "short": None,
            "article": None,
            "quote": None,
            "url": None,
            "verified": False,
            "reason": "no_snapshot",
            "source": None,
            "live_search": None,
        }

    snap_check = verify_quote(entry["quote"], entry["source_text"], min_chars=8)
    verified = bool(snap_check["verified"])
    snapshot_source = snapshots.get("snapshot_source") or "snapshot:law.go.kr"
    source = snapshot_source if verified else None
    live = None

    if tavily is not None:
        try:
            search_kwargs = {"max_results": 5}
            if include_domains:
                search_kwargs["include_domains"] = list(include_domains)
            results = tavily.search(
                query or f"{entry.get('law', '')} {entry.get('article') or entry.get('section', '')}".strip(),
                **search_kwargs,
            )
            hit = None
            for r in results or []:
                content = r.get("content") or r.get("snippet") or ""
                if verify_quote(entry["quote"], content, min_chars=8)["verified"]:
                    hit = r
                    break
            live = {
                "checked": True,
                "confirmed": bool(hit),
                "url": (hit or {}).get("url"),
                "result_count": len(results or []),
                "include_domains": list(include_domains or []),
            }
            if hit:
                verified = True
                source = f"tavily:{hit.get('url') or 'result'}"
            elif not snap_check["verified"]:
                verified = False
        except Exception as exc:  # network/API failure never crashes the audit
            live = {"checked": False, "error": type(exc).__name__}

    return {
        "id": statute_id,
        "law": entry.get("law"),
        "short": entry.get("short"),
        "article": entry.get("article") or entry.get("section"),
        "citation": entry.get("citation"),
        "title": entry.get("title"),
        "enforcement": entry.get("enforcement"),
        "status": entry.get("status"),
        "quote": entry.get("quote"),
        "quote_prongs": entry.get("quote_prongs"),
        "quote_scope": entry.get("quote_scope"),
        "url": entry.get("source_url"),
        "source_type": entry.get("source_type"),
        "checked_on": entry.get("checked_on"),
        "verified": verified,
        "reason": snap_check["reason"] if not verified else "ok",
        "method": snap_check.get("method"),
        "source": source,
        "retrieved_at": snapshots.get("retrieved_at"),
        "live_search": live,
    }


def audit_terms(clauses: list[dict], rules_book: dict, snapshots: dict, *, tavily=None) -> dict:
    """Run the four-state checklist over extracted clauses."""
    labels = dict(STATUS_LABELS)
    labels.update(rules_book.get("status_labels") or {})
    # Tavily is only ever asked to search official sources for this jurisdiction.
    jur = rules_book.get("jurisdiction") or snapshots.get("jurisdiction") or DEFAULT_JURISDICTION
    live_search_domains = adapters.official_domains(jur)
    # A jurisdiction declares the states it reports; the KR preset keeps its
    # original four keys (no `hold` key), the US preset adds `hold`.
    declared = list((rules_book.get("status_labels") or {}).keys())
    ordered_keys = declared if declared else [k for k in STATUS_ORDER if k != "hold"]
    summary = {k: 0 for k in ordered_keys}

    rules_out = []
    for rule in rules_book.get("rules", []):
        statutes = [
            resolve_statute(
                sid,
                snapshots,
                tavily=tavily,
                query=rule.get("statute_query"),
                include_domains=live_search_domains,
            )
            for sid in rule.get("statute_ids", [])
        ]

        if rule.get("rule_status") == "hold":
            status = "hold"
            reason = rule.get("hold_reason") or rule.get("absent_reason") or "No rule in force to quote."
            summary[status] = summary.get(status, 0) + 1
            rules_out.append(
                {
                    "rule_id": rule["rule_id"],
                    "title": rule["title"],
                    "topic": rule.get("topic"),
                    "status": status,
                    "status_label": labels.get(status, "Hold"),
                    "severity": rule.get("severity"),
                    "evidence_clause": None,
                    "evidence_ref": None,
                    "evidence_quote": None,
                    "evidence_grounded": False,
                    "candidate_clauses": [],
                    "dropped_candidates": [],
                    "reason": reason,
                    "impact": rule.get("impact"),
                    "statutes": statutes,
                    "statute_verified": (all(s["verified"] for s in statutes) if statutes else None),
                }
            )
            continue

        matched = [c for c in clauses if clause_matches_rule(c, rule)]
        grounded = [c for c in matched if (c.get("verification") or {}).get("verified")]
        ungrounded = [c for c in matched if c not in grounded]

        evidence = None
        dropped = []
        if grounded:
            def score(c):
                topic_exact = 1 if (c.get("topic") or "").strip().lower() == (rule.get("topic") or "").lower() else 0
                return (1 if clause_has_risk(c, rule) else 0, topic_exact, len(c.get("quote") or ""))

            evidence = sorted(grounded, key=score, reverse=True)[0]
            if clause_has_risk(evidence, rule):
                status = "potentially_invalid"
                reason = rule.get("risk_reason") or rule.get("present_reason")
            else:
                status = "present_valid"
                reason = rule.get("present_reason")
        elif ungrounded:
            status = "unverified"
            u = ungrounded[0]
            reason = (
                f"A candidate clause ({u.get('id')}) was returned by the model, but its quote "
                f"failed the grounding check ({(u.get('verification') or {}).get('reason', 'unverified')}). "
                f"It is not relied on."
            )
            dropped = [
                {
                    "id": c.get("id"),
                    "quote": c.get("quote"),
                    "reason": (c.get("verification") or {}).get("reason"),
                }
                for c in ungrounded
            ]
        else:
            status = "missing"
            reason = rule.get("absent_reason")

        summary[status] = summary.get(status, 0) + 1
        rules_out.append(
            {
                "rule_id": rule["rule_id"],
                "title": rule["title"],
                "topic": rule.get("topic"),
                "status": status,
                "status_label": labels.get(status, STATUS_LABELS.get(status, status)),
                "severity": rule.get("severity"),
                "evidence_clause": evidence.get("id") if evidence else None,
                "evidence_ref": evidence.get("ref") if evidence else None,
                "evidence_quote": evidence.get("quote") if evidence else None,
                "evidence_grounded": bool(evidence),
                "candidate_clauses": [c.get("id") for c in matched],
                "dropped_candidates": dropped,
                "reason": reason,
                "impact": rule.get("impact"),
                "statutes": statutes,
                "statute_verified": (all(s["verified"] for s in statutes) if statutes else None),
            }
        )

    return {
        "ruleset": rules_book.get("title"),
        "version": rules_book.get("version"),
        "jurisdiction": rules_book.get("jurisdiction") or snapshots.get("jurisdiction"),
        "jurisdiction_label": rules_book.get("jurisdiction_label") or rules_book.get("jurisdiction"),
        "as_of": snapshots.get("as_of") or snapshots.get("retrieved_at"),
        "disclaimer": rules_book.get("disclaimer"),
        "status_labels": {k: labels.get(k, k) for k in ordered_keys},
        "law_status_badges": list(snapshots.get("law_status_badges") or []),
        "live_search_domains": live_search_domains,
        "live_search_enabled": tavily is not None,
        "rules": rules_out,
        "summary": summary,
        "total": len(rules_out),
    }
