# Clause Gap — Promise vs. Print

> **You clicked Agree. Here's what you actually agreed to.** · *Read the gap.*

**Clause Gap reads the checkout screen that got you to click, and the terms you actually signed — then shows where they contradict each other, which required clauses are missing, and exactly what cancelling will cost. When the evidence does not connect, it says so instead of guessing.**

Not legal advice. Informational audit only. Both bundled demo scenarios are 100% synthetic (fictional brands, people and documents).

---

## The problem

Everyone clicks “Agree”. Nobody reads the terms. The damage usually sits **between two documents**: the screen promised *“Cancel anytime, free.”* while §4.1 of the terms charges **30% of all remaining fees**. Generic “summarise this contract” tools only ever read one document, so they cannot see a gap that exists only between the promise and the print — and they say nothing at all about clauses that are **missing**.

Clause Gap attacks exactly that gap, and it does so without trusting the model with anything a deterministic check can decide.

## What you get

| | Surface | What it does |
|---|---|---|
| **D1 · hero** | **Promise vs. Print** | Left: *What Made You Click* — the checkout screenshot with boxes only where the quote's position was snapped to its own line. Right: *What You Actually Signed* — the terms text with every contradicting / flagged clause highlighted on paper. Middle: **Conflict Pair Cards**, each carrying an **evidence status** (`CONFIRMED CONFLICT` / `POSSIBLE CONFLICT`), a plain-language “why”, and the evidence-chain chips that decided it (product/plan · applies-to · conditions · location · quote grounding). Alongside: **Abstaining** cards (`UNVERIFIED — Abstaining`) and **Not issued as conflicts** decisions (`INSUFFICIENT EVIDENCE`, `NO CONFLICT FOUND`). |
| **D2 · tab** | **Missing-Clause Audit** | An 8-rule checklist for the scanned jurisdiction — **US · FTC by default** (FTC Act §5 · ROSCA §4/§5) or the **KR preset** (전자상거래법 · 약관법 · 개인정보 보호법). Each rule is one of `Present` / `Suspect` / `Missing` / `Unverified` / `Hold` (KR preset keeps `Present & Valid` / `Potentially Invalid` / `Missing` / `Unverified`). Statute cards quote the actual article text and are only marked verified when the quote is found in its source. |
| **D3 · tab** | **Exit Cost + Notice** | A Python (Decimal) calculator showing *today* vs. *mid-term* vs. *end of commitment*, an interactive month slider, and a ready-to-edit **cancellation / withdrawal notice** that cites only verified clause and statute quotes. The English notice branches on jurisdiction: a US scan cites only ROSCA §4 / FTC Act §5 — never Korean articles. |

D2 and D3 sit in a tidy tab bar **below** the D1 hero.

Two **1-Click Demo** scenarios ship with the repo:

- **CloudNote (EN)** — fictional note-taking app, **US · FTC preset**. Checkout: *“Cancel anytime, free.”* · *“14-day money-back guarantee”* · *“7-day free trial”* · *“$4.99 / month”*. Terms (v2.4, **6-page layout — §4.1 sits on page 4** to match the hook *“Page four says you’ll pay 30%.”*): 12-month commitment, **30% early-termination fee**, refunds only within 7 days, blanket liability disclaimer, Delaware exclusive jurisdiction, a §11 plan-specific clause about another plan (*CloudNote Business*), and a footnote too blurry to scan. D2 runs the US preset: 4 Present · 1 Suspect · 1 Missing · 2 Hold.
- **Haru Note (KR)** — fictional Korean app (하루노트), **KR preset**. Checkout: *“언제든 무료로 해지할 수 있어요”* · *“첫 달 0원”* · *“3일 무료 체험 후 자동 결제”*. Terms: 12개월 약정, **잔여 요금 30% 위약금**, 자동 갱신, 책임의 제한, 전속 관할. The recorded extraction deliberately includes one **hallucinated privacy clause** whose wording is reversed — the grounding verifier drops it and the privacy rule stays `Unverified`.

### Jurisdiction presets — US (default) · KR

`clause_gap/rules_book.json` and `clause_gap/statutes_snapshot.json` are split **by jurisdiction** (`jurisdictions.US` is the default, `jurisdictions.KR` is the preset). The demo carries its own `jurisdiction` field (`cloudnote_en` → `US`, `harunote_kr` → `KR`); a live scan without `jurisdiction` uses `US` for an `en` locale and `KR` for a `ko` locale.

**US preset — only rules in force (as of 2026-12-31):**

