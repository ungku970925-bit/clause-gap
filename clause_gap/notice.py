"""Deterministic cancellation / withdrawal notice drafter."""

from __future__ import annotations

from .calculator import add_days

RESPONSE_WINDOW_DAYS = 14


def _collect_grounds(findings: list[dict], audit: dict, *, max_statutes: int = 4) -> list[dict]:
    grounds: list[dict] = []
    seen_refs: set[str] = set()

    for f in findings:
        ref = f.get("clause_ref") or f.get("clause")
        quote = f.get("clause_quote")
        if ref and quote and ref not in seen_refs:
            seen_refs.add(ref)
            grounds.append({"type": "clause", "ref": ref, "quote": quote})

    count = 0
    for rule in audit.get("rules", []):
        if rule.get("status") not in ("missing", "potentially_invalid", "unverified"):
            continue
        for st in rule.get("statutes", []):
            if not st.get("verified") or not st.get("quote"):
                continue
            ref = f"{st.get('law')} {st.get('article')}"
            if ref in seen_refs:
                continue
            seen_refs.add(ref)
            quote = st["quote"]
            if st.get("quote_prongs"):
                quote = " ".join([quote] + [str(p) for p in st["quote_prongs"]])
            grounds.append(
                {
                    "type": "statute",
                    "ref": ref,
                    "short": " ".join(x for x in [st.get("short"), st.get("article")] if x),
                    "quote": quote,
                    "url": st.get("url"),
                    "jurisdiction": st.get("jurisdiction"),
                }
            )
            count += 1
            if count >= max_statutes:
                return grounds
    return grounds


