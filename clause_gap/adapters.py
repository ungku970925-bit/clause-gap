"""Thin service adapters: Nebius Token Factory and Tavily.

Standard library only. Credentials are read from the environment by the caller
and are never logged or echoed in errors. Every HTTP call goes through an
injectable `transport(method, url, headers, payload, timeout) -> (status, json)`
so tests — or a different host runtime — can swap the network layer.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

NEBIUS_ENDPOINT = "https://api.tokenfactory.nebius.com/v1/chat/completions"
NEBIUS_MODEL = "nvidia/Nemotron-3.5-Super-VL"
TAVILY_ENDPOINT = "https://api.tavily.com/search"
DEFAULT_TIMEOUT = 90
_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$")

# Public list price for nvidia/Nemotron-3.5-Super-VL on Nebius Token Factory
# (blueprint.md, model catalog 2026-12-31): $0.30 / 1M input, $0.90 / 1M output.
PRICE_INPUT_PER_1M_USD = 0.30
PRICE_OUTPUT_PER_1M_USD = 0.90

# Official-source whitelist sent to Tavily as `include_domains`, per jurisdiction.
OFFICIAL_DOMAINS = {
    "US": ["ftc.gov", "ecfr.gov", "uscode.house.gov", "law.cornell.edu", "federalregister.gov", "ca8.uscourts.gov"],
    "KR": ["law.go.kr", "moleg.go.kr", "ftc.go.kr", "kca.go.kr"],
}


def official_domains(jurisdiction: str | None) -> list[str]:
    """Return the official-source domain whitelist for a jurisdiction."""
    key = str(jurisdiction or "US").strip().upper()
    return list(OFFICIAL_DOMAINS.get(key, OFFICIAL_DOMAINS["US"]))


class AdapterError(RuntimeError):
    """Transport/API failure. Messages never contain credentials."""


class MissingApiKeyError(AdapterError):
    """Raised when a live call is attempted without its environment key."""


def urllib_transport(method: str, url: str, headers: dict | None, payload, timeout: float = DEFAULT_TIMEOUT):
    """Default transport backed by urllib.request."""
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(body)
            except json.JSONDecodeError:
                return resp.status, {"raw": body[:400]}
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = {"raw": body[:300]}
        except Exception:  # pragma: no cover - defensive
            parsed = {}
        return exc.code, parsed
    except urllib.error.URLError as exc:
        raise AdapterError(f"network error contacting {url.split('/')[2]}: {exc.reason}") from None


class NebiusClient:
    """OpenAI-compatible chat/completions client for Nebius Token Factory."""

    def __init__(
        self,
        api_key: str | None,
        *,
        transport=None,
        endpoint: str = NEBIUS_ENDPOINT,
        model: str = NEBIUS_MODEL,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.api_key = (api_key or "").strip()
        self.transport = transport or urllib_transport
        self.endpoint = endpoint
        self.model = model
        self.timeout = timeout
        self._telemetry = {
            "calls": 0,
            "usage_reported_calls": 0,
            "latency_ms": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "estimated_cost_usd": 0.0,
        }

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def telemetry(self) -> dict:
        """Measured usage + wall-clock latency across this client's chat calls."""
        return {
            "calls": self._telemetry["calls"],
            "usage_reported_calls": self._telemetry["usage_reported_calls"],
            "latency_ms": self._telemetry["latency_ms"],
            "prompt_tokens": self._telemetry["prompt_tokens"],
            "completion_tokens": self._telemetry["completion_tokens"],
            "estimated_cost_usd": round(self._telemetry["estimated_cost_usd"], 6),
            "model": self.model,
            "pricing_per_1m_usd": {"input": PRICE_INPUT_PER_1M_USD, "output": PRICE_OUTPUT_PER_1M_USD},
            "source": "measured",
        }

    def _record_usage(self, data) -> None:
        """Keep the OpenAI-compatible `usage` block (never dropped)."""
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return
        pt = usage.get("prompt_tokens")
        ct = usage.get("completion_tokens")
        if isinstance(pt, bool):
            pt = None
        if isinstance(ct, bool):
            ct = None
        if isinstance(pt, (int, float)):
            self._telemetry["prompt_tokens"] += int(pt)
        if isinstance(ct, (int, float)):
            self._telemetry["completion_tokens"] += int(ct)
        if isinstance(pt, (int, float)) or isinstance(ct, (int, float)):
            self._telemetry["usage_reported_calls"] += 1
        self._telemetry["estimated_cost_usd"] = (
            self._telemetry["prompt_tokens"] / 1_000_000 * PRICE_INPUT_PER_1M_USD
            + self._telemetry["completion_tokens"] / 1_000_000 * PRICE_OUTPUT_PER_1M_USD
        )

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        response_format: dict | None = None,
    ) -> str:
        if not self.api_key:
            raise MissingApiKeyError("NEBIUS_API_KEY is not configured (live mode unavailable)")
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        started = time.perf_counter()
        status, data = self.transport("POST", self.endpoint, headers, payload, self.timeout)
        self._telemetry["calls"] += 1
        self._telemetry["latency_ms"] += int(round((time.perf_counter() - started) * 1000))
        if status == 200:
            self._record_usage(data)
        if status != 200:
            detail = ""
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or "")[:200]
                elif isinstance(err, str):
                    detail = err[:200]
            raise AdapterError(f"Nebius Token Factory returned HTTP {status}" + (f": {detail}" if detail else ""))
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise AdapterError("unexpected Nebius response shape (no choices[0].message.content)") from None
        if isinstance(content, list):  # some gateways return content parts
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in content
            )
        return str(content or "")