- **FTC Act §5** — 15 U.S.C. §45(a)(1) — unfair or deceptive acts or practices.
- **ROSCA §4** — 15 U.S.C. §8403 — negative option marketing on the Internet (disclosure prong (1), express informed consent (2), simple mechanisms to stop recurring charges (3)); **ROSCA §5** — 15 U.S.C. §8404 — enforcement as an FTC rule violation.
- The US snapshot holds all 8 verified entries from `real-eval/verified-statutes.json` and carries three explicit **law-status badges** rendered at the top of D2:
  - `16 CFR Part 425 restored (2026-02-12) — prenotification plans only`
  - `2024 Click-to-Cancel rule: VACATED (8th Cir. 2025-07-08)`
  - `ANPRM 91 FR 12318 (no final rule yet)`

**Hard rules baked into the preset and tested:** the vacated 2024 Click-to-Cancel rule is **never** attached to a rule as a duty and never shown as current law; 16 CFR Part 425 is labelled *prenotification plans only*; no clause is called “illegal” — cards say *related rule* / *review needed*.

US rules: `US_CANCELLATION_MECHANISM` (Missing — ROSCA §4(3)) · `US_AUTO_RENEWAL_DISCLOSURE` (Present) · `US_LIABILITY_TERMINATION` (Suspect — FTC Act §5) · `US_EARLY_TERMINATION_FEE_DISCLOSURE` (Present) · `US_REFUND_POLICY` (Present) · `US_BUSINESS_IDENTITY` (Present) · `US_PRECHARGE_REMINDER` (Hold — no federal rule in force; state law not checked) · `US_STATE_AUTO_RENEWAL` (Hold — state law not checked). A US `cloudnote_en` API response contains **zero Hangul / zero Korean statute text** (asserted in tests).

### Evidence status — four states, no confidence scores

The model is never asked “how confident are you?”. It proposes a pair; **code** decides:

| Status | Meaning |
|---|---|
| `CONFIRMED CONFLICT` | product/plan identity ✔ · applies-to ✔ · conditions ✔ (effective date known, no carve-out stated) · quote grounding ✔ · location ✔ |
| `POSSIBLE CONFLICT` | connected, but an exception, an applicability field or a location could not be verified |
| `NO CONFLICT FOUND` | the pair is compatible, or no clause addresses the claim (handed to D2) |
| `INSUFFICIENT EVIDENCE` | product / plan / version cannot be identified, or the two sides belong to different plans → **no conflict card is issued** |

**Principle (R2 team agreement):** *“Rather than confidently showing a wrong contradiction, say that it cannot be confirmed.”*

What the **cloudnote_en** demo walks through, in one run:

- `M1` C1 ↔ §4.1 → **CONFIRMED CONFLICT**
- `M2` C4 ↔ §5.2 → **POSSIBLE CONFLICT** — the model's box was off its own text line, so the box is hidden and the card shows a **`Location unverified`** chip
- `M3` C2 ↔ §3 → **POSSIBLE CONFLICT** — the clause states an exception
- `M4` C3 ↔ §12 → **rejected** by the grounding verifier (hallucinated quote, clause `K12`)
- `M5` C3 ↔ §2.1 → **NO CONFLICT FOUND** (compatible)
- `M6` C1 ↔ §11 → **INSUFFICIENT EVIDENCE** — a real quote, but §11 is about *CloudNote Business*, not the Pro plan on the screen
- `K13` §11 † footnote → **UNVERIFIED — Abstaining** — three recorded independent reads each guessed a different verb for the illegible word (1/3 agreement), so the quote is not used as evidence

### Three independent reads — agree, or abstain

`clause_gap/consensus.py`. A quote counts as confirmed evidence only when **three independent model reads** of the same page agree on it (normalised, character for character). Any disagreement or missing item → `UNVERIFIED — Abstaining`, with the variants listed (`1/3`, `2/3`, …). Nothing abstained is ever shown as a finding or used as grounding.

- **Live mode:** send `"triple_read": true` on `POST /api/scan` (or tick *Triple independent read* in the UI). The server makes 3 screen reads + 3 terms reads + 1 pair pass = 7 model calls; quotes that do not reach 3/3 agreement are excluded and listed under `report.consensus.abstained`.
- **Demo mode:** the recorded `triple_read` block in `demo_data/cloudnote_en.json` replays the blurry-footnote disagreement through the same `consensus.reconcile` code.

### Location snap — the model's box is a hint, never evidence

