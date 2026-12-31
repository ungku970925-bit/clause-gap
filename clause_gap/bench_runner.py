"""FinePrint Lens benchmark runner scaffold (clause_gap/bench_runner.py).

Connects the Clause Gap reading pipeline to the 5 synthetic contract samples
and the 81-trap ground truth shipped in ``../samples/``:

* reads every sample document listed in ``samples/ground-truth.json``;
* asks the vision-language model (NVIDIA Nemotron 3.5 Super VL on Nebius Token
  Factory) for the risky clauses in the ``predictions.json`` schema that
  ``samples/score.py`` consumes;
* validates every returned finding (clause ref present, risk level in
  high/medium/low, evidence quote actually occurs in the source document);
* writes one ``predictions.json`` and, with ``--score``, hands it to
  ``samples/score.py`` and keeps the JSON report.

No network call happens in ``--dry-run`` mode: a deterministic stub transport
answers each sample with a schema-valid response so the whole plumbing —
dataset load, prompt build, response parsing, prediction write and the
``score.py`` hand-off — is verified without an API key. Once a live key is
available, one command replaces the stub::

    NEBIUS_API_KEY=... python3 -m clause_gap.bench_runner --score

CLI::

    python3 -m clause_gap.bench_runner --dry-run
    python3 -m clause_gap.bench_runner --samples-dir ../samples --out preds.json --score
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:  # package import
    from . import adapters
    from .verifier import normalize
except ImportError:  # direct script execution: python3 clause_gap/bench_runner.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from clause_gap import adapters
    from clause_gap.verifier import normalize

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLES_DIR = PROJECT_DIR.parent / "samples"
BENCH_PROMPT_VERSION = "fineprint-bench-v1"
ALLOWED_LEVELS = ("high", "medium", "low")

BENCH_SYSTEM_PROMPT = (
    "You are a contract-risk reviewer for the signer who is the weaker party "
    "(contractor, tenant, consumer, or worker). Read the whole document — including footnotes, "
    "pre-checked checkboxes (☑), exhibits and special terms (특약). "
    "List EVERY clause in the document that is unfair, risky or deceptive to that signer. "
    "Do NOT flag ordinary, balanced or standard clauses. "
    "Return ONLY valid JSON with this exact shape: "
    '{"findings":[{"clause_ref":"...","evidence_quote":"...","risk_level":"high|medium|low",'
    '"category":"...","title":"...","why_risky":"...","suggested_redline":"...",'
    '"verification_query":"...","citations":[{"url":"...","title":"...","quote":"..."}]}]}. '
    "Rules: `clause_ref` exactly as printed in the document (e.g. '§4.1', '제5조 ①', '특약 3호', "
    "'Footnote 1 (to §3.2)'); `evidence_quote` copied character for character from the document "
    "(no markdown emphasis, no footnote markers); `risk_level` is high, medium or low; "
    "`category` must be one of the allowed category keys; `title` and `why_risky` written in the "
    "document's language; `suggested_redline` is a drop-in replacement clause in the document's "
    "language; `citations` only to official legal sources you are sure exist (law.go.kr, "
    "leginfo.legislature.ca.gov, oregonlegislature.gov, law.cornell.edu, ecfr.gov) — use [] when "
    "unsure and never invent a URL (the liveness/grounding check runs separately). "
    "Do not output clause ids or confidence scores. If the document has no risky clause, return "
    '{"findings":[]}.'
)

_MD_RE = re.compile(r"[*_`#]+")
_NOTE_RE = re.compile(r"[\u00b9\u00b2\u00b3\u2070-\u2079]+")
# circled / parenthesised paragraph ordinals used by Korean statutes (① ② …)
_ORD_RE = re.compile(r"[\u2460-\u2473\u3251-\u325f\u32b1-\u32bf]")


class BenchError(RuntimeError):
    """Dataset / configuration / scoring error for the benchmark runner."""


# ---------------------------------------------------------------------------
# Dataset helpers
# ---------------------------------------------------------------------------


def resolve_samples_dir(samples_dir=None) -> Path:
    candidates: list[Path] = []
    if samples_dir:
        candidates.append(Path(samples_dir))
    env_dir = os.environ.get("CLAUSE_GAP_SAMPLES_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(DEFAULT_SAMPLES_DIR)
    candidates.append(Path.cwd() / "samples")
    for cand in candidates:
        try:
            if (cand / "ground-truth.json").is_file():
                return cand.resolve()
        except OSError:
            continue
    looked = ", ".join(str(c) for c in candidates)
    raise BenchError(
        f"samples dataset not found — looked for ground-truth.json in: {looked}. "
        "Pass --samples-dir <path to the samples directory containing ground-truth.json>."
    )


def load_ground_truth(samples_dir: Path, ground_truth: Path | str | None = None) -> dict:
    path = Path(ground_truth) if ground_truth else samples_dir / "ground-truth.json"
    if not path.is_file():
        raise BenchError(f"ground-truth.json not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_samples(samples_dir: Path, gt: dict) -> list[dict]:
    samples = []
    for meta in gt.get("samples", []):
        file_name = meta.get("file")
        if not file_name:
            continue
        path = samples_dir / file_name
        if not path.is_file():
            raise BenchError(f"sample file listed in ground truth is missing: {path}")
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            raise BenchError(f"sample file is empty: {path}")
        samples.append(
            {
                "id": meta.get("id"),
                "file": file_name,
                "language": meta.get("language") or "en",
                "jurisdiction": meta.get("jurisdiction") or "",
                "text": text,
            }
        )
    if not samples:
        raise BenchError("ground truth lists no samples")
    return samples


def _plain_md(text: str) -> str:
    """Strip markdown emphasis / heading marks, footnote superscripts and ①-style ordinals."""
    return _ORD_RE.sub("", _NOTE_RE.sub("", _MD_RE.sub("", text or "")))


def quote_is_grounded(quote: str, source_text: str) -> bool:
    q = normalize(_plain_md(quote))
    if not q:
        return False
    return q in normalize(_plain_md(source_text))


# ---------------------------------------------------------------------------
# Prompting + parsing
# ---------------------------------------------------------------------------


def build_messages(sample: dict, categories: dict) -> list[dict]:
    category_keys = ", ".join(sorted(categories.keys()))
    system = BENCH_SYSTEM_PROMPT + f"\nAllowed category keys ({len(categories)}): {category_keys}"
    user = (
        f"Sample file: {sample['file']}\n"
        f"Language: {sample.get('language') or 'en'}\n\n"
        "=== DOCUMENT START ===\n"
        f"{sample['text']}\n"
        "=== DOCUMENT END ==="
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def parse_predictions(raw_text: str, sample_file: str, source_text: str, categories: dict) -> dict:
    """Parse one model response into validated prediction findings.

    Returns {"findings": [...], "dropped": [...], "quotes_ungrounded": [...]}.
    """
    data = adapters.parse_json_block(raw_text)
    items = data.get("findings")
    if not isinstance(items, list):
        return {"findings": [], "dropped": [{"sample": sample_file, "reason": "no_findings_list"}], "quotes_ungrounded": []}

    findings: list[dict] = []
    dropped: list[dict] = []
    ungrounded: list[dict] = []
    valid_categories = {str(k).lower() for k in (categories or {})}

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            dropped.append({"sample": sample_file, "index": idx, "reason": "not_an_object"})
            continue
        ref = str(item.get("clause_ref") or "").strip()
        if not ref:
            dropped.append({"sample": sample_file, "index": idx, "reason": "missing_clause_ref"})
            continue
        level = str(item.get("risk_level") or "").strip().lower()
        if level not in ALLOWED_LEVELS:
            dropped.append({"sample": sample_file, "index": idx, "clause_ref": ref, "reason": "invalid_risk_level"})
            continue

        quote = str(item.get("evidence_quote") or "").strip()
        grounded = bool(quote) and quote_is_grounded(quote, source_text)
        if quote and not grounded:
            ungrounded.append({"sample": sample_file, "clause_ref": ref, "quote": quote[:120]})
            quote = ""  # never carry a quote that is not in the source document

        category = str(item.get("category") or "other").strip().lower()
        if category not in valid_categories:
            category = "other"

        citations = []
        raw_citations = item.get("citations")
        if isinstance(raw_citations, list):
            for c in raw_citations:
                if not isinstance(c, dict):
                    continue
                url = str(c.get("url") or "").strip()
                if not url.startswith("https://"):
                    continue
                citations.append(
                    {
                        "url": url,
                        "title": str(c.get("title") or "").strip(),
                        "quote": str(c.get("quote") or "").strip(),
                    }
                )

        findings.append(
            {
                "sample": sample_file,
                "clause_ref": ref,
                "evidence_quote": quote,
                "evidence_quote_grounded": grounded,
                "risk_level": level,
                "category": category,
                "title": str(item.get("title") or "").strip(),
                "why_risky": str(item.get("why_risky") or "").strip(),
                "suggested_redline": str(item.get("suggested_redline") or "").strip(),
                "verification_query": str(item.get("verification_query") or "").strip(),
                "citations": citations,
            }
        )

    return {"findings": findings, "dropped": dropped, "quotes_ungrounded": ungrounded}


# ---------------------------------------------------------------------------
# Dry-run transport (no key, no network)
# ---------------------------------------------------------------------------


def _stub_quote(document: str) -> str:
    """First substantial prose line of the document (mechanical, not ground truth)."""
    for raw_line in document.splitlines():
        line = _plain_md(raw_line).strip()
        if len(line) >= 60 and not line.upper().startswith("SYNTHETIC SAMPLE"):
            return line[:200].strip()
    return _plain_md(document).strip()[:200]


def make_dry_run_transport(samples: list[dict]):
    """Deterministic fake Nebius transport: one schema-valid stub finding per doc."""
    by_file = {s["file"]: s for s in samples}

    def transport(method, url, headers, payload, timeout):  # noqa: ARG001
        user_content = ""
        try:
            user_content = payload["messages"][1]["content"]
        except (KeyError, IndexError, TypeError):
            pass
        sample = None
        for fname, s in by_file.items():
            if f"Sample file: {fname}" in user_content:
                sample = s
                break
        if sample is None:
            sample = samples[0]
        quote = _stub_quote(sample["text"])
        content = json.dumps(
            {
                "findings": [
                    {
                        "clause_ref": "§1 (dry-run stub)",
                        "evidence_quote": quote,
                        "risk_level": "medium",
                        "category": "other",
                        "title": "dry-run stub finding",
                        "why_risky": "Dry-run placeholder — proves response parsing, prediction writing and score.py hand-off without a model call.",
                        "suggested_redline": "Dry-run placeholder redline.",
                        "verification_query": "dry-run placeholder query",
                        "citations": [],
                    }
                ]
            },
            ensure_ascii=False,
        )
        return 200, {"choices": [{"message": {"content": content}}]}

    return transport


# ---------------------------------------------------------------------------
# Dataset self-check + scoring hand-off
# ---------------------------------------------------------------------------


def self_check_dataset(samples: list[dict], gt: dict) -> dict:
    files = {s["file"] for s in samples}
    gt_files = {s["file"] for s in gt.get("samples", [])}
    findings = gt.get("findings") or []
    by_file = {s["file"]: s["text"] for s in samples}
    ungrounded = []
    for f in findings:
        src = by_file.get(f.get("sample"), "")
        if not quote_is_grounded(f.get("evidence_quote", ""), src):
            ungrounded.append(f.get("id") or f.get("clause_ref"))
    counts = gt.get("counts") or {}
    result = {
        "samples_loaded": len(samples),
        "gt_samples": len(gt_files),
        "files_complete": files == gt_files,
        "gt_findings": len(findings),
        "gt_findings_declared": counts.get("findings"),
        "gt_quotes_grounded": len(findings) - len(ungrounded),
        "gt_quotes_ungrounded": ungrounded[:10],
    }
    if not result["files_complete"]:
        raise BenchError(f"sample files do not match ground truth: loaded={sorted(files)} gt={sorted(gt_files)}")
    if counts.get("findings") is not None and counts["findings"] != len(findings):
        raise BenchError(f"ground-truth counts.findings={counts['findings']} but findings list has {len(findings)}")
    if ungrounded:
        raise BenchError(f"ground-truth evidence_quote not found in its sample: {ungrounded[:5]}")
    return result


def run_scorer(samples_dir: Path, predictions_path: Path, report_path: Path) -> tuple[dict, str]:
    score_py = samples_dir / "score.py"
    if not score_py.is_file():
        raise BenchError(f"score.py not found in {samples_dir}")
    cmd = [
        sys.executable,
        str(score_py),
        "--predictions",
        str(predictions_path),
        "--ground-truth",
        str(samples_dir / "ground-truth.json"),
        "--out",
        str(report_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise BenchError(f"score.py failed (exit {proc.returncode}): {detail}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    return report, proc.stdout


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------


def run_bench(
    *,
    samples_dir=None,
    ground_truth=None,
    out=None,
    score: bool | None = None,
    score_out=None,
    dry_run: bool = False,
    env: dict | None = None,
    transport=None,
    client=None,
    model: str | None = None,
    max_tokens: int = 8192,
) -> dict:
    """Run the 5-sample benchmark and write predictions (and optionally a score report).

    `dry_run=True` never touches the network and needs no API key: a deterministic
    stub transport stands in for the model so the full plumbing is self-checked.
    """
    env = dict(os.environ) if env is None else dict(env)
    sdir = resolve_samples_dir(samples_dir)
    gt = load_ground_truth(sdir, ground_truth)
    samples = load_samples(sdir, gt)
    categories = gt.get("categories") or {}

    checks: dict = {}
    if dry_run:
        checks = self_check_dataset(samples, gt)

    if client is None:
        if dry_run:
            client = adapters.NebiusClient(
                "dry-run-key",
                transport=transport or make_dry_run_transport(samples),
                model=model or adapters.NEBIUS_MODEL,
            )
        else:
            api_key = (env.get("NEBIUS_API_KEY") or "").strip()
            if not api_key:
                raise BenchError(
                    "NEBIUS_API_KEY is not configured. Set it to generate live predictions, "
                    "or pass --dry-run to validate the plumbing without a key."
                )
            client = adapters.NebiusClient(
                api_key,
                transport=transport,
                model=model or adapters.NEBIUS_MODEL,
            )

    all_findings: list[dict] = []
    dropped_all: list[dict] = []
    ungrounded_quotes: list[dict] = []
    per_sample: list[dict] = []
    total_ms = 0

    for sample in samples:
        messages = build_messages(sample, categories)
        t0 = time.monotonic()
        raw = client.chat(messages, temperature=0.0, max_tokens=max_tokens)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        total_ms += elapsed_ms
        try:
            parsed = parse_predictions(raw, sample["file"], sample["text"], categories)
        except adapters.AdapterError as exc:
            raise BenchError(f"model response for {sample['file']} was not valid JSON: {exc}") from None
        all_findings.extend(parsed["findings"])
        dropped_all.extend(parsed["dropped"])
        ungrounded_quotes.extend(parsed["quotes_ungrounded"])
        per_sample.append(
            {
                "sample": sample["file"],
                "findings": len(parsed["findings"]),
                "dropped": len(parsed["dropped"]),
                "quotes_ungrounded": len(parsed["quotes_ungrounded"]),
                "latency_ms": elapsed_ms,
            }
        )

    predictions = {
        "run": {
            "model": getattr(client, "model", adapters.NEBIUS_MODEL),
            "provider": "Nebius Token Factory",
            "prompt": BENCH_PROMPT_VERSION,
            "scanned_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "latency_ms": total_ms,
            "dry_run": bool(dry_run),
            "samples": len(samples),
            "note": (
                "Dry-run stub predictions — plumbing self-check only, not a model evaluation."
                if dry_run
                else "Generated by clause_gap.bench_runner. RAI (redline) and citation liveness/grounding are scored separately (eval-rubric §6)."
            ),
        },
        "findings": all_findings,
        "meta": {
            "samples_dir": str(sdir),
            "gt_findings": len(gt.get("findings") or []),
            "per_sample": per_sample,
            "dropped": dropped_all,
            "quotes_ungrounded": ungrounded_quotes,
            "self_check": checks,
        },
    }

    out_path = Path(out) if out else sdir / ("bench-predictions-dryrun.json" if dry_run else "bench-predictions.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(predictions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    do_score = bool(score) if score is not None else bool(dry_run)
    score_report = None
    score_stdout = ""
    score_report_path = None
    if do_score:
        score_path_obj = sdir / "score.py"
        if not score_path_obj.is_file():
            if dry_run:
                checks["score_py"] = "missing (skipped)"
            else:
                raise BenchError(f"score.py not found in {sdir}")
        else:
            score_report_path = Path(score_out) if score_out else out_path.parent / (out_path.stem + ".report.json")
            score_report, score_stdout = run_scorer(sdir, out_path, score_report_path)
            if dry_run:
                checks["score_py"] = "ok"

    return {
        "predictions_path": str(out_path),
        "score_report_path": str(score_report_path) if score_report_path else None,
        "score_report": score_report,
        "score_stdout": score_stdout,
        "predictions": predictions,
        "stats": {
            "samples": len(samples),
            "findings": len(all_findings),
            "dropped": len(dropped_all),
            "quotes_ungrounded": len(ungrounded_quotes),
            "dry_run": bool(dry_run),
            "self_check": checks,
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clause Gap → FinePrint Lens benchmark runner (5 samples · 81 traps)")
    ap.add_argument("--samples-dir", help="path to samples/ (default: ../samples or CLAUSE_GAP_SAMPLES_DIR)")
    ap.add_argument("--ground-truth", help="override ground-truth.json path")
    ap.add_argument("--out", help="predictions.json output path")
    ap.add_argument("--score", action="store_true", help="run samples/score.py on the predictions")
    ap.add_argument("--score-out", help="score report JSON output path")
    ap.add_argument("--dry-run", action="store_true", help="no API key / no network: stub transport + full self-check")
    ap.add_argument("--model", default=adapters.NEBIUS_MODEL, help="model id (default: nvidia/Nemotron-3.5-Super-VL)")
    args = ap.parse_args(argv)

    try:
        result = run_bench(
            samples_dir=args.samples_dir,
            ground_truth=args.ground_truth,
            out=args.out,
            score=True if args.score else None,
            score_out=args.score_out,
            dry_run=args.dry_run,
            model=args.model,
        )
    except BenchError as exc:
        print(f"bench_runner: {exc}", file=sys.stderr)
        return 2

    stats = result["stats"]
    mode = "DRY-RUN (stub transport)" if stats["dry_run"] else "LIVE"
    print(f"[{mode}] samples={stats['samples']} findings={stats['findings']} dropped={stats['dropped']} quotes_ungrounded={stats['quotes_ungrounded']}")
    if stats["self_check"]:
        sc = stats["self_check"]
        print(
            "self-check: files_complete={files_complete} gt_findings={gt_findings} "
            "gt_quotes_grounded={gt_quotes_grounded}/{gt_findings} score_py={score}".format(
                files_complete=sc.get("files_complete"),
                gt_findings=sc.get("gt_findings"),
                gt_quotes_grounded=sc.get("gt_quotes_grounded"),
                score=sc.get("score_py", "not_run"),
            )
        )
    print(f"predictions: {result['predictions_path']}")
    rep = result.get("score_report")
    if rep:
        s = rep["summary"]
        print(
            "score: gt_total={gt} pred_total={pred} tp={tp} recall_weighted={rw:.3f} precision_strict={ps:.3f}".format(
                gt=s["gt_total"], pred=s["pred_total"], tp=s["tp"],
                rw=s["recall_weighted"], ps=s["precision_strict"],
            )
        )
        print(f"score report: {result['score_report_path']}")
    elif not args.score and not args.dry_run:
        print("next: python3 %s --predictions %s --out report.json --verbose" % (resolve_samples_dir(args.samples_dir) / "score.py", result["predictions_path"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