class TavilyClient:
    """Tavily Search client used to re-verify statute quotes live."""

    def __init__(self, api_key: str | None, *, transport=None, endpoint: str = TAVILY_ENDPOINT, timeout: float = 45):
        self.api_key = (api_key or "").strip()
        self.transport = transport or urllib_transport
        self.endpoint = endpoint
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def search(
        self,
        query: str,
        *,
        max_results: int = 5,
        include_domains: list[str] | None = None,
    ) -> list[dict]:
        if not self.api_key:
            raise MissingApiKeyError("TAVILY_API_KEY is not configured")
        payload = {
            "api_key": self.api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
            "include_answer": False,
            "include_raw_content": False,
        }
        if include_domains:
            payload["include_domains"] = list(include_domains)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        status, data = self.transport("POST", self.endpoint, headers, payload, self.timeout)
        if status != 200:
            raise AdapterError(f"Tavily returned HTTP {status}")
        results = []
        for item in (data or {}).get("results", []) or []:
            if isinstance(item, dict):
                results.append(
                    {
                        "title": item.get("title") or "",
                        "url": item.get("url") or "",
                        "content": item.get("content") or "",
                        "score": item.get("score"),
                    }
                )
        return results


# --------------------------------------------------------------------------
# Prompting helpers (NVIDIA Nemotron 3.5 Super VL)
# --------------------------------------------------------------------------

CLAIMS_PROMPT = (
    "You read checkout and payment screens for a consumer-protection audit. "
    "List every promise, price or condition a reasonable consumer would rely on when clicking the button. "
    "Return ONLY valid JSON with this exact shape: "
    '{"screen_text":"...","claims":[{"id":"C1","text":"...","box":[x0,y0,x1,y1],"topic":"termination|price|trial|refund|auto_renewal|other",'
    '"product_name":"...","plan_name":"...","price":"...","applies_to":"..."}]}. '
    "Rules: `screen_text` is the full text visible on the screen exactly as you read it (used by a deterministic checker); "
    "copy each claim's `text` verbatim from that reading (never paraphrase or translate); "
    "`box` is the rectangle around that text on a 0..1000 grid (x0,y0 top-left; x1,y1 bottom-right) and may be omitted when no image was given; "
    "`product_name`, `plan_name`, `price` and `applies_to` are connection fields — copy them from words actually printed on THIS screen "
    "and write an empty string when the screen does not show them (never guess or invent a plan name); "
    "1-6 claims only."
)

CLAUSES_PROMPT = (
    "You extract clauses from terms of service for a consumer-protection audit. "
    "Return ONLY valid JSON: "
    '{"effective_date":"YYYY-MM-DD if the document prints one, else empty","transcript":"...",'
    '"clauses":[{"id":"K1","ref":"\u00a74.1","page":2,"quote":"...","box":[x0,y0,x1,y1],'
    '"topic":"termination_fee|auto_renewal|trial|refund|liability|termination_by_company|jurisdiction|privacy_third_party|business_info|withdrawal|cancellation|other",'
    '"applies_to":"the product / plan / group this clause applies to, in the clause\'s own words",'
    '"exceptions":[],"effective_date":"YYYY-MM-DD if printed, else empty"}]}. '
    "Rules: `transcript` is the full text of the terms exactly as you read it (pages separated by [PAGE n]) and is used by a deterministic checker; "
    "`quote` MUST be an exact substring of that transcript, copied character for character — never rewrite or summarise. "
    "`ref` is the section number as printed. `page` is the 1-based page. `box` uses a 0..1000 grid on that page image; "
    "omit `box` if no image was given. `applies_to` and `exceptions` are required keys — never omit them. "
    "`applies_to` is the plan or audience named in or next to the clause (empty string if the text names none). "
    "`exceptions` lists any conditions or carve-outs the clause itself states as short verbatim quotes; use [] ONLY when the clause states none — do not omit the key. "
    "Extract up to 30 clauses that matter to billing, cancellation, refunds, liability, disputes, privacy and company identity."
)