`clause_gap/verifier.py` → `locate_quote_lines` / `line_band` / `snap_box_to_lines`. Code locates each quote in the page text by line, derives the line band on the 0..1000 page grid, and only keeps a box that agrees with that band (vertical centre inside the band or ≥ 50% box coverage). The box is then clamped to the band. On failure — out of bounds, off its line, quote not located — the box is **hidden** and the card shows a **`Location unverified`** chip instead of drawing a wrong box. On the screen panel, hidden boxes are listed under the screenshot.

## How it uses Nebius Token Factory and NVIDIA Nemotron 3.5 Super VL

| | |
|---|---|
| **Hosting provider** | Nebius Token Factory (direct call — no third-party router) |
| **Model** | NVIDIA Nemotron 3.5 Super VL 120B A12B (multimodal vision) |
| **Model ID** | `nvidia/Nemotron-3.5-Super-VL` |
| **Endpoint** | `POST https://api.tokenfactory.nebius.com/v1/chat/completions` (OpenAI-compatible) |
| **Credential** | `NEBIUS_API_KEY` environment variable only — never in code, logs or responses |

**What the model does** (`clause_gap/adapters.py`):

1. **Read the screen** — vision input (base64 `image_url` data URLs) plus optional OCR/text → `screen_text` (verbatim transcript) + `claims[]`: `{id, text, box[0..1000], topic, product_name, plan_name, price, applies_to}`. The prompt demands verbatim text and copies the connection fields from words actually printed on the screen (empty when absent); `box` is omitted when no image was given; 1–6 claims.
2. **Read the terms** — page images and/or text → `effective_date` + `transcript` (verbatim, `[PAGE n]` separated) + `clauses[]`: `{id, ref, page, quote, box?, topic, applies_to, exceptions[], effective_date}`, up to 30 clauses. The prompt demands an **exact substring** of the transcript for every `quote`, and requires the `applies_to` / `exceptions` keys (never omitted; `[]` only when the clause states no carve-out).
3. **Propose pairs** — text-only pass over `claims × clauses` → `mismatches[]`: `{claim, clause, kind (contradiction | misleading_omission | compatible), why}`. **No severity / confidence** — the evidence check decides the status later.

**What code decides instead** (the model is never trusted with these):

- `clause_gap/verifier.py` — **Grounding verifier**. Every quote is normalised (NFC, quote/dash folding, whitespace collapse, case fold) and must occur in the source text; ellipsis-joined quotes must appear as ordered fragments; boxes must be sane `[x0,y0,x1,y1]` regions on a 0..1000 page **and** agree with the text-derived line band (see *Location snap*). Any quote failure → the clause/pair is demoted to **Unverified** and never shown as a finding.
- `clause_gap/evidence.py` — **Evidence chain → four-state status.** Product/plan identity (`claim.product_name` ↔ `clause.applies_to`), applies-to match, conditions (effective date known, exceptions state), and location — pure string/date checks. Connection failure → `INSUFFICIENT EVIDENCE`; soft gaps → `POSSIBLE CONFLICT`; everything ✔ → `CONFIRMED CONFLICT`; `compatible` → `NO CONFLICT FOUND`.
- `clause_gap/consensus.py` — **Three-read consensus** (`UNVERIFIED — Abstaining`).
- `clause_gap/audit.py` — **Four-state rulebook** (`clause_gap/rules_book.json`, split by jurisdiction: US default / KR preset). Matching, risk detection and status assignment are code. Statute text comes from `clause_gap/statutes_snapshot.json` — US: verified federal statutes/eCFR/FR text (law.cornell.edu · ecfr.gov · federalregister.gov, checked 2026-12-31); KR: law.go.kr excerpts retrieved 2026-12-31 — and is verified with the same substring check; in live mode **Tavily** (`POST https://api.tavily.com/search`, `TAVILY_API_KEY`) re-confirms each quote against fresh search results, with `include_domains` restricted to that jurisdiction's official-source whitelist (US: ftc.gov · ecfr.gov · uscode.house.gov · law.cornell.edu · federalregister.gov · ca8.uscourts.gov / KR: law.go.kr · moleg.go.kr · ftc.go.kr · kca.go.kr), exposed as `audit.live_search_domains`. A failed search never turns a bad quote into a good one.
- `clause_gap/bench_runner.py` — **FinePrint Lens benchmark scaffold**. One command reads the 5 synthetic contracts + 81-trap `samples/ground-truth.json`, asks the model for `predictions.json` in the `samples/score.py` schema, validates every finding (clause ref, risk level, evidence quote substring), writes the predictions file and hands it to `samples/score.py`. `--dry-run` needs no API key and no network: a deterministic stub transport proves the whole plumbing and self-checks the dataset (5 files, 81 traps, all 81 quotes grounded, score.py runs).
- `clause_gap/calculator.py` — **Cancellation loss calculator**. Decimal arithmetic with half-up rounding; the basis penalty clause id must belong to the grounded clause set or the calculator refuses to price it.
- `clause_gap/notice.py` — deterministic notice template that only cites grounded quotes from conflict cards. EN notice branches on jurisdiction: US → ROSCA §4 / FTC Act §5 only; KR → Korean statutes.