def build_notice(
    *,
    service: dict,
    locale: str,
    as_of: str,
    exit_cost: dict,
    findings: list[dict],
    audit: dict,
    jurisdiction: str | None = None,
) -> dict:
    """Compose a ready-to-edit notice grounded in verified quotes only.

    The English notice branches on jurisdiction: a US scan cites only the
    federal rules in force (ROSCA §4, FTC Act §5) and never Korean articles;
    a KR scan cites Korean statutes as before.
    """
    lang = "ko" if str(locale).lower().startswith("ko") else "en"
    jur = str(jurisdiction or audit.get("jurisdiction") or "").upper() or ("KR" if lang == "ko" else "US")
    deadline = add_days(as_of, RESPONSE_WINDOW_DAYS)
    grounds = _collect_grounds(findings, audit)

    service_name = service.get("name") or "the service"
    provider = service.get("provider") or service_name
    contact = service.get("contact") or ""

    top = sorted(
        findings,
        key=lambda f: ({"CONFIRMED_CONFLICT": 0, "POSSIBLE_CONFLICT": 1}.get(f.get("evidence_status"), 2), f.get("id") or ""),
    )
    top_claim = (top[0].get("claim_quote") if top else None) or ""
    penalty_ref = (exit_cost.get("basis") or {}).get("penalty_ref") or ""
    today = exit_cost.get("today") or {}
    today_display = today.get("penalty_display") or "0"

    if lang == "en" and jur == "US":
        subject = f"Cancellation and refund request \u2014 {service_name}"
        lines = [
            f"To: {provider}" + (f" <{contact}>" if contact else ""),
            f"Date: {as_of}",
            f"Re: {subject}",
            "",
            f"I am writing to cancel my {service_name} subscription and to request a refund of charges on my account.",
            "",
            "Grounds (quoted from your own terms and the related federal law in force \u2014 review needed, not a legal conclusion):",
        ]
        for i, g in enumerate(grounds, 1):
            lines.append(f'{i}. {g["ref"]}: "{g["quote"]}"')
        lines += [
            "",
            "Requested action:",
            "1. Cancel my subscription effective immediately and confirm the cancellation in writing.",
        ]
        if top_claim and penalty_ref:
            lines.append(
                f'2. Do not charge the fee in {penalty_ref}. At checkout you told me "{top_claim}" \u2014 I relied on that promise when I subscribed.'
            )
        else:
            lines.append("2. Do not charge any early-termination fee or penalty.")
        lines += [
            "3. Refund every payment taken from my account.",
            "",
            f"Please confirm in writing within {RESPONSE_WINDOW_DAYS} days, by {deadline}.",
            "",
            "[Your name]",
            "[Account email]",
            "",
            "---",
            "Drafted automatically by Clause Gap from the documents listed above. The statutes quoted are the related federal rules in force (ROSCA \u00a74, 15 U.S.C. \u00a78403; FTC Act \u00a75, 15 U.S.C. \u00a745(a)(1)); quoting them is not a finding that any clause is unlawful. This notice is not legal advice \u2014 review it before sending.",
        ]
    elif lang == "en":
        subject = f"Cancellation and refund request \u2014 {service_name}"
        lines = [
            f"To: {provider}" + (f" <{contact}>" if contact else ""),
            f"Date: {as_of}",
            f"Re: {subject}",
            "",
            f"I am writing to cancel my {service_name} subscription and to request a full refund of all charges on my account.",
            "",
            "Grounds (quoted from your own terms and applicable Korean law):",
        ]
        for i, g in enumerate(grounds, 1):
            lines.append(f'{i}. {g["ref"]}: "{g["quote"]}"')
        lines += [
            "",
            "Requested action:",
            "1. Cancel my subscription effective immediately and confirm the cancellation in writing.",
        ]
        if top_claim and penalty_ref:
            lines.append(
                f'2. Do not charge the fee in {penalty_ref}. At checkout you told me "{top_claim}", and a lawful withdrawal cannot carry a penalty.'
            )
        else:
            lines.append("2. Do not charge any early-termination fee or penalty.")
        lines += [
            "3. Refund every payment taken from my account.",
            "",
            f"Please confirm in writing within {RESPONSE_WINDOW_DAYS} days, by {deadline}.",
            "",
            "[Your name]",
            "[Account email]",
            "",
            "---",
            "Drafted automatically by Clause Gap from the documents listed above. This notice is not legal advice \u2014 review it before sending.",
        ]
    else:
        subject = f"{service_name} 구독 해지 및 환불 요청"
        lines = [
            f"받는 곳: {provider}" + (f" ({contact})" if contact else ""),
            f"보낸 날짜: {as_of}",
            f"제목: {subject}",
            "",
            f"본인은 {service_name} 구독을 즉시 해지하고 기납부한 모든 요금의 환불을 요청합니다.",
            "",
            "근거 (귀사의 약관과 관련 법령 원문):",
        ]
        for i, g in enumerate(grounds, 1):
            lines.append(f'{i}. {g["ref"]}: "{g["quote"]}"')
        lines += [
            "",
            "요청 사항:",
            "1. 구독을 즉시 해지하고 그 사실을 서면으로 회신해 주십시오.",
        ]
        if top_claim and penalty_ref:
            lines.append(
                f'2. 체크아웃 화면에서 "{top_claim}"라고 안내한 것과 달리, {penalty_ref}에 근거한 위약금을 청구하지 마십시오.'
            )
        else:
            lines.append("2. 중도 해지 위약금을 청구하지 마십시오.")
        lines += [
            "3. 기납부한 요금 전액을 환불해 주십시오.",
            "",
            f"{deadline}까지 서면으로 회신해 주시기 바랍니다.",
            "",
            "[이름]",
            "[계정 이메일]",
            "",
            "---",
            "이 통지문은 Clause Gap이 위 문서들로부터 자동으로 작성한 초안입니다. 법률 자문이 아니므로 발송 전에 검토하시기 바랍니다.",
        ]

    return {
        "locale": lang,
        "jurisdiction": jur,
        "subject": subject,
        "body": "\n".join(lines),
        "deadline": deadline,
        "response_window_days": RESPONSE_WINDOW_DAYS,
        "today_penalty_display": today_display,
        "grounds": grounds,
    }
