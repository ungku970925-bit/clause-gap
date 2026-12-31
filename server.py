#!/usr/bin/env python3
"""Clause Gap local server (Python stdlib only).

Usage:
    python3 server.py                 # http://127.0.0.1:8787
    PORT=8787 python3 server.py
    NEBIUS_API_KEY=... TAVILY_API_KEY=... python3 server.py

Loads KEY=VALUE lines from a local `.env` (never committed) when present.
Without NEBIUS_API_KEY the app runs in demo mode: both one-click synthetic
scenarios work end to end through the same deterministic pipeline.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from clause_gap import api, pipeline  # noqa: E402

ENV_KEYS = ("NEBIUS_API_KEY", "TAVILY_API_KEY", "CLAUSE_GAP_RATE_LIMIT")


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing environment wins."""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ and value != "":
            os.environ[key] = value


class ClauseGapHandler(BaseHTTPRequestHandler):
    server_version = "ClauseGap/0.1"
    protocol_version = "HTTP/1.1"

    def _dispatch(self, method: str) -> None:
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header) if length_header else 0
        except ValueError:
            length = 0
        if length < 0 or length > api.MAX_BODY_BYTES:
            body = api._error(413, "payload_too_large", "Request body too large")  # noqa: SLF001
            self._write(body)
            return
        raw = self.rfile.read(length) if length else b""
        split = urlsplit(self.path)
        query = parse_qs(split.query)
        headers = {k: v for k, v in self.headers.items()}
        env = {k: os.environ.get(k, "") for k in ENV_KEYS if os.environ.get(k) is not None}
        env.setdefault("CLAUSE_GAP_PUBLIC_DIR", str(PROJECT_DIR / "public"))
        env.setdefault("CLAUSE_GAP_DEMO_DIR", str(PROJECT_DIR / "demo_data"))
        result = api.handle(method, split.path, query, headers, raw, env)
        self._write(result)

    def _write(self, result: dict) -> None:
        status = int(result.get("status", 500))
        headers = result.get("headers", {})
        body = result.get("body", b"")
        try:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            if "Content-Length" not in headers:
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._write(
            {
                "status": 204,
                "headers": {"Allow": "GET, HEAD, POST, OPTIONS", "Content-Length": "0", **api.SECURITY_HEADERS},
                "body": b"",
            }
        )

    def log_message(self, fmt: str, *args) -> None:  # concise, no secrets in URLs
        sys.stderr.write("[clause-gap] %s - %s\n" % (self.address_string(), fmt % args))


def build_server(host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), ClauseGapHandler)
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clause Gap local server (promise-vs-print audit)")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8787")))
    parser.add_argument("--env-file", default=str(PROJECT_DIR / ".env"))
    args = parser.parse_args(argv)

    load_dotenv(Path(args.env_file))

    server = build_server(args.host, args.port)

    def _shutdown(signum, frame):  # pragma: no cover - signal path
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    live = "configured" if (os.environ.get("NEBIUS_API_KEY") or "").strip() else "not configured (demo mode only)"
    tavily = "configured" if (os.environ.get("TAVILY_API_KEY") or "").strip() else "not configured (statute snapshot only)"
    print(f"Clause Gap → http://{args.host}:{args.port}")
    print(f"  Nemotron 3.5 Super VL via Nebius Token Factory: {live}")
    print(f"  Tavily statute verification: {tavily}")
    print("  Demo scenarios: " + ", ".join(d["id"] for d in pipeline.list_demos()))
    print("  Not legal advice. Informational audit only.")
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
