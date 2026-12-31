"""Transport-agnostic API + static handler.

`handle(method, path, query, headers, body, env)` is the whole application
surface: a plain request in, a plain response dict out
(`{status, headers, body: bytes}`). `server.py` adapts it to Python's stdlib
HTTP server; the same contract maps 1:1 onto a Cloudflare Pages Function
(`request -> env -> Response`) without touching the pipeline.
"""

from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.parse
from pathlib import Path

from . import MODEL_ID, MODEL_PROVIDER, __version__
from . import pipeline
from .audit import DEFAULT_JURISDICTION, available_jurisdictions, load_statutes

PROJECT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = PROJECT_DIR / "public"
DEMO_DIR = PROJECT_DIR / "demo_data"
MAX_BODY_BYTES = 12 * 1024 * 1024
RATE_WINDOW_SECONDS = 60.0
DEFAULT_RATE_LIMIT = 30

DISCLAIMER = "Not legal advice. Informational audit only. Demo documents are synthetic."

# Sent on every API and static response (the pages use no inline script, no CDN).
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; img-src 'self' data: blob:; "
        "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
}

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

_rate_buckets: dict[str, list[float]] = {}


def _json(status: int, payload: dict, extra_headers: dict | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        **SECURITY_HEADERS,
    }
    if extra_headers:
        headers.update(extra_headers)
    return {"status": status, "headers": headers, "body": body}


def _error(status: int, code: str, message: str) -> dict:
    return _json(status, {"ok": False, "error": {"code": code, "message": message}})


def _roots(env: dict) -> tuple[Path, Path]:
    public = Path(env.get("CLAUSE_GAP_PUBLIC_DIR") or PUBLIC_DIR)
    demo = Path(env.get("CLAUSE_GAP_DEMO_DIR") or DEMO_DIR)
    return public, demo


def _rate_limit_exceeded(client_ip: str, env: dict) -> bool:
    raw = str(env.get("CLAUSE_GAP_RATE_LIMIT", DEFAULT_RATE_LIMIT)).strip()
    try:
        limit = int(raw)
    except ValueError:
        limit = DEFAULT_RATE_LIMIT
    if limit <= 0:
        return False
    now = time.monotonic()
    bucket = [t for t in _rate_buckets.get(client_ip, []) if now - t < RATE_WINDOW_SECONDS]
    if len(bucket) >= limit:
        _rate_buckets[client_ip] = bucket
        return True
    bucket.append(now)
    _rate_buckets[client_ip] = bucket
    return False


def reset_rate_limits() -> None:
    _rate_buckets.clear()


def _client_ip(headers: dict) -> str:
    lowered = {str(k).lower(): v for k, v in (headers or {}).items()}
    forwarded = lowered.get("x-forwarded-for")
    if forwarded:
        return str(forwarded).split(",")[0].strip() or "local"
    return str(lowered.get("x-real-ip") or "local")


