"""Scan pipeline: extraction -> deterministic verification -> audit -> calculator -> notice.

Two entry paths share the same deterministic tail:

* demo   — loads a synthetic scenario from demo_data/, replays the recorded
           Nemotron 3.5 Super VL extraction and runs it through the verifier.
* live   — calls Nebius Token Factory (`nvidia/Nemotron-3.5-Super-VL`) and,
           when configured, Tavily for live statute checks.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from . import MODEL_ID, MODEL_PROVIDER
from . import adapters, consensus, evidence
from .audit import (
    DEFAULT_JURISDICTION,
    audit_terms,
    load_rules_book,
    load_statutes,
    normalize_jurisdiction,
)
from .calculator import CalculationError, compute_at, compute_exit_cost
from .notice import build_notice
from .verifier import (
    LOCATION_UNVERIFIED_CHIP,
    MIN_CLAIM_CHARS,
    MIN_QUOTE_CHARS,
    snap_box_to_lines,
    verify_box,
    verify_quote,
)

BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent
DATA_DIR = PROJECT_DIR / "demo_data"
NEBIUS_ENDPOINT = "https://api.tokenfactory.nebius.com/v1/chat/completions"

DEMO_ID_RE = re.compile(r"^[a-z0-9_]+$")
MAX_TEXT_CHARS = 200_000
MAX_IMAGES_PER_SIDE = 4
PAGE_MARKER_RE = re.compile(r"\[PAGE\s+(\d+)\]")


class PipelineError(Exception):
    def __init__(self, message: str, *, code: str = "pipeline_error", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


class NotFoundError(PipelineError):
    def __init__(self, message: str):
        super().__init__(message, code="not_found", status=404)


class BadRequestError(PipelineError):
    def __init__(self, message: str):
        super().__init__(message, code="bad_request", status=400)


class ConfigurationError(PipelineError):
    def __init__(self, message: str):
        super().__init__(message, code="not_configured", status=503)


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _empty_telemetry() -> dict:
    """Zeroed telemetry for a recorded demo run (0 live model calls, $0.00)."""
    return {
        "calls": 0,
        "usage_reported_calls": 0,
        "latency_ms": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "estimated_cost_usd": 0.0,
        "model": MODEL_ID,
        "pricing_per_1m_usd": {
            "input": adapters.PRICE_INPUT_PER_1M_USD,
            "output": adapters.PRICE_OUTPUT_PER_1M_USD,
        },
        "source": "none (recorded demo — no live inference call)",
    }


def _default_jurisdiction(locale: str | None) -> str:
    """US is the default preset; Korean-locale scans use the KR preset."""
    return "KR" if str(locale or "").lower().startswith("ko") else DEFAULT_JURISDICTION


def _validate_as_of(as_of) -> date:
    if as_of is None or as_of == "":
        return date.today()
    if not isinstance(as_of, str):
        raise BadRequestError("as_of must be an ISO date string (YYYY-MM-DD)")
    try:
        return date.fromisoformat(as_of)
    except ValueError:
        raise BadRequestError("as_of must be an ISO date string (YYYY-MM-DD)") from None


def list_demos() -> list[dict]:
    demos = []
    if not DATA_DIR.exists():
        return demos
    for path in sorted(DATA_DIR.glob("*.json")):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not data.get("id"):
            continue
        demos.append(
            {
                "id": data["id"],
                "label": data.get("label") or data["id"],
                "short_label": data.get("short_label") or data.get("label"),
                "locale": data.get("locale") or "en",
                "jurisdiction": normalize_jurisdiction(data.get("jurisdiction"))
                or _default_jurisdiction(data.get("locale")),
                "headline": data.get("headline"),
                "service_name": (data.get("service") or {}).get("name"),
                "synthetic": bool(data.get("synthetic", True)),
                "screen_image": (data.get("screen") or {}).get("image"),
            }
        )
    return demos


def load_demo(demo_id: str) -> dict:
    if not isinstance(demo_id, str) or not DEMO_ID_RE.match(demo_id):
        raise NotFoundError(f"unknown demo: {demo_id!r}")
    path = DATA_DIR / f"{demo_id}.json"
    if not path.exists():
        raise NotFoundError(f"unknown demo: {demo_id}")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("id") != demo_id:
        raise NotFoundError(f"unknown demo: {demo_id}")
    return data


# ---------------------------------------------------------------------------
# Deterministic tail shared by demo and live scans
# ---------------------------------------------------------------------------


def _opt(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        s = " ".join(str(v) for v in value if v is not None).strip()
    else:
        s = str(value).strip()
    return s or None


def _exceptions(raw: dict):
    """`None` when the key is absent (unverified); `[]` when the clause states none."""
    if "exceptions" not in raw:
        return None
    value = raw.get("exceptions")
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        return [s] if s else []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if v is not None and str(v).strip()]
    return None


def _location_block(snap) -> tuple[dict, bool, object]:
    """From a snap result → (location dict, location_verified, box-to-draw)."""
    if snap is None:
        return (
            {"verified": True, "reason": "no_box", "box": None, "band": None, "coverage": None},
            True,
            None,
        )
    return snap, bool(snap["verified"]), snap["box"]


def _verify_claim(raw: dict, screen_text: str, index: int) -> dict:
    cid = str(raw.get("id") or f"C{index + 1}")
    text = str(raw.get("text") or "")
    raw_box = raw.get("box")
    q = verify_quote(text, screen_text, min_chars=MIN_CLAIM_CHARS)
    snap = snap_box_to_lines(text, screen_text, raw_box) if raw_box is not None else None
    location, location_verified, box = _location_block(snap)
    reason = q["reason"] if not q["verified"] else ("ok" if location_verified else f"location_{location['reason']}")
    return {
        "id": cid,
        "text": text,
        "box": box,
        "topic": raw.get("topic") or "other",
        "connection": {
            "product_name": _opt(raw.get("product_name")),
            "plan_name": _opt(raw.get("plan_name")),
            "price": _opt(raw.get("price")),
            "applies_to": _opt(raw.get("applies_to")),
        },
        "verification": {
            "verified": bool(q["verified"]),
            "reason": reason,
            "quote": q,
            "location": location,
            "location_verified": location_verified,
            "location_chip": None if location_verified else LOCATION_UNVERIFIED_CHIP,
        },
    }


def _verify_clause(raw: dict, terms_text: str, page_lookup: dict, index: int) -> dict:
    kid = str(raw.get("id") or f"K{index + 1}")
    quote = str(raw.get("quote") or "")
    page = raw.get("page")
    raw_box = raw.get("box")
    q = verify_quote(quote, terms_text, min_chars=MIN_QUOTE_CHARS)
    page_text = page_lookup.get(page) or terms_text
    snap = snap_box_to_lines(quote, page_text, raw_box) if raw_box is not None else None
    location, location_verified, box = _location_block(snap)
    reason = q["reason"] if not q["verified"] else ("ok" if location_verified else f"location_{location['reason']}")
    return {
        "id": kid,
        "ref": raw.get("ref") or "",
        "page": page,
        "topic": raw.get("topic") or "other",
        "quote": quote,
        "box": box,
        "connection": {
            "applies_to": _opt(raw.get("applies_to")),
            "exceptions": _exceptions(raw),
            "effective_date": _opt(raw.get("effective_date")),
        },
        "verification": {
            "verified": bool(q["verified"]),
            "reason": reason,
            "quote": q,
            "location": location,
            "location_verified": location_verified,
            "location_chip": None if location_verified else LOCATION_UNVERIFIED_CHIP,
        },
    }


def _consensus_block(consensus_reads: dict | None) -> dict:
    block = {
        "enabled": False,
        "reads": 0,
        "threshold": consensus.DEFAULT_THRESHOLD,
        "agreed": {"claims": 0, "clauses": 0},
        "abstained": [],
    }
    if not consensus_reads:
        return block
    abstained: list[dict] = []
    reads_seen = 0
    for side, text_key in (("claims", "text"), ("clauses", "quote")):
        reads = consensus_reads.get(side)
        if not reads:
            continue
        res = consensus.reconcile(reads, text_key=text_key)
        reads_seen = max(reads_seen, res["reads"])
        block["enabled"] = True
        block["threshold"] = res["threshold"]
        block["agreed"][side] = len(res["confirmed"])
        for item in res["abstained"]:
            abstained.append({"side": "claim" if side == "claims" else "clause", **item})
    block["reads"] = reads_seen
    block["abstained"] = abstained
    return block


def _build_report(
    *,
    scan_id: str,
    mode: str,
    recorded: bool,
    demo_id: str | None,
    locale: str,
    service: dict,
    screen_doc: dict,
    terms_doc: dict,
    claims_raw: list[dict],
    clauses_raw: list[dict],
    mismatch_candidates: list[dict],
    contract: dict | None,
    as_of: date,
    tavily=None,
    consensus_reads: dict | None = None,
    extraction_note: str | None = None,
    model_usage: str | None = None,
    jurisdiction: str | None = None,
    telemetry: dict | None = None,
) -> dict:
    screen_text = screen_doc.get("text") or ""
    pages = terms_doc.get("pages") or []
    page_texts = [p.get("text") or "" for p in pages]
    terms_text = "\n\n".join(page_texts)
    page_lookup = {}
    for i, page in enumerate(pages):
        page_lookup[page.get("page", i + 1)] = page.get("text") or ""
    doc_effective = terms_doc.get("effective") or terms_doc.get("effective_date")

    claims = [_verify_claim(c, screen_text, i) for i, c in enumerate(claims_raw or []) if isinstance(c, dict)]
    clauses = [_verify_clause(k, terms_text, page_lookup, i) for i, k in enumerate(clauses_raw or []) if isinstance(k, dict)]

    claims_by_id = {c["id"]: c for c in claims}
    clauses_by_id = {k["id"]: k for k in clauses}
    grounded_clause_ids = {k["id"] for k in clauses if k["verification"]["verified"]}

    findings: list[dict] = []
    rejected: list[dict] = []
    insufficient: list[dict] = []
    no_conflict: list[dict] = []
    candidate_claim_ids: set[str] = set()
    for i, m in enumerate(mismatch_candidates or []):
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or f"M{i + 1}")
        claim = claims_by_id.get(m.get("claim"))
        clause = clauses_by_id.get(m.get("clause"))
        if m.get("claim") is not None:
            candidate_claim_ids.add(str(m.get("claim")))
        reasons = []
        if claim is None:
            reasons.append("unknown_claim")
        if clause is None:
            reasons.append("unknown_clause")
        if claim is not None and not claim["verification"]["verified"]:
            reasons.append(f"claim_{claim['verification']['reason']}")
        if clause is not None and not clause["verification"]["verified"]:
            reasons.append(f"clause_{clause['verification']['reason']}")
        base = {
            "id": mid,
            "claim": m.get("claim"),
            "clause": m.get("clause"),
            "kind": m.get("kind") or "contradiction",
            "why": m.get("why") or "",
        }
        if reasons:
            rejected.append(
                {
                    **base,
                    "reason": "; ".join(reasons),
                    "quote": clause["quote"] if clause else None,
                    "ref": clause["ref"] if clause else None,
                    "status": "unverified",
                }
            )
            continue

        assessment = evidence.assess_pair(claim, clause, base, doc_effective=doc_effective, as_of=as_of)
        status = assessment["status"]
        if status == evidence.STATUS_NO_CONFLICT:
            no_conflict.append(
                {
                    **base,
                    "status": status,
                    "label": assessment["label"],
                    "reasons": assessment["reasons"],
                    "claim_quote": claim["text"],
                    "clause_quote": clause["quote"],
                    "clause_ref": clause["ref"],
                    "clause_page": clause["page"],
                }
            )
            continue
        if status == evidence.STATUS_INSUFFICIENT:
            insufficient.append(
                {
                    **base,
                    "status": status,
                    "label": assessment["label"],
                    "reasons": assessment["reasons"],
                    "evidence_chain": assessment["checks"],
                    "claim_quote": claim["text"],
                    "clause_quote": clause["quote"],
                    "clause_ref": clause["ref"],
                    "clause_page": clause["page"],
                }
            )
            continue

        findings.append(
            {
                **base,
                "status": "issued",
                "evidence_status": status,
                "evidence_label": assessment["label"],
                "evidence_chain": assessment["checks"],
                "downgrades": assessment["downgrades"],
                "reasons": assessment["reasons"],
                "claim_quote": claim["text"],
                "claim_box": claim["box"],
                "claim_location_verified": claim["verification"]["location_verified"],
                "claim_location_chip": claim["verification"]["location_chip"],
                "clause_quote": clause["quote"],
                "clause_ref": clause["ref"],
                "clause_page": clause["page"],
                "clause_box": clause["box"],
                "clause_location_verified": clause["verification"]["location_verified"],
                "clause_location_chip": clause["verification"]["location_chip"],
                "verification": {
                    "verified": True,
                    "claim_quote_ok": claim["verification"]["quote"]["verified"],
                    "claim_box_ok": True if claim["verification"]["location"]["reason"] == "no_box" else claim["verification"]["location_verified"],
                    "clause_quote_ok": clause["verification"]["quote"]["verified"],
                    "clause_box_ok": True if clause["verification"]["location"]["reason"] == "no_box" else clause["verification"]["location_verified"],
                    "clause_quote_method": clause["verification"]["quote"]["method"],
                },
            }
        )

    findings.sort(key=lambda f: (evidence.STATUS_ORDER.get(f["evidence_status"], 9), f["id"]))

    # Claims no candidate addressed: nothing to contradict → hand to the D2 audit.
    for c in claims:
        if c["verification"]["verified"] and c["id"] not in candidate_claim_ids:
            no_conflict.append(
                {
                    "id": f"NC-{c['id']}",
                    "claim": c["id"],
                    "clause": None,
                    "kind": "no_matching_clause",
                    "why": "No clause in the terms was proposed against this claim — nothing to contradict on this pair. Passed to the missing-clause audit (D2).",
                    "status": evidence.STATUS_NO_CONFLICT,
                    "label": evidence.STATUS_LABELS[evidence.STATUS_NO_CONFLICT],
                    "reasons": ["no_matching_clause"],
                    "claim_quote": c["text"],
                }
            )

    dropped_clauses = [
        {
            "id": k["id"],
            "ref": k["ref"],
            "page": k["page"],
            "quote": k["quote"],
            "topic": k["topic"],
            "reason": k["verification"]["reason"],
        }
        for k in clauses
        if not k["verification"]["verified"]
    ]
    location_unverified = [
        {
            "id": k["id"],
            "kind": "clause",
            "ref": k["ref"],
            "quote": k["quote"],
            "reason": k["verification"]["location"]["reason"],
            "chip": LOCATION_UNVERIFIED_CHIP,
        }
        for k in clauses
        if k["verification"]["verified"] and not k["verification"]["location_verified"]
    ] + [
        {
            "id": c["id"],
            "kind": "claim",
            "quote": c["text"],
            "reason": c["verification"]["location"]["reason"],
            "chip": LOCATION_UNVERIFIED_CHIP,
        }
        for c in claims
        if c["verification"]["verified"] and not c["verification"]["location_verified"]
    ]

    jur = normalize_jurisdiction(jurisdiction) or _default_jurisdiction(locale)
    try:
        rules_book = load_rules_book(jurisdiction=jur)
        snapshots = load_statutes(jurisdiction=jur)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from None
    audit = audit_terms(clauses, rules_book, snapshots, tavily=tavily)

    exit_cost = None
    if contract:
        try:
            exit_cost = compute_exit_cost(
                contract, as_of=as_of, grounded_clause_ids=grounded_clause_ids
            )
            exit_cost["basis"]["grounded"] = True
        except CalculationError as exc:
            exit_cost = {"error": str(exc), "currency": contract.get("currency") if isinstance(contract, dict) else None}

    if exit_cost and "error" not in exit_cost:
        notice = build_notice(
            service=service,
            locale=locale,
            as_of=exit_cost["as_of"],
            exit_cost=exit_cost,
            findings=findings,
            audit=audit,
            jurisdiction=jur,
        )
    else:
        notice = build_notice(
            service=service,
            locale=locale,
            as_of=as_of.isoformat(),
            exit_cost={},
            findings=findings,
            audit=audit,
            jurisdiction=jur,
        )

    consensus_block = _consensus_block(consensus_reads)

    claims_verified = sum(1 for c in claims if c["verification"]["verified"])
    clauses_verified = sum(1 for k in clauses if k["verification"]["verified"])
    total_items = len(claims) + len(clauses)
    grounding_rate = round((claims_verified + clauses_verified) / total_items, 4) if total_items else None
    confirmed_count = sum(1 for f in findings if f["evidence_status"] == evidence.STATUS_CONFIRMED)
    possible_count = sum(1 for f in findings if f["evidence_status"] == evidence.STATUS_POSSIBLE)

    report = {
        "scan_id": scan_id,
        "generated_at": _now_utc(),
        "mode": mode,
        "recorded": recorded,
        "demo_id": demo_id,
        "synthetic": bool(service.get("synthetic", False)) if isinstance(service, dict) else False,
        "locale": locale,
        "jurisdiction": audit.get("jurisdiction"),
        "jurisdiction_label": audit.get("jurisdiction_label"),
        "service": service,
        "model": {
            "id": MODEL_ID,
            "provider": MODEL_PROVIDER,
            "endpoint": NEBIUS_ENDPOINT,
            "usage": model_usage
            or ("Recorded extraction replayed in demo mode (no live inference call)." if recorded else "Live inference."),
        },
        "telemetry": telemetry if telemetry is not None else _empty_telemetry(),
        "documents": {
            "screen": screen_doc,
            "terms": terms_doc,
        },
        "evidence_statuses": evidence.ALL_STATUSES,
        "claims": claims,
        "clauses": clauses,
        "findings": findings,
        "insufficient_evidence": insufficient,
        "no_conflict": no_conflict,
        "consensus": consensus_block,
        "rejected": rejected,
        "dropped_clauses": dropped_clauses,
        "location_unverified": location_unverified,
        "audit": audit,
        "exit_cost": exit_cost,
        "notice": notice,
        "stats": {
            "claims": len(claims),
            "claims_verified": claims_verified,
            "clauses": len(clauses),
            "clauses_verified": clauses_verified,
            "findings": len(findings),
            "confirmed_conflicts": confirmed_count,
            "possible_conflicts": possible_count,
            "insufficient_evidence": len(insufficient),
            "no_conflict": len(no_conflict),
            "abstained": len(consensus_block["abstained"]),
            "rejected": len(rejected),
            "dropped_clauses": len(dropped_clauses),
            "grounding_rate": grounding_rate,
        },
    }
    if extraction_note:
        report["extraction_note"] = extraction_note
    return report


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def run_demo_scan(demo_id: str, *, as_of=None) -> dict:
    demo = load_demo(demo_id)
    as_of_date = _validate_as_of(as_of)
    service = dict(demo.get("service") or {})
    service["synthetic"] = bool(demo.get("synthetic", True))
    extraction = demo.get("extraction") or {}
    return _build_report(
        scan_id="cg-" + uuid.uuid4().hex[:10],
        mode="demo",
        recorded=True,
        demo_id=demo["id"],
        locale=demo.get("locale") or "en",
        service=service,
        screen_doc=demo.get("screen") or {},
        terms_doc=demo.get("terms") or {},
        claims_raw=extraction.get("claims") or [],
        clauses_raw=extraction.get("clauses") or [],
        mismatch_candidates=extraction.get("mismatch_candidates") or [],
        contract=demo.get("contract"),
        as_of=as_of_date,
        tavily=None,
        consensus_reads=demo.get("triple_read"),
        extraction_note=extraction.get("note"),
        jurisdiction=normalize_jurisdiction(demo.get("jurisdiction"))
        or _default_jurisdiction(demo.get("locale")),
    )


def _check_side(side, name: str) -> tuple[str, list[str]]:
    if side is None:
        return "", []
    if not isinstance(side, dict):
        raise BadRequestError(f"{name} must be an object with text and/or images")
    text = side.get("text") or ""
    images = side.get("images") or []
    if not isinstance(text, str):
        raise BadRequestError(f"{name}.text must be a string")
    if len(text) > MAX_TEXT_CHARS:
        raise BadRequestError(f"{name}.text is too long (max {MAX_TEXT_CHARS} characters)")
    if not isinstance(images, list) or any(not isinstance(i, str) for i in images):
        raise BadRequestError(f"{name}.images must be a list of base64 data URLs")
    if len(images) > MAX_IMAGES_PER_SIDE:
        raise BadRequestError(f"{name}.images supports at most {MAX_IMAGES_PER_SIDE} images")
    for img in images:
        if not adapters._DATA_URL_RE.match(img):
            raise BadRequestError(f"{name}.images entries must be data:image/...;base64 URLs")
    return text, images


def _parse_term_pages(text: str) -> list[dict]:
    """Split a model transcript into pages on `[PAGE n]` markers."""
    if not isinstance(text, str) or not text.strip():
        return []
    matches = list(PAGE_MARKER_RE.finditer(text))
    if not matches:
        return [{"page": 1, "heading": "", "text": text.strip()}]
    pages: list[dict] = []
    pre = text[: matches[0].start()].strip()
    if pre:
        pages.append({"page": 1, "heading": "", "text": pre})
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        pages.append({"page": int(m.group(1)), "heading": "", "text": text[m.end() : end].strip()})
    return pages


def run_live_scan(payload: dict, env: dict | None = None, transport=None) -> dict:
    env = env or {}
    api_key = (env.get("NEBIUS_API_KEY") or "").strip()
    if not api_key:
        raise ConfigurationError(
            "Live mode is not configured: set NEBIUS_API_KEY (Nebius Token Factory). Demo mode works without a key."
        )

    screen = payload.get("screen") or {}
    terms = payload.get("terms") or {}
    screen_text, screen_images = _check_side(screen, "screen")
    terms_text, terms_images = _check_side(terms, "terms")
    if not screen_text and not screen_images:
        raise BadRequestError("screen needs text or at least one image")
    if not terms_text and not terms_images:
        raise BadRequestError("terms needs text or at least one image")

    as_of_date = _validate_as_of(payload.get("as_of"))
    client = adapters.NebiusClient(api_key, transport=transport)
    triple = bool(payload.get("triple_read"))
    consensus_reads = None
    try:
        if triple:
            # 3 independent reads per side; quotes that all three agree on are
            # kept, anything else abstains (`consensus.reconcile`).
            screen_reads = adapters.triple_read(adapters.read_screen, client, screen_text, screen_images)
            terms_reads = adapters.triple_read(adapters.read_terms, client, terms_text, terms_images)
            claim_cons = consensus.reconcile([r["claims"] for r in screen_reads], text_key="text")
            clause_cons = consensus.reconcile([r["clauses"] for r in terms_reads], text_key="quote")
            claims_raw = claim_cons["confirmed"]
            clauses_raw = clause_cons["confirmed"]
            consensus_reads = {
                "claims": [r["claims"] for r in screen_reads],
                "clauses": [r["clauses"] for r in terms_reads],
            }
            screen_read = screen_reads[0]
            terms_read = terms_reads[0]
            mismatches_raw = adapters.propose_mismatches(client, claims_raw, clauses_raw)
        else:
            screen_read = adapters.read_screen(client, screen_text, screen_images)
            terms_read = adapters.read_terms(client, terms_text, terms_images)
            claims_raw = screen_read["claims"]
            clauses_raw = terms_read["clauses"]
            mismatches_raw = adapters.propose_mismatches(client, claims_raw, clauses_raw)
    except adapters.MissingApiKeyError as exc:
        raise ConfigurationError(str(exc)) from None
    except adapters.AdapterError as exc:
        raise PipelineError(str(exc), code="upstream_error", status=502) from None

    # Grounding source: the user's own text layer when present; otherwise the
    # model's transcript of the page images (substring + line-band checks still run).
    grounded_screen_text = screen_text if screen_text.strip() else (screen_read.get("transcript") or "")
    grounded_terms_text = terms_text if terms_text.strip() else (terms_read.get("transcript") or "")
    verification_basis = "user_text" if (terms_text.strip() or screen_text.strip()) else "model_transcript"

    tavily = None
    if (env.get("TAVILY_API_KEY") or "").strip():
        tavily = adapters.TavilyClient(env["TAVILY_API_KEY"], transport=transport)

    locale = payload.get("locale") or "en"
    service = {
        "name": payload.get("service_name") or "Scanned service",
        "provider": payload.get("provider") or "",
        "contact": payload.get("contact") or "",
        "currency": (payload.get("contract") or {}).get("currency") if isinstance(payload.get("contract"), dict) else None,
        "synthetic": False,
    }
    screen_doc = {
        "title": "Uploaded checkout screen",
        "image": None,
        "image_count": len(screen_images),
        "text": grounded_screen_text,
    }
    terms_doc = {
        "title": "Uploaded terms of service",
        "image_count": len(terms_images),
        "effective": terms_read.get("effective_date") or None,
        "pages": _parse_term_pages(grounded_terms_text),
    }
    contract = payload.get("contract") if isinstance(payload.get("contract"), dict) else None
    jurisdiction = normalize_jurisdiction(payload.get("jurisdiction")) or _default_jurisdiction(locale)

    report = _build_report(
        scan_id="cg-" + uuid.uuid4().hex[:10],
        mode="live",
        recorded=False,
        demo_id=None,
        locale=locale,
        service=service,
        screen_doc=screen_doc,
        terms_doc=terms_doc,
        claims_raw=claims_raw,
        clauses_raw=clauses_raw,
        mismatch_candidates=mismatches_raw,
        contract=contract,
        as_of=as_of_date,
        tavily=tavily,
        consensus_reads=consensus_reads,
        model_usage="Live inference via Nebius Token Factory chat/completions (nvidia/Nemotron-3.5-Super-VL)."
        + (" Triple independent read per side (3x screen + 3x terms)." if triple else ""),
        jurisdiction=jurisdiction,
        telemetry=client.telemetry(),
    )
    report["verification_basis"] = verification_basis
    report["triple_read"] = triple
    return report


def run_scan(payload: dict, env: dict | None = None, transport=None) -> dict:
    if not isinstance(payload, dict):
        raise BadRequestError("request body must be a JSON object")
    demo_id = payload.get("demo_id")
    if demo_id:
        return run_demo_scan(demo_id, as_of=payload.get("as_of"))
    mode = payload.get("mode")
    if mode == "demo":
        raise BadRequestError("demo mode needs a demo_id")
    return run_live_scan(payload, env, transport)


def calculate_month(payload: dict, *, env: dict | None = None) -> dict:
    """Server-side calculator for the interactive slider (`POST /api/calculate`)."""
    if not isinstance(payload, dict):
        raise BadRequestError("request body must be a JSON object")
    demo_id = payload.get("demo_id")
    month = payload.get("month")
    if isinstance(month, bool) or not isinstance(month, int):
        raise BadRequestError("month must be an integer")
    if demo_id:
        demo = load_demo(demo_id)
        contract = demo.get("contract")
        if not contract:
            raise BadRequestError("demo has no contract spec")
        # basis clause must be grounded in the demo's terms before pricing
        report_clauses = demo.get("extraction", {}).get("clauses") or []
        terms_text = "\n\n".join(p.get("text") or "" for p in (demo.get("terms") or {}).get("pages") or [])
        grounded = {
            k.get("id")
            for k in report_clauses
            if verify_quote(k.get("quote") or "", terms_text, min_chars=MIN_QUOTE_CHARS)["verified"]
        }
        basis_id = (contract.get("basis") or {}).get("penalty_clause")
        if basis_id and basis_id not in grounded:
            raise BadRequestError(f"basis clause {basis_id} is not grounded")
        try:
            result = compute_at(contract, month)
        except CalculationError as exc:
            raise BadRequestError(str(exc)) from None
        result["demo_id"] = demo_id
        result["as_of"] = _validate_as_of(payload.get("as_of")).isoformat()
        return result

    spec = payload.get("contract")
    if not isinstance(spec, dict):
        raise BadRequestError("provide demo_id or a contract spec")
    try:
        return compute_at(spec, month)
    except CalculationError as exc:
        raise BadRequestError(str(exc)) from None
