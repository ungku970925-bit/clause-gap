"""Deterministic cancellation-loss calculator.

All arithmetic runs here (Decimal, half-up rounding) — never in the model.
Inputs are expected to come from grounded clause quotes (see `basis`), and
`compute_exit_cost` refuses to run with a basis clause that is not grounded
when a grounding set is supplied.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

DAYS_PER_MONTH = 30
SUPPORTED_CURRENCIES = {"KRW": 0, "USD": 2, "EUR": 2, "JPY": 0}
CURRENCY_SYMBOLS = {"KRW": "\u20a9", "USD": "$", "EUR": "\u20ac", "JPY": "\u00a5"}


class CalculationError(ValueError):
    """Raised when the contract spec is incomplete or not grounded."""


def _dec(value, name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise CalculationError(f"{name} is required")
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise CalculationError(f"{name} is not a number") from None
    if not d.is_finite():
        raise CalculationError(f"{name} is not finite")
    return d


def _int(value, name: str, *, lo: int, hi: int) -> int:
    if isinstance(value, bool) or value is None:
        raise CalculationError(f"{name} is required")
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise CalculationError(f"{name} is not a number") from None
    if d != d.to_integral_value():
        raise CalculationError(f"{name} must be a whole number")
    i = int(d)
    if not (lo <= i <= hi):
        raise CalculationError(f"{name} must be between {lo} and {hi}")
    return i


def normalize_spec(spec: dict) -> dict:
    """Validate and normalise a contract spec into Decimal fields."""
    if not isinstance(spec, dict):
        raise CalculationError("contract spec must be an object")
    currency = str(spec.get("currency", "KRW")).upper()
    if currency not in SUPPORTED_CURRENCIES:
        raise CalculationError(f"unsupported currency: {currency}")
    fee = _dec(spec.get("monthly_fee"), "monthly_fee")
    if fee <= 0:
        raise CalculationError("monthly_fee must be greater than 0")
    contract_months = _int(spec.get("contract_months"), "contract_months", lo=1, hi=120)
    rate = _dec(spec.get("penalty_rate"), "penalty_rate")
    if rate < 0 or rate > 1:
        raise CalculationError("penalty_rate must be between 0 and 1 (e.g. 0.30 for 30%)")
    window = _int(spec.get("withdrawal_window_days"), "withdrawal_window_days", lo=0, hi=90)
    elapsed = _int(spec.get("elapsed_days"), "elapsed_days", lo=0, hi=3650)
    return {
        "currency": currency,
        "monthly_fee": fee,
        "contract_months": contract_months,
        "penalty_rate": rate,
        "withdrawal_window_days": window,
        "elapsed_days": elapsed,
        "basis": spec.get("basis") or {},
    }


def round_money(amount: Decimal, currency: str) -> Decimal:
    places = SUPPORTED_CURRENCIES[currency]
    quantum = Decimal(1).scaleb(-places)
    return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def money_number(amount: Decimal, currency: str):
    """JSON number: int for zero-decimal currencies, float otherwise."""
    places = SUPPORTED_CURRENCIES[currency]
    return int(amount) if places == 0 else float(amount)


def format_money(amount, currency: str) -> str:
    d = Decimal(str(amount))
    places = SUPPORTED_CURRENCIES[currency]
    sym = CURRENCY_SYMBOLS.get(currency, currency + " ")
    if places == 0:
        return f"{sym}{int(d):,}"
    return f"{sym}{d:,.{places}f}"


def _rate_percent(rate: Decimal) -> str:
    pct = (rate * Decimal(100)).normalize()
    text = format(pct, "f")
    return text


def compute_at(spec: dict, month: int, *, as_of: date | None = None) -> dict:
    """Penalty for cancelling after `month` whole months of the commitment.

    Month 0 means "today" and uses the actual elapsed_days; later months use
    month * 30 days. Within the withdrawal window the penalty is zero.
    """
    s = normalize_spec(spec)
    currency = s["currency"]
    contract_months = s["contract_months"]
    if isinstance(month, bool) or not isinstance(month, int) or month < 0 or month > contract_months:
        raise CalculationError(f"month must be an integer between 0 and {contract_months}")

    elapsed_days = s["elapsed_days"] if month == 0 else month * DAYS_PER_MONTH
    months_elapsed = min(contract_months, elapsed_days // DAYS_PER_MONTH)
    remaining = contract_months - months_elapsed
    window = s["withdrawal_window_days"]
    within_window = window > 0 and elapsed_days <= window

    raw_amount = Decimal(remaining) * s["monthly_fee"] * s["penalty_rate"]
    penalty_amount = Decimal(0) if within_window else round_money(raw_amount, currency)

    if within_window:
        basis = "withdrawal"
        formula = (
            f"Within the {window}-day withdrawal window (day {elapsed_days} of {window}) "
            f"\u2192 penalty 0"
        )
    elif remaining == 0:
        basis = "none"
        formula = f"Commitment complete ({contract_months} of {contract_months} months) \u2192 nothing left to pay"
    else:
        basis = "penalty"
        formula = (
            f"{remaining} remaining month{'s' if remaining != 1 else ''} "
            f"\u00d7 {format_money(s['monthly_fee'], currency)} "
            f"\u00d7 {_rate_percent(s['penalty_rate'])}% "
            f"= {format_money(penalty_amount, currency)}"
        )

    return {
        "month": month,
        "elapsed_days": elapsed_days,
        "months_elapsed": months_elapsed,
        "remaining_months": remaining,
        "within_window": within_window,
        "penalty": money_number(penalty_amount, currency),
        "penalty_display": format_money(penalty_amount, currency),
        "currency": currency,
        "basis": basis,
        "formula": formula,
    }


def compute_exit_cost(
    spec: dict,
    *,
    as_of: date | str | None = None,
    grounded_clause_ids: set[str] | None = None,
) -> dict:
    """Full exit-cost picture: today vs mid-term vs end + slider curve.

    When `grounded_clause_ids` is given, the basis penalty clause id must be
    present in that set — the calculator will not price a clause that failed
    the grounding verifier.
    """
    s = normalize_spec(spec)
    currency = s["currency"]
    basis = s["basis"] or {}

    penalty_clause = basis.get("penalty_clause")
    if grounded_clause_ids is not None and penalty_clause:
        if penalty_clause not in grounded_clause_ids:
            raise CalculationError(
                f"basis clause {penalty_clause} is not in the grounded clause set"
            )

    if as_of is None:
        as_of_date = date.today()
    elif isinstance(as_of, str):
        try:
            as_of_date = date.fromisoformat(as_of)
        except ValueError:
            raise CalculationError("as_of must be an ISO date (YYYY-MM-DD)") from None
    elif isinstance(as_of, date):
        as_of_date = as_of
    else:
        raise CalculationError("as_of must be an ISO date (YYYY-MM-DD)")

    contract_months = s["contract_months"]
    mid_month = max(1, min(contract_months - 1, contract_months // 4)) if contract_months > 1 else 1

    curve = [compute_at(s, m) for m in range(contract_months + 1)]
    today = curve[0]
    mid = compute_at(s, mid_month)
    at_end = curve[contract_months]

    days_elapsed = elapsed_days = s["elapsed_days"]
    counterfactual = compute_at(
        {**spec, "withdrawal_window_days": 0},
        0,
    ) if today["within_window"] else None

    return {
        "as_of": as_of_date.isoformat(),
        "currency": currency,
        "inputs": {
            "monthly_fee": money_number(s["monthly_fee"], currency),
            "monthly_fee_display": format_money(s["monthly_fee"], currency),
            "contract_months": contract_months,
            "penalty_rate": float(s["penalty_rate"]),
            "penalty_rate_display": f"{_rate_percent(s['penalty_rate'])}%",
            "withdrawal_window_days": s["withdrawal_window_days"],
            "elapsed_days": days_elapsed,
            "elapsed_months": round(days_elapsed / DAYS_PER_MONTH, 2),
        },
        "today": today,
        "mid_term": {**mid, "label_month": mid_month},
        "at_end": at_end,
        "counterfactual_today": counterfactual,
        "curve": curve,
        "basis": {
            "penalty_clause": penalty_clause,
            "penalty_ref": basis.get("penalty_ref"),
            "penalty_quote": basis.get("penalty_quote"),
            "withdrawal_ref": basis.get("withdrawal_ref"),
        },
        "method": "Deterministic Decimal arithmetic (ROUND_HALF_UP), computed in code \u2014 not by the model.",
    }


def compute_months_left(contract_months: int, months_elapsed: int) -> int:
    return max(0, contract_months - max(0, months_elapsed))


def add_days(as_of: str | date, days: int) -> str:
    d = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    return (d + timedelta(days=days)).isoformat()
