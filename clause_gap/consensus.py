"""Three-read consensus — agree, or abstain (`UNVERIFIED — Abstaining`).

A quote counts as confirmed evidence only when three independent model reads of
the same page agree on it (normalised, character for character). When any read
disagrees or drops the item, it is never shown as a finding: it is listed as
`UNVERIFIED — Abstaining` so the reviewer can see we chose to say "we cannot
confirm this" instead of confidently showing a wrong contradiction.
"""

from __future__ import annotations

from collections import Counter

from .verifier import normalize

DEFAULT_READS = 3
DEFAULT_THRESHOLD = 3
ABSTAIN_LABEL = "UNVERIFIED — Abstaining"


def _txt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value if v is not None).strip()
    return str(value).strip()


def reconcile(
    reads,
    *,
    id_key: str = "id",
    text_key: str = "quote",
    threshold: int = DEFAULT_THRESHOLD,
) -> dict:
    """Reconcile independent reads of the same document.

    `reads` is a list of candidate lists, one per independent read. For each
    candidate id every read must supply the same normalised `text_key` value
    (at least `threshold` reads, no disagreement) to be confirmed. Everything
    else is returned in `abstained` with `UNVERIFIED — Abstaining`.
    """
    reads = [list(r or []) for r in (reads or [])]
    n_reads = len(reads)

    order: list[str] = []
    per_id: dict[str, list[dict | None]] = {}
    first_item: dict[str, dict] = {}
    for ri, read in enumerate(reads):
        seen_in_read: set[str] = set()
        for item in read:
            if not isinstance(item, dict):
                continue
            iid = _txt(item.get(id_key))
            if not iid or iid in seen_in_read:
                continue
            seen_in_read.add(iid)
            if iid not in per_id:
                per_id[iid] = [None] * n_reads
                order.append(iid)
            per_id[iid][ri] = item
            first_item.setdefault(iid, item)

    confirmed: list[dict] = []
    abstained: list[dict] = []
    agreement: dict[str, str] = {}

    for iid in order:
        items = per_id[iid]
        missing = any(it is None for it in items)
        texts = [normalize(_txt(it.get(text_key))) if it is not None else "" for it in items]
        counts = Counter(t for t in texts if t)
        if counts:
            top_text, top_count = counts.most_common(1)[0]
        else:
            top_text, top_count = "", 0
        agreement[iid] = f"{top_count}/{n_reads}"
        base = dict(first_item[iid])

        agreed = (
            not missing
            and n_reads >= threshold
            and len(counts) == 1
            and top_count >= threshold
            and bool(top_text)
        )
        if agreed:
            confirmed.append(
                {
                    **base,
                    "consensus": {
                        "reads": n_reads,
                        "threshold": threshold,
                        "agreement": f"{top_count}/{n_reads}",
                        "agreed": True,
                    },
                }
            )
            continue

        variants: list[dict] = []
        seen_texts: set[str] = set()
        for it, t in zip(items, texts):
            if it is None or not t or t in seen_texts:
                continue
            seen_texts.add(t)
            variants.append({"quote": _txt(it.get(text_key)), "count": counts[t]})

        abstained.append(
            {
                "id": iid,
                "ref": base.get("ref"),
                "page": base.get("page"),
                "topic": base.get("topic") or "other",
                "label": ABSTAIN_LABEL,
                "status": "ABSTAINING",
                "agreement": f"{top_count}/{n_reads}",
                "reads": n_reads,
                "threshold": threshold,
                "reason": "missing_in_read" if missing else "reads_disagree",
                "variants": variants,
            }
        )

    return {
        "reads": n_reads,
        "threshold": threshold,
        "agreed_ids": [c.get(id_key) for c in confirmed],
        "confirmed": confirmed,
        "abstained": abstained,
        "agreement": agreement,
    }