> **Demo mode vs live mode.** Demo runs replay a *recorded* extraction (stored in `demo_data/*.json`) through the **same** deterministic verifier, evidence chain, consensus, audit, calculator and notice builder — no API key needed, no network call, and clearly labelled “Recorded demo run · synthetic documents”. The live demo run includes a recorded triple-read abstention (cloudnote_en). Live mode calls Nebius Token Factory and (optionally) Tavily; the request/response path — including `triple_read` — is covered by tests with an injected fake transport, but it has **not** been exercised against the real endpoints in this environment (no key was configured).

## Architecture

```
browser (public/index.html + app.js + styles.css — vanilla JS, no CDN)
   │  POST /api/scan {demo_id}  or  {mode:"live", triple_read?, screen:{text,images[]}, terms:{...}, contract}
   ▼
clause_gap/api.py        transport-agnostic handler: handle(method, path, query, headers, body, env) → {status, headers, body}
   │                     ← server.py is a thin stdlib http.server adapter
   │                     ← functions/api/[[path]].js is a Cloudflare Pages Function forwarding adapter (scaffold only)
   ▼
clause_gap/pipeline.py   run_demo_scan / run_live_scan → one deterministic tail
   ├─ adapters.py        NebiusClient (Nemotron 3.5 Super VL) · TavilyClient · prompt builders · triple_read
   ├─ verifier.py        quote substring / ellipsis fragments / box bounds / line-band location snap
   ├─ consensus.py       3-read agreement or UNVERIFIED — Abstaining
   ├─ evidence.py        evidence chain → CONFIRMED / POSSIBLE / NO CONFLICT FOUND / INSUFFICIENT EVIDENCE
   ├─ audit.py           8-rule four-state checklist + statute resolution (snapshot or Tavily)
   ├─ calculator.py      Decimal exit-cost scenarios + month curve (compute_at)
   └─ notice.py          cancellation / withdrawal notice draft (EN / KO)
```

- **Stateless.** Uploads are processed in memory for one request and discarded; nothing is written to disk. Uploaded files are never persisted.
- **Cloudflare Pages Functions–ready boundary.** Everything host-specific lives outside the core: `clause_gap/api.py` takes a plain request dict and an `env` mapping (`NEBIUS_API_KEY`, `TAVILY_API_KEY`, optional `CLAUSE_GAP_PUBLIC_DIR`, `CLAUSE_GAP_DEMO_DIR`) and returns `{status, headers, body}`. The prepared (not deployed) Pages Function in `functions/api/[[path]].js` forwards `/api/*` to the Python origin named by `CLAUSE_GAP_API_ORIGIN`; `wrangler.toml.example` shows the configuration with a placeholder `.invalid` origin. No account was connected and nothing was deployed.
- **Security hygiene.** Keys only from env; error messages never echo keys or request headers; JSON-only API; static files are path-traversal guarded; `/api/scan` is rate-limited per IP (default 30/min, `CLAUSE_GAP_RATE_LIMIT=0` disables); all UI text is rendered with `textContent` (no model text is injected as HTML). No real personal data anywhere in code, samples or docs.

### Repository layout