def _parse_json_body(body: bytes) -> dict:
    if not body:
        return {}
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise pipeline.BadRequestError("request body must be valid UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise pipeline.BadRequestError("request body must be a JSON object")
    return data


def _status_payload(env: dict) -> dict:
    nebius_ok = bool((env.get("NEBIUS_API_KEY") or "").strip())
    tavily_ok = bool((env.get("TAVILY_API_KEY") or "").strip())
    return {
        "ok": True,
        "service": "Clause Gap",
        "version": __version__,
        "model": {"id": MODEL_ID, "provider": MODEL_PROVIDER, "endpoint": pipeline.NEBIUS_ENDPOINT},
        "live": {
            "configured": nebius_ok,
            "nebius": nebius_ok,
            "tavily": tavily_ok,
            "mode_note": "Live mode is configured." if nebius_ok else "Live mode unavailable: set NEBIUS_API_KEY. Demo mode works without a key.",
        },
        "demo_mode": True,
        "demos": pipeline.list_demos(),
        "jurisdictions": [
            {"id": jid, "label": (load_statutes(jurisdiction=jid).get("jurisdiction_label") or jid)}
            for jid in available_jurisdictions()
        ],
        "default_jurisdiction": DEFAULT_JURISDICTION,
        "disclaimer": DISCLAIMER,
    }


def _handle_api(method: str, path: str, headers: dict, body: bytes, env: dict) -> dict:
    if path == "/api/health" and method in ("GET", "HEAD"):
        return _json(200, {"ok": True, "version": __version__})

    if path == "/api/status" and method in ("GET", "HEAD"):
        return _json(200, _status_payload(env))

    if path == "/api/demos" and method in ("GET", "HEAD"):
        return _json(200, {"ok": True, "demos": pipeline.list_demos()})

    if path == "/api/scan":
        if method != "POST":
            return _error(405, "method_not_allowed", "Use POST /api/scan")
        if len(body) > MAX_BODY_BYTES:
            return _error(413, "payload_too_large", f"Request body exceeds {MAX_BODY_BYTES} bytes")
        if _rate_limit_exceeded(_client_ip(headers), env):
            return _error(429, "rate_limited", "Too many scans from this address. Try again in a minute.")
        payload = _parse_json_body(body)
        report = pipeline.run_scan(payload, env)
        return _json(200, {"ok": True, "report": report})

    if path == "/api/calculate":
        if method != "POST":
            return _error(405, "method_not_allowed", "Use POST /api/calculate")
        if len(body) > MAX_BODY_BYTES:
            return _error(413, "payload_too_large", f"Request body exceeds {MAX_BODY_BYTES} bytes")
        payload = _parse_json_body(body)
        result = pipeline.calculate_month(payload, env=env)
        return _json(200, {"ok": True, "result": result})

    return _error(404, "not_found", f"Unknown API route: {path}")


def _serve_static(path: str, env: dict, head: bool = False) -> dict:
    public_dir, demo_dir = _roots(env)
    decoded = urllib.parse.unquote(path)
    if decoded in ("/", "/index.html"):
        rel, root = "index.html", public_dir
    elif decoded.startswith("/demo/"):
        rel, root = decoded[len("/demo/") :], demo_dir
    else:
        rel, root = decoded.lstrip("/"), public_dir

    parts = [p for p in rel.split("/") if p]
    if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
        return _error(404, "not_found", "File not found")

    try:
        root_resolved = root.resolve()
        target = (root_resolved / Path(*parts)).resolve()
    except OSError:
        return _error(404, "not_found", "File not found")

    if root_resolved not in target.parents or not target.is_file():
        return _error(404, "not_found", "File not found")

    try:
        data = target.read_bytes()
    except OSError:
        return _error(404, "not_found", "File not found")

    suffix = target.suffix.lower()
    if suffix not in STATIC_TYPES and suffix not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".woff2"):
        return _error(404, "not_found", "File not found")
    ctype = STATIC_TYPES.get(suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"

    headers = {
        "Content-Type": ctype,
        "Content-Length": str(len(data)),
        "Cache-Control": "no-store",
        **SECURITY_HEADERS,
    }
    return {"status": 200, "headers": headers, "body": b"" if head else data}


def handle(
    method: str,
    path: str,
    query: dict | None = None,
    headers: dict | None = None,
    body: bytes | None = None,
    env: dict | None = None,
) -> dict:
    """Single entry point: returns {status, headers, body(bytes)}."""
    env = env if env is not None else dict(os.environ)
    headers = headers or {}
    body = body if body is not None else b""
    method = (method or "GET").upper()
    clean_path = urllib.parse.urlsplit(path or "/").path or "/"

    if clean_path.startswith("/api/"):
        try:
            return _handle_api(method, clean_path, headers, body, env)
        except pipeline.PipelineError as exc:
            return _error(exc.status, exc.code, str(exc))
        except Exception:  # never leak internals or credentials to the client
            return _error(500, "internal_error", "Unexpected server error")

    if method in ("GET", "HEAD"):
        return _serve_static(clean_path, env, head=(method == "HEAD"))
    return _error(405, "method_not_allowed", "Method not allowed")
