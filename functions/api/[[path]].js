/**
 * Clause Gap — Cloudflare Pages Function scaffold (prepared, NOT deployed).
 *
 * The deterministic core (quote grounding, line-band location snap, evidence
 * chain, consensus, audit, calculator, notice) is Python in `clause_gap/`, so
 * it does not run inside the Workers runtime. This Function is the thin
 * forwarding adapter described in the README: it relays `/api/*` to the Python
 * origin named by `CLAUSE_GAP_API_ORIGIN` (Pages env / wrangler [vars]).
 *
 * It never holds or logs a credential — NEBIUS_API_KEY and TAVILY_API_KEY stay
 * on the Python origin — and it drops visitor Authorization / Cookie headers.
 *
 * Route: functions/api/[[path]].js  ->  /api/status, /api/demos, /api/scan,
 *                                      /api/calculate, /api/health
 */

const ALLOWED = new Set(["/api/status", "/api/demos", "/api/scan", "/api/calculate", "/api/health"]);
const DROP_REQUEST_HEADERS = new Set([
  "host",
  "connection",
  "content-length",
  "cookie",
  "authorization",
  "cf-connecting-ip",
  "cf-ray",
  "cf-visitor",
  "x-forwarded-host",
]);

function json(status, payload) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  });
}

export async function onRequest(context) {
  const { request, env } = context;
  const url = new URL(request.url);

  if (!ALLOWED.has(url.pathname)) {
    return json(404, { ok: false, error: { code: "not_found", message: `Unknown API route: ${url.pathname}` } });
  }

  const origin = String((env && env.CLAUSE_GAP_API_ORIGIN) || "").trim();
  if (!origin) {
    return json(503, {
      ok: false,
      error: {
        code: "not_configured",
        message:
          "CLAUSE_GAP_API_ORIGIN is not set. Run the Python API (clause_gap/server.py) somewhere reachable and point this Pages project at it.",
      },
    });
  }

  let target;
  try {
    target = new URL(url.pathname + url.search, origin);
  } catch (err) {
    return json(503, { ok: false, error: { code: "not_configured", message: "CLAUSE_GAP_API_ORIGIN is not a valid URL." } });
  }

  const headers = new Headers();
  for (const [key, value] of request.headers) {
    if (DROP_REQUEST_HEADERS.has(key.toLowerCase())) continue;
    headers.set(key, value);
  }
  const clientIp = request.headers.get("CF-Connecting-IP");
  if (clientIp) headers.set("X-Forwarded-For", clientIp);

  const init = { method: request.method, headers, redirect: "manual" };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = await request.arrayBuffer();
  }

  let upstream;
  try {
    upstream = await fetch(target.toString(), init);
  } catch (err) {
    return json(502, {
      ok: false,
      error: { code: "upstream_unreachable", message: "The Clause Gap API origin did not answer." },
    });
  }

  const body = await upstream.arrayBuffer();
  return new Response(body, {
    status: upstream.status,
    headers: {
      "Content-Type": upstream.headers.get("Content-Type") || "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  });
}