```
clause-gap/
├── LICENSE                     MIT (Copyright (c) 2026 logeu5)
├── README.md
├── .env.example                NEBIUS_API_KEY= · TAVILY_API_KEY=
├── .gitignore                  blocks .env, keys, caches, .dev.vars, wrangler.toml
├── server.py                   stdlib HTTP server + .env loader (local host adapter)
├── wrangler.toml.example       Cloudflare Pages config example (placeholder origin, nothing deployed)
├── functions/
│   └── api/[[path]].js         Cloudflare Pages Function forwarding scaffold → CLAUSE_GAP_API_ORIGIN
├── clause_gap/
│   ├── api.py                  transport-agnostic handler (/api/* + static)
│   ├── pipeline.py             demo + live scan orchestration, report assembly
│   ├── adapters.py             Nebius Token Factory + Tavily clients, prompts, triple_read
│   ├── verifier.py             deterministic grounding verifier + line-band location snap
│   ├── consensus.py            3-read consensus → confirmed or UNVERIFIED — Abstaining
│   ├── evidence.py             evidence chain → four-state evidence status
│   ├── calculator.py           Decimal loss calculator
│   ├── audit.py                four-state checklist engine (US / KR jurisdiction presets)
│   ├── bench_runner.py         FinePrint Lens benchmark scaffold (--dry-run self-check)
│   ├── notice.py               notice drafter (EN-US / EN-KR / KO branches)
│   ├── rules_book.json         8-rule checklists per jurisdiction (US default · KR preset)
│   └── statutes_snapshot.json  verified statute excerpts per jurisdiction (US FTC/ROSCA · KR law.go.kr)
├── demo_data/
│   ├── cloudnote_en.json       synthetic EN/US scenario (6-page terms, §4.1 on page 4) + recorded extraction + triple_read + contract
│   ├── cloudnote_en_screen.svg synthetic checkout screenshot (1000×1250)
│   ├── harunote_kr.json        synthetic KR scenario + recorded extraction + contract
│   └── harunote_kr_screen.svg  synthetic checkout screenshot (1000×1250)
├── public/
│   ├── index.html
│   ├── styles.css
│   └── app.js
└── tests/
    └── test_core.py            102 unittest cases
```

## Benchmark scaffold — FinePrint Lens 5 samples · 81 traps

`samples/` ships 5 synthetic contracts (EN 3 · KO 2) and 81 ground-truth traps (`ground-truth.json`) with the mechanical scorer `samples/score.py`. `clause_gap/bench_runner.py` is the runner scaffold that connects the scanner to it:

```bash
cd clause-gap
# 1) no key, no network — self-check the plumbing end to end
python3 -m clause_gap.bench_runner --dry-run --out /tmp/bench-preds.json

# 2) once NEBIUS_API_KEY is available — one command: predictions → score.py → report
NEBIUS_API_KEY=... python3 -m clause_gap.bench_runner --score --out ../samples/bench-predictions.json
```

What it does: loads every sample file listed in `ground-truth.json`, builds a prompt per document (footnotes, pre-checked checkboxes, exhibits, special terms included; 36-category vocabulary supplied), calls `nvidia/Nemotron-3.5-Super-VL` via Nebius Token Factory, validates each returned finding (`clause_ref` present, `risk_level` ∈ high/medium/low, category in vocabulary, `evidence_quote` must be a substring of the source document — an ungrounded quote is blanked, never kept), writes one `predictions.json` in the `samples/score.py` schema, and with `--score` runs `score.py` and keeps the JSON report. `--dry-run` uses a deterministic stub transport (not ground truth) and asserts: 5 files complete · 81 traps · all 81 ground-truth quotes grounded in their samples · `score.py` runs on the stub predictions. RAI (redline) and citation liveness/grounding are scored separately per `eval-rubric.md` §6.

## Run locally

Requirements: **Python 3.10+** (standard library only — nothing to `pip install`).

```bash
cd clause-gap
python3 server.py                  # → http://127.0.0.1:8787
```

Open the URL, press **“1-Click Demo · CloudNote (EN)”** or **“1-Click Demo · Haru Note (KR)”**. Everything works with no keys.

For live mode, create `.env` from `.env.example` (never commit it):

```bash
cp .env.example .env
# NEBIUS_API_KEY=...   # Nebius Token Factory, model nvidia/Nemotron-3.5-Super-VL
# TAVILY_API_KEY=...   # optional — live statute re-verification
python3 server.py
```

Optional environment: `HOST` (default `127.0.0.1`), `PORT` (default `8787`), `CLAUSE_GAP_RATE_LIMIT` (requests/min per IP, default `30`, `0` = off).

### API

| Method | Path | Body / notes |
|---|---|---|
| `GET` | `/api/status` | model id/provider, `live.configured`, `live.tavily`, demo list, `jurisdictions` (US default · KR preset). Never echoes keys. |
| `GET` | `/api/demos` | demo scenario summaries |
| `POST` | `/api/scan` | `{"demo_id":"cloudnote_en","as_of":"2027-03-01"}` **or** `{"mode":"live","triple_read":false,"jurisdiction":"US|KR","screen":{"text","images":["data:image/png;base64,…"]},"terms":{…},"contract":{…},"locale":"en"}` → `{ok, report}`. Demos carry their own jurisdiction (cloudnote_en → US, harunote_kr → KR); live scans default to US for `en` and KR for `ko`. |
| `POST` | `/api/calculate` | `{"demo_id":"harunote_kr","month":3}` or `{"contract":{…},"month":3}` → deterministic `compute_at` result |
| `GET` | `/`, `/styles.css`, `/app.js`, `/demo/<file>.svg` | static UI + synthetic screenshots |