MISMATCH_PROMPT = (
    "You compare what a checkout screen promised (claims) with what the terms actually say (clauses). "
    "Return ONLY valid JSON: "
    '{"mismatches":[{"id":"M1","claim":"C1","clause":"K4","kind":"contradiction|misleading_omission|compatible","why":"one or two plain sentences"}]}. '
    "Rules: only pair a claim with a clause that directly addresses it; if a claim has no matching clause say nothing about it. "
    "Mark `contradiction` when the clause negates or charges for what the screen promised, `misleading_omission` when the screen hides a condition that changes the deal, "
    "and `compatible` when they agree. Do not output a confidence level or severity — a deterministic evidence check decides "
    "CONFIRMED CONFLICT / POSSIBLE CONFLICT / INSUFFICIENT EVIDENCE afterwards. "
    "`why` must reference the quoted words. Do not invent clause ids."
)


def build_user_content(prompt_text: str | None, images: list[str] | None = None) -> list[dict]:
    """Build OpenAI-style multimodal content parts (text + data-URL images)."""
    parts: list[dict] = []
    if prompt_text:
        parts.append({"type": "text", "text": prompt_text})
    for img in images or []:
        if not isinstance(img, str) or not _DATA_URL_RE.match(img):
            raise AdapterError("images must be base64 data URLs (data:image/png;base64,...)")
        parts.append({"type": "image_url", "image_url": {"url": img}})
    return parts


def parse_json_block(text: str) -> dict:
    """Parse the first JSON object out of a model response (fenced or raw)."""
    if not isinstance(text, str) or not text.strip():
        raise AdapterError("model returned an empty response")
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL)
    if fenced:
        cleaned = fenced.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise AdapterError("model response did not contain a JSON object")
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AdapterError(f"model returned invalid JSON: {exc.msg}") from None
    if not isinstance(parsed, dict):
        raise AdapterError("model JSON was not an object")
    return parsed


def read_screen(client: NebiusClient, screen_text: str, screen_images: list[str] | None = None) -> dict:
    """Return {"claims": [...], "transcript": str} from the checkout screen."""
    hint = f"\n\nScreen text (OCR / source):\n{screen_text}" if screen_text else ""
    instruction = "Read this checkout screen and extract the claims." + hint
    if screen_images:
        content = build_user_content(instruction, screen_images)
    else:
        content = instruction
    raw = client.chat(
        [
            {"role": "system", "content": CLAIMS_PROMPT},
            {"role": "user", "content": content},
        ],
        max_tokens=2048,
    )
    data = parse_json_block(raw)
    claims = data.get("claims")
    transcript = data.get("screen_text") or ""
    return {
        "claims": claims if isinstance(claims, list) else [],
        "transcript": transcript if isinstance(transcript, str) else "",
    }


def extract_claims(client: NebiusClient, screen_text: str, screen_images: list[str] | None = None) -> list[dict]:
    return read_screen(client, screen_text, screen_images)["claims"]


def read_terms(client: NebiusClient, terms_text: str, terms_images: list[str] | None = None) -> dict:
    """Return {"clauses": [...], "transcript": str, "effective_date": str} from the terms."""
    hint = f"\n\nTerms text:\n{terms_text}" if terms_text else ""
    instruction = "Read these terms of service and extract the clauses." + hint
    if terms_images:
        content = build_user_content(instruction, terms_images)
    else:
        content = instruction
    raw = client.chat(
        [
            {"role": "system", "content": CLAUSES_PROMPT},
            {"role": "user", "content": content},
        ],
        max_tokens=4096,
    )
    data = parse_json_block(raw)
    clauses = data.get("clauses")
    transcript = data.get("transcript") or ""
    effective = data.get("effective_date") or ""
    return {
        "clauses": clauses if isinstance(clauses, list) else [],
        "transcript": transcript if isinstance(transcript, str) else "",
        "effective_date": effective if isinstance(effective, str) else "",
    }


def extract_clauses(client: NebiusClient, terms_text: str, terms_images: list[str] | None = None) -> list[dict]:
    return read_terms(client, terms_text, terms_images)["clauses"]


def triple_read(fn, *args, reads: int = 3, **kwargs) -> list[dict]:
    """Call a reader (`read_screen` / `read_terms`) `reads` times, independently.

    Each call is its own model request, so the answers are three independent
    readings of the same page. Reconcile with `consensus.reconcile`: quotes
    that all three agree on are kept, everything else abstains.
    """
    out = []
    for _ in range(max(1, int(reads))):
        out.append(fn(*args, **kwargs))
    return out


def propose_mismatches(client: NebiusClient, claims: list[dict], clauses: list[dict]) -> list[dict]:
    payload = json.dumps(
        {
            "claims": [{"id": c.get("id"), "text": c.get("text"), "topic": c.get("topic")} for c in claims],
            "clauses": [
                {"id": k.get("id"), "ref": k.get("ref"), "quote": k.get("quote"), "topic": k.get("topic")}
                for k in clauses
            ],
        },
        ensure_ascii=False,
    )
    raw = client.chat(
        [
            {"role": "system", "content": MISMATCH_PROMPT},
            {"role": "user", "content": payload},
        ],
        max_tokens=3072,
    )
    data = parse_json_block(raw)
    items = data.get("mismatches")
    return items if isinstance(items, list) else []