Quick check:

```bash
curl -s http://127.0.0.1:8787/api/status | python3 -m json.tool
curl -s -X POST http://127.0.0.1:8787/api/scan -H 'Content-Type: application/json' \
     -d '{"demo_id":"cloudnote_en","as_of":"2027-03-01"}' | python3 -m json.tool | head -40
curl -s -X POST http://127.0.0.1:8787/api/calculate -H 'Content-Type: application/json' \
     -d '{"demo_id":"harunote_kr","month":3}'
```

### Report shape (abridged)

```jsonc
{
  "scan_id": "cg-…", "mode": "demo", "recorded": true, "demo_id": "cloudnote_en",
  "service": {"name": "CloudNote Pro", …},
  "model": {"id": "nvidia/Nemotron-3.5-Super-VL", "provider": "Nebius Token Factory", "endpoint": "…"},
  "telemetry": {"calls": 0, "usage_reported_calls": 0, "latency_ms": 0, "prompt_tokens": 0, "completion_tokens": 0,
                "estimated_cost_usd": 0.0, "model": "nvidia/Nemotron-3.5-Super-VL", "pricing_per_1m_usd": {"input": 0.3, "output": 0.9}, "source": "…"},
  "evidence_statuses": ["CONFIRMED_CONFLICT","POSSIBLE_CONFLICT","NO_CONFLICT_FOUND","INSUFFICIENT_EVIDENCE"],
  "claims":  [{"id":"C1","text":"Cancel anytime, free.","box":[148,508.8,640,552.0],
               "connection":{"product_name":"CloudNote Pro","plan_name":"Pro plan","price":"$4.99 / month","applies_to":"New CloudNote Pro subscribers"},
               "verification":{"verified":true,"location_verified":true,"location_chip":null,…}}],
  "clauses": [{"id":"K4","ref":"§4.1","page":4,"quote":"If you cancel before …",
               "connection":{"applies_to":"CloudNote Pro subscribers on the 12-month commitment","exceptions":[],"effective_date":"2027-01-01"},
               "verification":{"verified":true,"location_verified":true,…}}],
  "findings":[{"id":"M1","claim":"C1","clause":"K4","kind":"contradiction",
               "evidence_status":"CONFIRMED_CONFLICT","evidence_label":"CONFIRMED CONFLICT","downgrades":[],
               "evidence_chain":{"product_plan":{"ok":true,…},"applicability":{"ok":true,…},
                                 "conditions":{"ok":true,"effective_date":"2027-01-01","exceptions_state":"none","exceptions":[]},
                                 "location":{"ok":true,"claim_location_verified":true,"clause_location_verified":true}},
               "claim_quote":"Cancel anytime, free.","clause_quote":"If you cancel before …",
               "verification":{"verified":true,"clause_quote_ok":true,"claim_quote_ok":true,…}},
              {"id":"M2", "evidence_status":"POSSIBLE_CONFLICT","downgrades":["claim_location_unverified"],
               "claim_box":null,"claim_location_verified":false,"claim_location_chip":"Location unverified", …}],
  "insufficient_evidence":[{"id":"M6","status":"INSUFFICIENT_EVIDENCE","label":"INSUFFICIENT EVIDENCE",
                            "reasons":["product_plan_mismatch","applies_to_mismatch"], …}],
  "no_conflict":[{"id":"M5","status":"NO_CONFLICT_FOUND","label":"NO CONFLICT FOUND","reasons":["compatible"], …}],
  "consensus":{"enabled":true,"reads":3,"threshold":3,"agreed":{"claims":0,"clauses":0},
               "abstained":[{"id":"K13","label":"UNVERIFIED — Abstaining","agreement":"1/3","reason":"reads_disagree",
                             "variants":[{"quote":"…","count":1},…]}]},
  "rejected":[{"id":"M4","clause":"K12","reason":"clause_not_found", …}],
  "dropped_clauses":[{"id":"K12","reason":"not_found", …}],
  "location_unverified":[{"id":"C4","kind":"claim","reason":"box_off_line","chip":"Location unverified"}],
  "audit": {"jurisdiction":"US","jurisdiction_label":"US · FTC","law_status_badges":[{"id":"CFR425_RESTORED","text":"16 CFR Part 425 restored (2026-02-12) — prenotification plans only"},{"id":"CTC_2024_VACATED","text":"2024 Click-to-Cancel rule: VACATED (8th Cir. 2025-07-08)"},{"id":"ANPRM_2026","text":"ANPRM 91 FR 12318 (no final rule yet)"}], "live_search_domains":["ftc.gov","ecfr.gov","uscode.house.gov","law.cornell.edu","federalregister.gov","ca8.uscourts.gov"], "live_search_enabled":false, "summary":{"present_valid":4,"potentially_invalid":1,"missing":1,"unverified":0,"hold":2}, "rules":[…]},
  "exit_cost": {"as_of":"2027-03-01","today":{"penalty":0,…},"mid_term":{"month":3,"penalty":13.47,…},"at_end":{…},"curve":[…]},
  "notice": {"locale":"en","jurisdiction":"US","subject":"Cancellation and refund request — CloudNote Pro","deadline":"2027-03-15","body":"…"},
  "stats": {"claims":4,"claims_verified":4,"clauses":13,"clauses_verified":12,
            "findings":3,"confirmed_conflicts":1,"possible_conflicts":2,
            "insufficient_evidence":1,"no_conflict":1,"abstained":1,"rejected":1,"dropped_clauses":1,"grounding_rate":0.9412}
}
```

## Tests

```bash
python3 -m unittest discover -s tests -v     # 102 tests
```

Coverage highlights (`tests/test_core.py`):

- **Jurisdiction presets** — default is US, KR is a preset; 8 US rules with the demo’s 4 Present · 1 Suspect · 1 Missing · 2 Hold summary; required law-status badges exactly; the vacated 2024 Click-to-Cancel rule is never attached as a duty; US snapshot is the 8 verified entries; US rules cite only US entries and KR rules only KR entries; EN API response has zero Hangul / zero Korean statute text; KR API response keeps Korean statutes.
- **Page four** — `cloudnote_en` terms are 6 pages, §4.1 is on page 4 only, every verified clause quote is printed on the page its `page` says, every clause box snaps to that page’s line band, and finding M1 reports `clause_page: 4` (matching the hook line *“Page four says you’ll pay 30%.”*).
- **Notice by jurisdiction** — US notice cites ROSCA §4 (15 U.S.C. §8403) and FTC Act §5, never Korean law; KR notice still cites 전자상거래법 / 약관법.
- **Benchmark runner** — `--dry-run` end to end (5 samples, 81 traps, 81/81 quotes grounded, predictions written, `score.py` report generated), CLI entry point, live mode without key → clear error, live mode with fake transport (5 calls, ungrounded quote blanked, non-https citation dropped), response parser validation, dataset self-check.
- **Grounding verifier** — exact substring, whitespace/case normalisation, typographic folding, wrapping-quote stripping, altered quote rejection, hallucinated reversed-meaning Korean paraphrase rejection, ellipsis fragment ordering, short-quote rules for clauses vs. short UI labels, box bounds/too-small/non-numeric.
- **Location snap** — line lookup, line band, box inside band kept & clamped, box off its line hidden (`Location unverified`), out-of-bounds box rejected, quote not located, missing box.
- **Consensus** — 3 identical reads confirm (3/3), 2-of-3 disagreement abstains (`UNVERIFIED — Abstaining`, variants counted), missing item in one read abstains, fewer reads than threshold, claim reads use the `text` key.
- **Evidence chain** — all checks pass → CONFIRMED; missing `exceptions` key → POSSIBLE; clause with exceptions → POSSIBLE; location unverified → POSSIBLE; missing product → INSUFFICIENT; different plan → INSUFFICIENT; missing/invalid effective date → INSUFFICIENT; doc-level effective date; compatible → NO CONFLICT FOUND; refs/audience matchers.
- **Calculator** — KRW & USD scenarios (half-up cents), withdrawal-window boundary (day 7 vs day 8), month-0 actual elapsed vs month×30, curve monotonicity after the window, invalid specs, ungrounded basis clause refusal, bad `as_of`.
- **Audit** — four-state summaries for both demos, every statute quote verified against its snapshot, tampered snapshot fails, missing snapshot → unverified, Tavily confirm / non-confirm / network failure paths, handcrafted clauses, Tavily `include_domains` restricted to the jurisdiction's official domains, `audit.live_search_domains` exposed.
- **Adapters** — request shape (endpoint, model id `nvidia/Nemotron-3.5-Super-VL`, auth header), error never leaks the key, fenced-JSON parsing, data-URL validation, three extraction helpers (incl. `effective_date`), Tavily payload (incl. `include_domains`), measured telemetry (`calls`, `latency_ms`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd` at $0.30 / $0.90 per 1M).
- **Pipeline** — full EN & KR reports with evidence statuses, consensus abstention, insufficient/no-conflict lists, every grounded quote is a literal substring of its source, notice cites only verified grounds, tampered extraction is demoted (pair rejected, bad box → location unverified, rule → `Unverified`), live scan end-to-end with a fake transport, live `triple_read` (7 calls, 2/3 disagreement abstains), upstream errors → 502, live without key → 503.
- **API handler** — `/api/status` (and key non-echo), demo scans carry evidence/consensus fields, telemetry, error codes (404/400/405/503), `/api/calculate`, static files, path-traversal attempts, rate limiting, v2 brand copy and containers, security headers (CSP · X-Frame-Options · nosniff · Referrer-Policy), version, Cloudflare scaffold files present (not deployed), no personal data or key-like values anywhere in the project (tests/ and .pyc included).

## Honest limits

- **Not legal advice.** “Potentially Invalid” is a review flag grounded in the quoted statute text — not a court ruling. **US (default):** the rulebook cites only federal rules in force as of 2026-12-31 — FTC Act §5 (15 U.S.C. §45(a)(1)), ROSCA §4/§5 (15 U.S.C. §§8403–8404). The 2024 Click-to-Cancel rule was vacated (8th Cir. 2025-07-08) and is labelled VACATED; 16 CFR Part 425 (restored 2026-02-12) covers prenotification plans only; the FTC has an ANPRM (91 FR 12318) with no final rule yet; US state law (e.g. automatic-renewal statutes) is not checked. **KR preset:** 전자상거래법 · 약관법 · 개인정보 보호법.
- **Synthetic documents only** in the demo: *CloudNote Labs Inc.*, *하루노트 주식회사*, the people and addresses (`.example`, `000-00-00000`) are fictional. Statutory text is real and was retrieved on 2026-12-31 from law.go.kr (KR) and law.cornell.edu · ecfr.gov · federalregister.gov · the 8th Circuit slip opinion (US); it is a snapshot — law changes.
- **Live OCR accuracy is unmeasured here.** No Nebius key was configured in the build environment, so live inference was verified only through injected-transport tests. Each live report now carries measured `telemetry` (wall-clock `latency_ms`, `usage` prompt/completion tokens, `estimated_cost_usd` at $0.30 / $0.90 per 1M); a demo run reports `0 calls · $0.00`. Real numbers, bounding-box quality and Korean scan accuracy still await a smoke test with a real key.
- **Transcript grounding on image-only live scans.** When you supply the screen/terms text yourself, every quote is checked against *your* text. When you upload only images, the same model that reads the images also returns a verbatim transcript of what it read (`screen_text` / `transcript`, prompted explicitly), and quotes are substring-checked against that transcript plus line-band location checks. That catches invented quotes and bad boxes, but it cannot catch a misreading shared by the quote and the transcript — supply a text layer when you need independent grounding, or turn on `triple_read`.
- **The evidence chain can only demote, never invent.** If the model never proposes a pair, the gap shows up as an audit state (D2), not a card. `compatible` pairs are listed as `NO CONFLICT FOUND`, never as problems.
- **What `INSUFFICIENT EVIDENCE` costs.** Missing connection fields (product name, applies-to, effective date, exceptions key) push a pair out of `CONFIRMED CONFLICT` on purpose. Live prompts request those fields, but a scan whose terms print no effective date or plan name will land in `POSSIBLE`/`INSUFFICIENT` — that is the fail-closed design, not a bug.
- **Snapshot vs. live statutes.** Without `TAVILY_API_KEY` the audit verifies against the bundled snapshot for the scan's jurisdiction (US: official US sources; KR: law.go.kr) and the D2 panel says `snapshot-verified (no live query)`. With Tavily, each quote is re-checked against live search results whose `include_domains` is the jurisdiction whitelist (`audit.live_search_domains`); if the live result does not contain the quote, the card keeps its snapshot verification but shows `live_search.confirmed: false`.
- **Cloudflare Pages Function is a scaffold.** Not deployed, no account connected. It forwards `/api/*` to a Python origin because the deterministic core is Python; it does not run the pipeline inside Workers.

## License

[MIT](./LICENSE) © 2026 logeu5
