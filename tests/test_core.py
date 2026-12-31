"""Clause Gap — unit and integration tests (stdlib unittest only).

Run from the project root:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clause_gap import adapters, api, bench_runner, consensus, evidence, pipeline  # noqa: E402
from clause_gap.audit import (  # noqa: E402
    audit_terms,
    available_jurisdictions,
    load_rules_book,
    load_statutes,
    resolve_statute,
)
from clause_gap.calculator import (  # noqa: E402
    CalculationError,
    compute_at,
    compute_exit_cost,
    format_money,
)
from clause_gap.verifier import (  # noqa: E402
    LOCATION_UNVERIFIED_CHIP,
    MIN_CLAIM_CHARS,
    MIN_QUOTE_CHARS,
    box_coverage,
    line_band,
    locate_quote_lines,
    snap_box_to_lines,
    verify_box,
    verify_evidence,
    verify_quote,
)

BASE_ENV = {"CLAUSE_GAP_RATE_LIMIT": "0"}


def _json_request(method: str, path: str, payload=None, env=None, headers=None):
    body = b"" if payload is None else json.dumps(payload).encode("utf-8")
    return api.handle(method, path, {}, headers or {}, body, env if env is not None else dict(BASE_ENV))


def _decode(response: dict):
    return json.loads(response["body"].decode("utf-8"))


class VerifierTests(unittest.TestCase):
    SRC = (
        "4.1 If you cancel before the end of your 12-month commitment, an early termination fee "
        "equal to 30% of the remaining subscription fees for the rest of the commitment term will be charged.\n"
        "✓ Cancel anytime, free.\n첫 달 0원"
    )

    def test_exact_substring_verifies(self):
        r = verify_quote("an early termination fee equal to 30% of the remaining subscription fees", self.SRC)
        self.assertTrue(r["verified"])
        self.assertEqual(r["reason"], "ok")
        self.assertEqual(r["method"], "substring")

    def test_whitespace_and_case_are_normalized(self):
        r = verify_quote("CANCEL   anytime,\n  FREE.", self.SRC)
        self.assertTrue(r["verified"])
        self.assertEqual(r["method"], "substring")

    def test_typographic_folding(self):
        src = "The provider\u2019s \u201cliability\u201d \u2014 excluded."
        r = verify_quote("provider's \"liability\" - excluded", src)
        self.assertTrue(r["verified"])

    def test_wrapping_quotes_are_stripped(self):
        r = verify_quote("\u201cCancel anytime, free.\u201d", self.SRC)
        self.assertTrue(r["verified"])

    def test_altered_quote_is_rejected(self):
        r = verify_quote("an early termination fee equal to 50% of the remaining subscription fees", self.SRC)
        self.assertFalse(r["verified"])
        self.assertEqual(r["reason"], "not_found")

    def test_hallucinated_paraphrase_with_reversed_meaning_is_rejected(self):
        src = "회사는 제휴사의 분석 도구를 이용할 수 있으며, 이 과정에서 이용자의 기록이 해외 서버로 이전될 수 있다."
        r = verify_quote("회사는 이용자의 별도 동의를 받아 개인정보를 제3자에게 제공하며, 국외 이전 사실을 고지한다.", src)
        self.assertFalse(r["verified"])
        self.assertEqual(r["reason"], "not_found")

    def test_ellipsis_fragments_must_appear_in_order(self):
        ok = verify_quote("early termination fee … 30% of the remaining subscription fees", self.SRC)
        self.assertTrue(ok["verified"])
        self.assertEqual(ok["method"], "ellipsis_fragments")
        bad = verify_quote("30% of the remaining subscription fees … early termination fee", self.SRC)
        self.assertFalse(bad["verified"])
        self.assertEqual(bad["reason"], "fragment_missing")

    def test_short_quotes_rejected_for_clauses_but_allowed_for_short_claim_labels(self):
        quote = "첫 달 0원"
        self.assertFalse(verify_quote(quote, self.SRC)["verified"])
        self.assertEqual(verify_quote(quote, self.SRC)["reason"], "too_short")
        claim = verify_quote(quote, self.SRC, min_chars=MIN_CLAIM_CHARS)
        self.assertTrue(claim["verified"])

    def test_empty_inputs(self):
        self.assertEqual(verify_quote("", self.SRC)["reason"], "empty_quote")
        self.assertEqual(verify_quote("a long enough quote here", "")["reason"], "empty_source")

    def test_min_quote_chars_constant_is_sane(self):
        self.assertGreaterEqual(MIN_QUOTE_CHARS, 6)
        self.assertLess(MIN_CLAIM_CHARS, MIN_QUOTE_CHARS)

    def test_box_validation(self):
        self.assertTrue(verify_box([100, 200, 400, 300])["valid"])
        self.assertEqual(verify_box([100, 200, 1200, 300])["reason"], "out_of_bounds")
        self.assertEqual(verify_box([400, 300, 100, 200])["reason"], "out_of_bounds")
        self.assertEqual(verify_box([100, 200, 103, 203])["reason"], "too_small")
        self.assertEqual(verify_box("nope")["reason"], "not_a_box")
        self.assertEqual(verify_box([1, 2, "x", 4])["reason"], "not_numeric")

    def test_invalid_box_demotes_evidence(self):
        good = verify_evidence("Cancel anytime, free.", self.SRC, [150, 500, 600, 540], min_chars=MIN_CLAIM_CHARS)
        self.assertTrue(good["verified"])
        bad = verify_evidence("Cancel anytime, free.", self.SRC, [150, 500, 600, 5400], min_chars=MIN_CLAIM_CHARS)
        self.assertFalse(bad["verified"])
        self.assertEqual(bad["reason"], "box_out_of_bounds")

    def test_box_coverage(self):
        self.assertEqual(box_coverage([0, 0, 100, 100], [0, 0, 100, 100]), 1.0)
        self.assertEqual(box_coverage([0, 0, 100, 100], [200, 200, 300, 300]), 0.0)
        self.assertAlmostEqual(box_coverage([0, 0, 100, 100], [50, 0, 150, 100]), 0.5)

    # ---- R2 location snap: text-based line band instead of trusting the box ----

    def test_locate_quote_lines_and_band(self):
        text = "line one\nline two Cancel anytime, free.\nline three\nline four"
        self.assertEqual(locate_quote_lines(text, "Cancel anytime, free."), (1, 1))
        band = line_band(text, 1, 1)
        self.assertEqual(band, [250.0, 500.0])
        self.assertIsNone(locate_quote_lines(text, "not on the page anywhere"))

    def test_locate_quote_spanning_lines(self):
        text = "alpha\nbeta gamma\ndelta epsilon\nzeta"
        self.assertEqual(locate_quote_lines(text, "gamma delta"), (1, 2))

    def test_snap_box_within_band_is_kept_and_clamped(self):
        text = "a\nb Cancel anytime, free.\nc\nd"
        ok = snap_box_to_lines("Cancel anytime, free.", text, [100, 300, 700, 480])
        self.assertTrue(ok["verified"])
        self.assertEqual(ok["band"], [250.0, 500.0])
        self.assertEqual(ok["box"], [100.0, 300.0, 700.0, 480.0])
        low = snap_box_to_lines("Cancel anytime, free.", text, [100, 240, 700, 520])
        self.assertTrue(low["verified"])
        self.assertEqual(low["box"], [100.0, 250.0, 700.0, 500.0])  # clamped to its own line band

    def test_snap_box_off_its_line_is_hidden(self):
        text = "a\nb Cancel anytime, free.\nc\nd"
        r = snap_box_to_lines("Cancel anytime, free.", text, [100, 20, 700, 60])
        self.assertFalse(r["verified"])
        self.assertEqual(r["reason"], "box_off_line")
        self.assertIsNone(r["box"])

    def test_snap_rejects_bad_box_and_unknown_quote(self):
        text = "a\nb Cancel anytime, free.\nc"
        self.assertEqual(snap_box_to_lines("Cancel anytime, free.", text, [100, 0, 900, 5000])["reason"], "box_out_of_bounds")
        self.assertEqual(snap_box_to_lines("nothing like this here", text, [100, 300, 700, 400])["reason"], "quote_not_located")
        self.assertEqual(snap_box_to_lines("Cancel anytime, free.", text, None)["reason"], "no_box")
        self.assertEqual(LOCATION_UNVERIFIED_CHIP, "Location unverified")


class ConsensusTests(unittest.TestCase):
    def _clause(self, quote, cid="K1"):
        return {"id": cid, "ref": "\u00a74.1", "page": 2, "topic": "termination_fee", "quote": quote}

    def test_three_identical_reads_confirm(self):
        q = "an early termination fee equal to 30% of the remaining subscription fees"
        res = consensus.reconcile([[self._clause(q)], [self._clause("  " + q.upper() + " ")], [self._clause(q)]])
        self.assertEqual(len(res["confirmed"]), 1)
        self.assertEqual(res["abstained"], [])
        self.assertEqual(res["confirmed"][0]["consensus"]["agreement"], "3/3")
        self.assertTrue(res["confirmed"][0]["consensus"]["agreed"])

    def test_two_of_three_agreeing_abstains(self):
        a = "Early-termination relief may be granted for annual plans renewed after the promotional period."
        b = "Early-termination relief is waived for annual plans renewed after the promotional period."
        res = consensus.reconcile([[self._clause(a)], [self._clause(b)], [self._clause(a)]])
        self.assertEqual(res["confirmed"], [])
        self.assertEqual(len(res["abstained"]), 1)
        item = res["abstained"][0]
        self.assertEqual(item["label"], "UNVERIFIED \u2014 Abstaining")
        self.assertEqual(item["agreement"], "2/3")
        self.assertEqual(item["reason"], "reads_disagree")
        self.assertEqual(sorted(v["count"] for v in item["variants"]), [1, 2])

    def test_missing_item_in_one_read_abstains(self):
        q = "an early termination fee equal to 30% of the remaining subscription fees"
        res = consensus.reconcile([[self._clause(q)], [], [self._clause(q)]])
        self.assertEqual(res["confirmed"], [])
        self.assertEqual(res["abstained"][0]["reason"], "missing_in_read")

    def test_fewer_reads_than_threshold_abstains(self):
        q = "an early termination fee equal to 30% of the remaining subscription fees"
        res = consensus.reconcile([[self._clause(q)], [self._clause(q)]])
        self.assertEqual(res["confirmed"], [])
        self.assertEqual(res["abstained"][0]["agreement"], "2/2")

    def test_claim_reads_use_the_text_key(self):
        reads = [
            [{"id": "C1", "text": "Cancel anytime, free."}],
            [{"id": "C1", "text": "Cancel anytime, free."}],
            [{"id": "C1", "text": "Cancel anytime for a fee."}],
        ]
        res = consensus.reconcile(reads, text_key="text")
        self.assertEqual(len(res["confirmed"]), 0)
        self.assertEqual(res["abstained"][0]["id"], "C1")


class EvidenceTests(unittest.TestCase):
    def _claim(self, **conn):
        base = {"product_name": "CloudNote Pro", "plan_name": "Pro plan", "applies_to": "New CloudNote Pro subscribers"}
        base.update(conn)
        return {
            "id": "C1",
            "text": "Cancel anytime, free.",
            "connection": base,
            "verification": {"verified": True, "location_verified": True},
        }

    def _clause(self, **conn):
        base = {
            "applies_to": "CloudNote Pro subscribers on the 12-month commitment",
            "exceptions": [],
            "effective_date": "2027-01-01",
        }
        base.update(conn)
        if base.get("exceptions") == "MISSING":
            del base["exceptions"]
        return {
            "id": "K4",
            "quote": "an early termination fee equal to 30%",
            "connection": base,
            "verification": {"verified": True, "location_verified": True},
        }

    CAND = {"id": "M1", "claim": "C1", "clause": "K4", "kind": "contradiction", "why": "x"}

    def _assess(self, claim=None, clause=None, cand=None, **kw):
        kw.setdefault("as_of", date_stub())
        return evidence.assess_pair(claim or self._claim(), clause or self._clause(), cand or self.CAND, **kw)

    def test_all_checks_pass_is_confirmed(self):
        out = self._assess()
        self.assertEqual(out["status"], evidence.STATUS_CONFIRMED)
        self.assertEqual(out["label"], "CONFIRMED CONFLICT")
        self.assertEqual(out["downgrades"], [])
        self.assertTrue(all(c["ok"] for c in out["checks"].values()))

    def test_missing_exceptions_key_downgrades_to_possible(self):
        out = self._assess(clause=self._clause(exceptions="MISSING"))
        self.assertEqual(out["status"], evidence.STATUS_POSSIBLE)
        self.assertIn("exceptions_unverified", out["downgrades"])

    def test_clause_with_exceptions_is_possible(self):
        out = self._assess(clause=self._clause(exceptions=["unless cancelled before day 7"]))
        self.assertEqual(out["status"], evidence.STATUS_POSSIBLE)
        self.assertIn("clause_has_exceptions", out["downgrades"])

    def test_location_unverified_downgrades_to_possible(self):
        claim = self._claim()
        claim["verification"]["location_verified"] = False
        out = self._assess(claim=claim)
        self.assertEqual(out["status"], evidence.STATUS_POSSIBLE)
        self.assertIn("claim_location_unverified", out["downgrades"])

    def test_missing_product_is_insufficient(self):
        out = self._assess(claim=self._claim(product_name=""))
        self.assertEqual(out["status"], evidence.STATUS_INSUFFICIENT)
        self.assertIn("product_plan_unidentified", out["hard_reasons"])

    def test_different_plan_is_insufficient(self):
        out = self._assess(clause=self._clause(applies_to="CloudNote Business (annual billing)"))
        self.assertEqual(out["status"], evidence.STATUS_INSUFFICIENT)
        self.assertIn("product_plan_mismatch", out["hard_reasons"])

    def test_missing_or_invalid_effective_date_is_insufficient(self):
        out = self._assess(clause=self._clause(effective_date=""), doc_effective=None)
        self.assertEqual(out["status"], evidence.STATUS_INSUFFICIENT)
        self.assertIn("effective_date_unknown", out["hard_reasons"])
        bad = self._assess(clause=self._clause(effective_date="sometime in 2027"), doc_effective=None)
        self.assertEqual(bad["status"], evidence.STATUS_INSUFFICIENT)
        self.assertIn("effective_date_unknown", bad["hard_reasons"])

    def test_doc_level_effective_date_covers_a_blank_clause_field(self):
        out = self._assess(clause=self._clause(effective_date=""), doc_effective="2027-01-01")
        self.assertEqual(out["status"], evidence.STATUS_CONFIRMED)

    def test_compatible_pair_is_no_conflict_found(self):
        cand = dict(self.CAND, kind="compatible")
        out = self._assess(cand=cand)
        self.assertEqual(out["status"], evidence.STATUS_NO_CONFLICT)
        self.assertEqual(out["reasons"], ["compatible"])

    def test_refs_and_audience_matchers(self):
        self.assertTrue(evidence.refs_match("CloudNote Pro", "CloudNote Pro subscribers on the 12-month commitment"))
        self.assertFalse(evidence.refs_match("CloudNote Pro", "CloudNote Business (annual billing)"))
        self.assertIsNone(evidence.refs_match("", "CloudNote Pro"))
        self.assertTrue(evidence.audience_match("\ud558\ub8e8\ub178\ud2b8 \ud504\ub9ac\ubbf8\uc5c4 \uc2e0\uaddc \uac00\uc785\uc790", "\ud558\ub8e8\ub178\ud2b8 \ud504\ub9ac\ubbf8\uc5c4 \uc774\uc6a9\uc790 (12\uac1c\uc6d4 \uc57d\uc815)"))
        self.assertIsNone(evidence.audience_match("", "x"))


class CalculatorTests(unittest.TestCase):
    KR = {
        "monthly_fee": 9900,
        "currency": "KRW",
        "contract_months": 12,
        "penalty_rate": 0.30,
        "withdrawal_window_days": 7,
        "elapsed_days": 5,
        "basis": {"penalty_clause": "K4", "penalty_ref": "제4조 ①"},
    }
    US = {
        "monthly_fee": 4.99,
        "currency": "USD",
        "contract_months": 12,
        "penalty_rate": 0.30,
        "withdrawal_window_days": 14,
        "elapsed_days": 3,
        "basis": {"penalty_clause": "K4"},
    }

    def test_krw_scenarios(self):
        out = compute_exit_cost(self.KR, as_of="2027-03-01", grounded_clause_ids={"K4"})
        self.assertEqual(out["as_of"], "2027-03-01")
        self.assertEqual(out["today"]["penalty"], 0)
        self.assertTrue(out["today"]["within_window"])
        self.assertEqual(out["today"]["basis"], "withdrawal")
        self.assertEqual(out["mid_term"]["month"], 3)
        self.assertEqual(out["mid_term"]["penalty"], 26730)  # 9 * 9900 * 0.30
        self.assertEqual(out["at_end"]["penalty"], 0)
        self.assertEqual(out["counterfactual_today"]["penalty"], 35640)  # 12 * 9900 * 0.30
        self.assertEqual(out["mid_term"]["penalty_display"], "\u20a926,730")
        self.assertEqual(len(out["curve"]), 13)

    def test_usd_rounds_half_up_to_cents(self):
        out = compute_exit_cost(self.US, as_of="2027-03-01")
        self.assertEqual(out["mid_term"]["penalty"], 13.47)  # 4.99*9*0.3 = 13.473
        self.assertEqual(out["counterfactual_today"]["penalty"], 17.96)  # 17.964
        self.assertEqual(out["mid_term"]["penalty_display"], "$13.47")
        self.assertEqual(format_money(4.99, "USD"), "$4.99")

    def test_withdrawal_window_boundary(self):
        spec = dict(self.KR, elapsed_days=7)
        self.assertEqual(compute_at(spec, 0)["penalty"], 0)
        self.assertTrue(compute_at(spec, 0)["within_window"])
        spec8 = dict(self.KR, elapsed_days=8)
        self.assertFalse(compute_at(spec8, 0)["within_window"])
        self.assertEqual(compute_at(spec8, 0)["penalty"], 35640)

    def test_month_zero_uses_actual_elapsed_days_later_months_use_30(self):
        spec = dict(self.KR, elapsed_days=45)
        today = compute_at(spec, 0)
        self.assertEqual(today["months_elapsed"], 1)
        self.assertEqual(today["penalty"], 32670)  # 11 remaining * 9900 * 0.3
        m3 = compute_at(spec, 3)
        self.assertEqual(m3["elapsed_days"], 90)
        self.assertEqual(m3["remaining_months"], 9)

    def test_curve_is_non_increasing_after_the_withdrawal_window(self):
        out = compute_exit_cost(self.KR, as_of=date_stub())
        penalties = [c["penalty"] for c in out["curve"]]
        self.assertEqual(penalties[0], 0)  # today is still inside the 7-day withdrawal window
        self.assertTrue(out["curve"][0]["within_window"])
        self.assertEqual(penalties[1:], sorted(penalties[1:], reverse=True))
        self.assertEqual(penalties[-1], 0)
        # once the withdrawal window closes, the fee is highest at month 1
        self.assertEqual(penalties[1], 32670)  # 11 * 9900 * 0.30

    def test_invalid_specs_raise(self):
        with self.assertRaises(CalculationError):
            compute_at(dict(self.KR, monthly_fee=-1), 0)
        with self.assertRaises(CalculationError):
            compute_at(dict(self.KR, penalty_rate=30), 0)
        with self.assertRaises(CalculationError):
            compute_at(dict(self.KR, currency="BTC"), 0)
        with self.assertRaises(CalculationError):
            compute_at(self.KR, 13)
        with self.assertRaises(CalculationError):
            compute_at(self.KR, -1)
        with self.assertRaises(CalculationError):
            compute_at(self.KR, True)
        with self.assertRaises(CalculationError):
            compute_at(dict(self.KR, contract_months=0), 0)

    def test_ungrounded_basis_clause_is_refused(self):
        with self.assertRaises(CalculationError):
            compute_exit_cost(self.KR, as_of="2027-03-01", grounded_clause_ids={"K1"})

    def test_bad_as_of_raises(self):
        with self.assertRaises(CalculationError):
            compute_exit_cost(self.KR, as_of="01-03-2027")


def date_stub():
    from datetime import date

    return date(2027, 3, 1)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules_book(jurisdiction="KR")
        self.statutes = load_statutes(jurisdiction="KR")
        self.us_rules = load_rules_book(jurisdiction="US")
        self.us_statutes = load_statutes(jurisdiction="US")
        self.report_en = pipeline.run_demo_scan("cloudnote_en", as_of="2027-03-01")
        self.report_kr = pipeline.run_demo_scan("harunote_kr", as_of="2027-03-01")

    def _status(self, report):
        return {r["rule_id"]: r["status"] for r in report["audit"]["rules"]}

    def test_default_jurisdiction_is_us_and_kr_is_a_preset(self):
        self.assertEqual(load_rules_book()["jurisdiction"], "US")
        self.assertEqual(load_statutes()["jurisdiction"], "US")
        self.assertEqual(available_jurisdictions(), ["KR", "US"])
        self.assertEqual(self.rules["jurisdiction"], "KR")
        self.assertEqual(self.statutes["jurisdiction"], "KR")
        self.assertEqual(len(self.us_rules["rules"]), 8)
        self.assertEqual(len(self.us_statutes["entries"]), 8)
        with self.assertRaises(ValueError):
            load_rules_book(jurisdiction="JP")

    def test_english_demo_four_state_summary(self):
        self.assertEqual(self.report_en["jurisdiction"], "US")
        self.assertEqual(self.report_en["jurisdiction_label"], "US · FTC")
        self.assertEqual(self.report_en["audit"]["jurisdiction"], "US")
        self.assertEqual(
            self.report_en["audit"]["summary"],
            {"present_valid": 4, "potentially_invalid": 1, "missing": 1, "unverified": 0, "hold": 2},
        )
        st = self._status(self.report_en)
        self.assertEqual(st["US_CANCELLATION_MECHANISM"], "missing")
        self.assertEqual(st["US_AUTO_RENEWAL_DISCLOSURE"], "present_valid")
        self.assertEqual(st["US_LIABILITY_TERMINATION"], "potentially_invalid")
        self.assertEqual(st["US_EARLY_TERMINATION_FEE_DISCLOSURE"], "present_valid")
        self.assertEqual(st["US_REFUND_POLICY"], "present_valid")
        self.assertEqual(st["US_BUSINESS_IDENTITY"], "present_valid")
        self.assertEqual(st["US_PRECHARGE_REMINDER"], "hold")
        self.assertEqual(st["US_STATE_AUTO_RENEWAL"], "hold")
        labels = {r["rule_id"]: r["status_label"] for r in self.report_en["audit"]["rules"]}
        self.assertEqual(labels["US_CANCELLATION_MECHANISM"], "Missing")
        self.assertEqual(labels["US_AUTO_RENEWAL_DISCLOSURE"], "Present")
        self.assertEqual(labels["US_LIABILITY_TERMINATION"], "Suspect")
        self.assertEqual(labels["US_PRECHARGE_REMINDER"], "Hold")
        # the missing rule carries the ROSCA §4(3) hook and an explicit Hold carries no statute card
        cancel = [r for r in self.report_en["audit"]["rules"] if r["rule_id"] == "US_CANCELLATION_MECHANISM"][0]
        self.assertEqual([s["id"] for s in cancel["statutes"]], ["US_ROSCA_4", "US_ROSCA_5"])
        self.assertTrue(cancel["statutes"][0]["quote_prongs"][2].startswith("(3) provides simple mechanisms"))
        hold = [r for r in self.report_en["audit"]["rules"] if r["rule_id"] == "US_PRECHARGE_REMINDER"][0]
        self.assertEqual(hold["statutes"], [])
        self.assertIn("vacated", hold["reason"].lower())

    def test_us_preset_carries_the_required_status_badges(self):
        badges = [b["text"] for b in self.report_en["audit"]["law_status_badges"]]
        self.assertEqual(
            badges,
            [
                "16 CFR Part 425 restored (2026-02-12) — prenotification plans only",
                "2024 Click-to-Cancel rule: VACATED (8th Cir. 2025-07-08)",
                "ANPRM 91 FR 12318 (no final rule yet)",
            ],
        )
        self.assertEqual(self.report_kr["audit"]["law_status_badges"], [])
        # a vacated rule is never attached to a rule as a duty
        for rule in self.us_rules["rules"]:
            self.assertNotIn("US_CFR_425_2024_VACATED", rule["statute_ids"])
            self.assertNotIn("US_CFR_425_CURRENT", rule["statute_ids"])
            text = " ".join(str(rule.get(k) or "") for k in ("title", "present_reason", "risk_reason", "impact", "hold_reason"))
            lowered = text.lower()
            self.assertNotIn("illegal", lowered, rule["rule_id"])
            if "click-to-cancel" in lowered:
                self.assertIn("vacated", lowered, rule["rule_id"])

    def test_us_statute_snapshot_is_the_eight_verified_entries(self):
        expected = {
            "US_FTC_ACT_5A1", "US_ROSCA_4", "US_ROSCA_5", "US_ROSCA_SCOPE",
            "US_CFR_425_CURRENT", "US_CFR_425_2024_VACATED", "US_CFR_425_RESTORE_2026", "US_CFR_425_ANPRM_2026",
        }
        self.assertEqual(set(self.us_statutes["entries"].keys()), expected)
        for sid, entry in self.us_statutes["entries"].items():
            self.assertTrue(verify_quote(entry["quote"], entry["source_text"], min_chars=8)["verified"], sid)
        e = self.us_statutes["entries"]
        self.assertIn("unfair or deceptive acts or practices", e["US_FTC_ACT_5A1"]["quote"])
        self.assertIn("15 U.S.C. § 45(a)(1)", e["US_FTC_ACT_5A1"]["citation"])
        self.assertIn("negative option feature", e["US_ROSCA_4"]["quote"])
        self.assertIn("15 U.S.C. § 8403", e["US_ROSCA_4"]["citation"])
        self.assertIn("15 U.S.C. § 8404", e["US_ROSCA_5"]["citation"])
        self.assertIn("VACATED", e["US_CFR_425_2024_VACATED"]["status"])
        self.assertIn("prenotification", e["US_CFR_425_CURRENT"]["status"])
        self.assertIn("ANPRM only", e["US_CFR_425_ANPRM_2026"]["status"])

    def test_korean_demo_shows_all_four_states(self):
        self.assertEqual(self.report_kr["jurisdiction"], "KR")
        self.assertEqual(self.report_kr["audit"]["jurisdiction"], "KR")
        self.assertEqual(
            self.report_kr["audit"]["summary"],
            {"present_valid": 2, "potentially_invalid": 4, "missing": 1, "unverified": 1},
        )
        st = self._status(self.report_kr)
        self.assertEqual(st["PRIVACY_THIRD_PARTY"], "unverified")
        privacy = [r for r in self.report_kr["audit"]["rules"] if r["rule_id"] == "PRIVACY_THIRD_PARTY"][0]
        self.assertIsNone(privacy["evidence_clause"])
        self.assertEqual(privacy["dropped_candidates"][0]["id"], "K9")
        self.assertEqual(privacy["dropped_candidates"][0]["reason"], "not_found")

    def test_every_statute_quote_is_verified_against_its_snapshot(self):
        for report, expected_source, prefix in (
            (self.report_en, "snapshot:official US sources", "US_"),
            (self.report_kr, "snapshot:law.go.kr", None),
        ):
            for rule in report["audit"]["rules"]:
                for st in rule["statutes"]:
                    self.assertTrue(st["verified"], f"{st['id']} failed verification")
                    self.assertEqual(st["source"], expected_source)
                    self.assertTrue(st["quote"])
                    if prefix is not None:
                        self.assertTrue(st["id"].startswith(prefix), st["id"])
        # US rules cite only US entries; KR rules cite only KR entries
        for rule in self.us_rules["rules"]:
            for sid in rule.get("statute_ids", []):
                self.assertIn(sid, self.us_statutes["entries"], rule["rule_id"])
        for rule in self.rules["rules"]:
            for sid in rule.get("statute_ids", []):
                self.assertIn(sid, self.statutes["entries"], rule["rule_id"])
                self.assertFalse(sid.startswith("US_"))

    def test_tampered_snapshot_fails_verification(self):
        bad = json.loads(json.dumps(self.statutes))
        bad["entries"]["TERMS_8"]["quote"] = "이 문장은 어느 법률에도 존재하지 않습니다."
        st = resolve_statute("TERMS_8", bad)
        self.assertFalse(st["verified"])

    def test_missing_snapshot_entry_is_unverified(self):
        st = resolve_statute("NOPE", self.statutes)
        self.assertFalse(st["verified"])
        self.assertEqual(st["reason"], "no_snapshot")

    def test_tavily_can_confirm_or_fail_live(self):
        class FakeTavily:
            def __init__(self, content):
                self.content = content
                self.queries = []
                self.domain_calls = []

            def search(self, query, max_results=5, include_domains=None):
                self.queries.append(query)
                self.domain_calls.append(list(include_domains or []))
                return [{"title": "law", "url": "https://example.test/law", "content": self.content}]

        quote = self.statutes["entries"]["TERMS_8"]["quote"]
        fake = FakeTavily("… " + quote + " …")
        ok = resolve_statute("TERMS_8", self.statutes, tavily=fake, query="q", include_domains=["law.go.kr"])
        self.assertTrue(ok["verified"])
        self.assertTrue(ok["source"].startswith("tavily:https://example.test/law"))
        self.assertTrue(ok["live_search"]["confirmed"])
        # the domain whitelist is actually handed to Tavily as include_domains
        self.assertEqual(fake.domain_calls, [["law.go.kr"]])
        self.assertEqual(ok["live_search"]["include_domains"], ["law.go.kr"])

        miss = resolve_statute("TERMS_8", self.statutes, tavily=FakeTavily("unrelated snippet"), query="q")
        self.assertTrue(miss["verified"])  # snapshot still verifies
        self.assertFalse(miss["live_search"]["confirmed"])
        self.assertEqual(miss["source"], "snapshot:law.go.kr")

        class Broken:
            def search(self, query, max_results=5, include_domains=None):
                raise RuntimeError("network down")

        broken = resolve_statute("TERMS_8", self.statutes, tavily=Broken())
        self.assertTrue(broken["verified"])
        self.assertFalse(broken["live_search"]["checked"])

    def test_tavily_live_search_is_restricted_to_official_domains(self):
        seen = []

        class RecordingTavily:
            def search(self, query, max_results=5, include_domains=None):
                seen.append(list(include_domains or []))
                return []

        rec = RecordingTavily()
        audit_terms(self.report_en["clauses"], self.us_rules, self.us_statutes, tavily=rec)
        self.assertTrue(seen)
        for domains in seen:
            self.assertEqual(domains, adapters.OFFICIAL_DOMAINS["US"])
        self.assertIn("ftc.gov", seen[0])
        self.assertIn("ecfr.gov", seen[0])
        self.assertIn("law.cornell.edu", seen[0])
        self.assertNotIn("law.go.kr", seen[0])

        seen.clear()
        audit_terms(self.report_kr["clauses"], self.rules, self.statutes, tavily=rec)
        self.assertTrue(seen)
        for domains in seen:
            self.assertEqual(domains, adapters.OFFICIAL_DOMAINS["KR"])
        self.assertIn("law.go.kr", seen[0])
        self.assertIn("ftc.go.kr", seen[0])

    def test_audit_exposes_live_search_domains(self):
        self.assertEqual(
            self.report_en["audit"]["live_search_domains"],
            ["ftc.gov", "ecfr.gov", "uscode.house.gov", "law.cornell.edu", "federalregister.gov", "ca8.uscourts.gov"],
        )
        self.assertEqual(
            self.report_kr["audit"]["live_search_domains"],
            ["law.go.kr", "moleg.go.kr", "ftc.go.kr", "kca.go.kr"],
        )
        self.assertFalse(self.report_en["audit"]["live_search_enabled"])
        self.assertFalse(self.report_kr["audit"]["live_search_enabled"])
        # demo runs make no live query — every statute card says so
        for rule in self.report_en["audit"]["rules"]:
            for st in rule["statutes"]:
                self.assertIsNone(st["live_search"])

    def test_audit_on_handcrafted_clauses(self):
        clauses = [
            {"id": "K1", "topic": "termination_fee", "quote": "위약금으로 잔여 요금의 30%를 지급하여야 한다.", "ref": "제1조", "verification": {"verified": True}},
            {"id": "K2", "topic": "privacy_third_party", "quote": "지어낸 개인정보 조항입니다.", "ref": "제2조", "verification": {"verified": False, "reason": "not_found"}},
        ]
        out = audit_terms(clauses, self.rules, self.statutes)
        statuses = {r["rule_id"]: r["status"] for r in out["rules"]}
        self.assertEqual(statuses["PENALTY"], "potentially_invalid")
        self.assertEqual(statuses["PRIVACY_THIRD_PARTY"], "unverified")
        self.assertEqual(statuses["WITHDRAWAL_RIGHT"], "missing")
        self.assertEqual(out["summary"]["present_valid"], 0)


class AdapterTests(unittest.TestCase):
    def test_nebius_requires_key(self):
        client = adapters.NebiusClient("")
        self.assertFalse(client.configured)
        with self.assertRaises(adapters.MissingApiKeyError):
            client.chat([{"role": "user", "content": "hi"}])

    def test_nebius_request_shape_and_response_parsing(self):
        calls = []

        def transport(method, url, headers, payload, timeout):
            calls.append({"method": method, "url": url, "headers": headers, "payload": payload})
            return 200, {"choices": [{"message": {"content": '{"claims": []}'}}]}

        client = adapters.NebiusClient("test-key-value", transport=transport)
        out = client.chat([{"role": "user", "content": "hello"}], max_tokens=128)
        self.assertEqual(out, '{"claims": []}')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["url"], "https://api.tokenfactory.nebius.com/v1/chat/completions")
        self.assertEqual(calls[0]["payload"]["model"], "nvidia/Nemotron-3.5-Super-VL")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer test-key-value")
        self.assertEqual(calls[0]["payload"]["messages"][0]["content"], "hello")

    def test_nebius_error_does_not_leak_key(self):
        secret = "".join(["sk-", "super-secret-key-1234567890"])

        def transport(method, url, headers, payload, timeout):
            return 401, {"error": {"message": "invalid api key"}}

        client = adapters.NebiusClient(secret, transport=transport)
        with self.assertRaises(adapters.AdapterError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("401", str(ctx.exception))

    def test_parse_json_block_handles_fences_and_garbage(self):
        self.assertEqual(adapters.parse_json_block('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(adapters.parse_json_block('prefix {"b": [1,2]} suffix'), {"b": [1, 2]})
        with self.assertRaises(adapters.AdapterError):
            adapters.parse_json_block("no json here")
        with self.assertRaises(adapters.AdapterError):
            adapters.parse_json_block("")

    def test_build_user_content_rejects_non_data_urls(self):
        with self.assertRaises(adapters.AdapterError):
            adapters.build_user_content("text", ["https://example.com/x.png"])
        parts = adapters.build_user_content("text", ["data:image/png;base64,AAAA"])
        self.assertEqual(parts[0]["type"], "text")
        self.assertEqual(parts[1]["image_url"]["url"], "data:image/png;base64,AAAA")

    def test_extraction_helpers_parse_model_output(self):
        responses = [
            {"claims": [{"id": "C1", "text": "Cancel anytime, free.", "box": [1, 2, 3, 4], "topic": "termination"}]},
            {"clauses": [{"id": "K1", "ref": "§4", "page": 1, "quote": "early termination fee", "topic": "termination_fee"}]},
            {"mismatches": [{"id": "M1", "claim": "C1", "clause": "K1", "kind": "contradiction", "severity": "high", "why": "x"}]},
        ]
        seen = []

        def transport(method, url, headers, payload, timeout):
            seen.append(payload)
            return 200, {"choices": [{"message": {"content": json.dumps(responses[len(seen) - 1])}}]}

        client = adapters.NebiusClient("k", transport=transport)
        claims = adapters.extract_claims(client, "Cancel anytime, free.", [])
        clauses = adapters.extract_clauses(client, "4. early termination fee", [])
        mismatches = adapters.propose_mismatches(client, claims, clauses)
        self.assertEqual(claims[0]["id"], "C1")
        self.assertEqual(clauses[0]["quote"], "early termination fee")
        self.assertEqual(mismatches[0]["claim"], "C1")
        self.assertEqual(len(seen), 3)

    def test_tavily_client(self):
        calls = []

        def transport(method, url, headers, payload, timeout):
            calls.append({"url": url, "payload": payload})
            return 200, {"results": [{"title": "t", "url": "https://law.go.kr/x", "content": "c"}]}

        t = adapters.TavilyClient("".join(["tv", "ly-test"]), transport=transport)
        out = t.search("약관법 제7조")
        self.assertEqual(out[0]["url"], "https://law.go.kr/x")
        self.assertEqual(calls[0]["url"], "https://api.tavily.com/search")
        self.assertEqual(calls[0]["payload"]["api_key"], "".join(["tv", "ly-test"]))
        self.assertEqual(calls[0]["payload"]["query"], "약관법 제7조")
        self.assertNotIn("include_domains", calls[0]["payload"])
        with self.assertRaises(adapters.MissingApiKeyError):
            adapters.TavilyClient("").search("q")

    def test_tavily_sends_include_domains_when_given(self):
        calls = []

        def transport(method, url, headers, payload, timeout):
            calls.append(payload)
            return 200, {"results": []}

        t = adapters.TavilyClient("test-client-key", transport=transport)
        t.search("q", include_domains=["law.go.kr", "ftc.go.kr"])
        self.assertEqual(calls[0]["include_domains"], ["law.go.kr", "ftc.go.kr"])
        t.search("q")
        self.assertNotIn("include_domains", calls[1])

    def test_nebius_telemetry_collects_usage_latency_and_cost(self):
        def transport(method, url, headers, payload, timeout):
            return 200, {
                "choices": [{"message": {"content": "{\"ok\": true}"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            }

        client = adapters.NebiusClient("test-key-value", transport=transport)
        self.assertEqual(client.telemetry()["calls"], 0)
        client.chat([{"role": "user", "content": "a"}])
        client.chat([{"role": "user", "content": "b"}])
        tel = client.telemetry()
        self.assertEqual(tel["calls"], 2)
        self.assertEqual(tel["usage_reported_calls"], 2)
        self.assertEqual(tel["prompt_tokens"], 2000)
        self.assertEqual(tel["completion_tokens"], 1000)
        # 2000 x $0.30/1M + 1000 x $0.90/1M = 0.0006 + 0.0009
        self.assertAlmostEqual(tel["estimated_cost_usd"], 0.0015, places=6)
        self.assertGreaterEqual(tel["latency_ms"], 0)
        self.assertEqual(tel["pricing_per_1m_usd"], {"input": 0.30, "output": 0.90})
        self.assertEqual(tel["model"], "nvidia/Nemotron-3.5-Super-VL")

    def test_nebius_telemetry_without_usage_still_counts_calls(self):
        def transport(method, url, headers, payload, timeout):
            return 200, {"choices": [{"message": {"content": "{}"}}]}

        client = adapters.NebiusClient("test-key-value", transport=transport)
        client.chat([{"role": "user", "content": "a"}])
        tel = client.telemetry()
        self.assertEqual(tel["calls"], 1)
        self.assertEqual(tel["usage_reported_calls"], 0)
        self.assertEqual(tel["prompt_tokens"], 0)
        self.assertEqual(tel["estimated_cost_usd"], 0.0)


class PipelineTests(unittest.TestCase):
    def test_cloudnote_en_report(self):
        rep = pipeline.run_demo_scan("cloudnote_en", as_of="2027-03-01")
        self.assertTrue(rep["recorded"])
        self.assertEqual(rep["mode"], "demo")
        self.assertEqual(rep["jurisdiction"], "US")
        self.assertEqual(rep["audit"]["jurisdiction"], "US")
        self.assertEqual(rep["stats"]["findings"], 3)
        self.assertEqual(rep["stats"]["confirmed_conflicts"], 1)
        self.assertEqual(rep["stats"]["possible_conflicts"], 2)
        self.assertEqual(rep["stats"]["insufficient_evidence"], 1)
        self.assertEqual(rep["stats"]["no_conflict"], 1)
        self.assertEqual(rep["stats"]["abstained"], 1)
        self.assertEqual(rep["stats"]["rejected"], 1)
        self.assertEqual(rep["stats"]["dropped_clauses"], 1)
        self.assertEqual([f["id"] for f in rep["findings"]], ["M1", "M2", "M3"])
        m1, m2, m3 = rep["findings"]
        self.assertEqual(m1["evidence_status"], evidence.STATUS_CONFIRMED)
        self.assertEqual(m1["evidence_label"], "CONFIRMED CONFLICT")
        self.assertEqual(m1["downgrades"], [])
        self.assertNotIn("severity", m1)
        # M2: a box off its own line is hidden, and the pair can only be POSSIBLE
        self.assertEqual(m2["evidence_status"], evidence.STATUS_POSSIBLE)
        self.assertIn("claim_location_unverified", m2["downgrades"])
        self.assertFalse(m2["claim_location_verified"])
        self.assertIsNone(m2["claim_box"])
        self.assertEqual(m2["claim_location_chip"], "Location unverified")
        # M3: the clause carves out an exception -> connected, not confirmed
        self.assertEqual(m3["evidence_status"], evidence.STATUS_POSSIBLE)
        self.assertIn("clause_has_exceptions", m3["downgrades"])
        for f in rep["findings"]:
            self.assertTrue(f["verification"]["verified"])
            self.assertTrue(f["verification"]["clause_quote_ok"])
            self.assertTrue(f["verification"]["claim_quote_ok"])
        # M4: hallucinated clause quote -> rejected by grounding, never a card
        self.assertEqual([r["id"] for r in rep["rejected"]], ["M4"])
        self.assertEqual(rep["rejected"][0]["clause"], "K12")
        self.assertIn("clause_not_found", rep["rejected"][0]["reason"])
        # M5: compatible pair -> NO CONFLICT FOUND (not a card)
        self.assertEqual([n["id"] for n in rep["no_conflict"]], ["M5"])
        self.assertEqual(rep["no_conflict"][0]["status"], evidence.STATUS_NO_CONFLICT)
        # M6: a real quote about another plan -> INSUFFICIENT EVIDENCE (no card)
        self.assertEqual([n["id"] for n in rep["insufficient_evidence"]], ["M6"])
        self.assertEqual(rep["insufficient_evidence"][0]["status"], evidence.STATUS_INSUFFICIENT)
        self.assertIn("product_plan_mismatch", rep["insufficient_evidence"][0]["reasons"])
        # recorded 3-read disagreement on the blurry footnote -> Abstaining
        cons = rep["consensus"]
        self.assertTrue(cons["enabled"])
        self.assertEqual(cons["reads"], 3)
        self.assertEqual(len(cons["abstained"]), 1)
        ab = cons["abstained"][0]
        self.assertEqual(ab["id"], "K13")
        self.assertEqual(ab["label"], "UNVERIFIED — Abstaining")
        self.assertEqual(ab["agreement"], "1/3")
        self.assertEqual(len(ab["variants"]), 3)
        self.assertEqual(rep["location_unverified"][0]["id"], "C4")
        self.assertEqual(rep["exit_cost"]["today"]["penalty"], 0)
        self.assertEqual(rep["exit_cost"]["mid_term"]["penalty"], 13.47)
        self.assertEqual(rep["exit_cost"]["as_of"], "2027-03-01")
        self.assertEqual(rep["notice"]["deadline"], "2027-03-15")
        self.assertEqual(rep["notice"]["locale"], "en")
        self.assertIn("Cancel anytime, free.", rep["notice"]["body"])
        self.assertIn("not legal advice", rep["notice"]["body"].lower())
        # US notice: federal law only, never Korean articles
        self.assertEqual(rep["notice"]["jurisdiction"], "US")
        self.assertIn("ROSCA §4", rep["notice"]["body"])
        self.assertIn("FTC Act §5", rep["notice"]["body"])
        self.assertIn("15 U.S.C. §8403", rep["notice"]["body"])
        self.assertNotIn("Korean law", rep["notice"]["body"])
        self.assertNotIn("lawful withdrawal", rep["notice"]["body"])
        self.assertIsNone(re.search(r"[\uac00-\ud7a3]", rep["notice"]["body"]))
        for g in rep["notice"]["grounds"]:
            if g["type"] == "statute":
                self.assertIn("U.S.C.", g["ref"])
                self.assertTrue(g["ref"].startswith("Restore Online Shoppers") or g["ref"].startswith("Federal Trade Commission Act"))
        statute_grounds = [g for g in rep["notice"]["grounds"] if g["type"] == "statute"]
        self.assertTrue(any("ROSCA" in g["ref"] and "§4" in g["ref"] for g in statute_grounds))
        self.assertTrue(any("FTC Act" in g["ref"] or "Federal Trade Commission Act" in g["ref"] for g in statute_grounds))

    def test_demo_report_telemetry_is_zero_live_calls(self):
        for demo_id in ("cloudnote_en", "harunote_kr"):
            rep = pipeline.run_demo_scan(demo_id, as_of="2027-03-01")
            tel = rep["telemetry"]
            self.assertEqual(tel["calls"], 0)
            self.assertEqual(tel["latency_ms"], 0)
            self.assertEqual(tel["prompt_tokens"], 0)
            self.assertEqual(tel["completion_tokens"], 0)
            self.assertEqual(tel["estimated_cost_usd"], 0.0)
            self.assertEqual(tel["model"], "nvidia/Nemotron-3.5-Super-VL")
            self.assertEqual(tel["source"], "none (recorded demo — no live inference call)")

    def test_harunote_kr_notice_keeps_korean_statutes(self):
        rep = pipeline.run_demo_scan("harunote_kr", as_of="2027-03-01")
        self.assertEqual(rep["jurisdiction"], "KR")
        self.assertEqual(rep["notice"]["jurisdiction"], "KR")
        self.assertIn("전자상거래", rep["notice"]["body"])
        self.assertIn("약관의 규제에 관한 법률", rep["notice"]["body"])
        self.assertNotIn("ROSCA", rep["notice"]["body"])
        self.assertNotIn("15 U.S.C.", rep["notice"]["body"])
        self.assertTrue(any(g["type"] == "statute" and "전자상거래" in g["ref"] for g in rep["notice"]["grounds"]))

    def test_harunote_kr_report(self):
        rep = pipeline.run_demo_scan("harunote_kr", as_of="2027-03-01")
        self.assertEqual(rep["stats"]["findings"], 2)
        self.assertEqual(rep["stats"]["confirmed_conflicts"], 1)
        self.assertEqual(rep["stats"]["possible_conflicts"], 1)
        self.assertEqual(rep["stats"]["clauses_verified"], 9)
        self.assertEqual(rep["findings"][0]["id"], "M1")
        self.assertEqual(rep["findings"][0]["evidence_status"], evidence.STATUS_CONFIRMED)
        self.assertEqual(rep["findings"][1]["id"], "M2")
        self.assertEqual(rep["findings"][1]["evidence_status"], evidence.STATUS_POSSIBLE)
        self.assertFalse(rep["consensus"]["enabled"])
        self.assertEqual(rep["exit_cost"]["mid_term"]["penalty"], 26730)
        self.assertEqual(rep["exit_cost"]["today"]["penalty"], 0)
        self.assertEqual(rep["notice"]["locale"], "ko")
        self.assertEqual(rep["notice"]["deadline"], "2027-03-15")
        self.assertIn("위약금", rep["notice"]["body"])
        self.assertTrue(any(g["type"] == "statute" for g in rep["notice"]["grounds"]))
        self.assertEqual(rep["jurisdiction"], "KR")
        self.assertEqual(rep["audit"]["jurisdiction"], "KR")

class PageFourTests(unittest.TestCase):
    def test_terms_are_six_pages_with_early_termination_fee_on_page_four(self):
        demo = pipeline.load_demo("cloudnote_en")
        pages = demo["terms"]["pages"]
        self.assertEqual([p["page"] for p in pages], [1, 2, 3, 4, 5, 6])
        by_num = {p["page"]: p["text"] for p in pages}
        self.assertIn("4.1 If you cancel before the end of your 12-month commitment", by_num[4])
        self.assertIn("30% of the remaining subscription fees", by_num[4])
        self.assertIn("4. Early Termination Fee", by_num[4])
        for num, text in by_num.items():
            if num != 4:
                self.assertNotIn("30% of the remaining subscription fees", text, f"page {num} must not hold §4.1")
        k4 = [k for k in demo["extraction"]["clauses"] if k["id"] == "K4"][0]
        self.assertEqual(k4["ref"], "§4.1")
        self.assertEqual(k4["page"], 4)
        self.assertIn(k4["quote"], by_num[4])

    def test_report_clause_pages_and_boxes_match_the_page_text(self):
        demo = pipeline.load_demo("cloudnote_en")
        pages = {p["page"]: p["text"] for p in demo["terms"]["pages"]}
        rep = pipeline.run_demo_scan("cloudnote_en", as_of="2027-03-01")
        m1 = rep["findings"][0]
        self.assertEqual(m1["id"], "M1")
        self.assertEqual(m1["clause_ref"], "§4.1")
        self.assertEqual(m1["clause_page"], 4)
        # the 15-second hook line "Page four says you'll pay 30%." matches the page data
        self.assertIn("30%", pages[4])
        for k in rep["clauses"]:
            if k["verification"]["verified"]:
                self.assertIn(k["quote"], pages[k["page"]], f"{k['id']} quote is not printed on page {k['page']}")
                self.assertTrue(k["verification"]["location_verified"], f"{k['id']} box must snap to its page line band")
                self.assertIsNotNone(k["box"])
                x0, y0, x1, y1 = k["box"]
                self.assertTrue(0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000)
            else:
                self.assertEqual(k["id"], "K12")
        self.assertEqual([k["page"] for k in rep["clauses"] if k["id"] == "K6"], [5])
        self.assertEqual([k["page"] for k in rep["clauses"] if k["id"] == "K3"], [3])
        self.assertEqual(rep["consensus"]["abstained"][0]["page"], 6)

    def test_every_grounded_quote_is_a_real_substring_of_the_source(self):
        for demo_id in ("cloudnote_en", "harunote_kr"):
            demo = pipeline.load_demo(demo_id)
            rep = pipeline.run_demo_scan(demo_id, as_of="2027-03-01")
            screen_text = demo["screen"]["text"]
            terms_text = "\n\n".join(p["text"] for p in demo["terms"]["pages"])
            for c in rep["claims"]:
                self.assertIn(c["text"], screen_text, f"{demo_id} claim {c['id']} not verbatim")
                self.assertTrue(c["verification"]["verified"], f"{demo_id} claim {c['id']} unverified")
            for k in rep["clauses"]:
                if k["verification"]["verified"]:
                    self.assertIn(k["quote"], terms_text, f"{demo_id} clause {k['id']} not verbatim")
            for f in rep["findings"]:
                if f["claim_box"] is not None:
                    x0, y0, x1, y1 = f["claim_box"]
                    self.assertTrue(0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000)
                x0, y0, x1, y1 = f["clause_box"]
                self.assertTrue(0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000)

    def test_notice_only_cites_verified_grounds(self):
        rep = pipeline.run_demo_scan("harunote_kr", as_of="2027-03-01")
        demo = pipeline.load_demo("harunote_kr")
        terms_text = "\n\n".join(p["text"] for p in demo["terms"]["pages"])
        for g in rep["notice"]["grounds"]:
            self.assertTrue(verify_quote(g["quote"], terms_text)["verified"] or g["type"] == "statute")
        self.assertFalse(any("별도 동의" in g["quote"] for g in rep["notice"]["grounds"]))

    def test_unknown_demo_and_bad_as_of(self):
        with self.assertRaises(pipeline.NotFoundError):
            pipeline.run_demo_scan("does_not_exist")
        with self.assertRaises(pipeline.NotFoundError):
            pipeline.run_demo_scan("../cloudnote_en")
        with self.assertRaises(pipeline.BadRequestError):
            pipeline.run_demo_scan("cloudnote_en", as_of="not-a-date")

    def test_tampered_extraction_is_demoted_by_the_pipeline(self):
        demo = pipeline.load_demo("cloudnote_en")
        extraction = json.loads(json.dumps(demo["extraction"]))
        extraction["clauses"][3]["quote"] = extraction["clauses"][3]["quote"].replace("30%", "50%")  # K4
        extraction["claims"][0]["text"] = "Cancel anytime, no fee ever"  # C1
        extraction["claims"][1]["box"] = [150, 230, 820, 5000]  # C2 bad box
        report = pipeline._build_report(
            scan_id="cg-test",
            mode="demo",
            recorded=True,
            demo_id="cloudnote_en",
            locale="en",
            service=demo["service"],
            screen_doc=demo["screen"],
            terms_doc=demo["terms"],
            claims_raw=extraction["claims"],
            clauses_raw=extraction["clauses"],
            mismatch_candidates=extraction["mismatch_candidates"],
            contract=None,
            as_of=date_stub(),
        )
        # K4's altered quote can no longer ground M1, so nothing is confirmed.
        self.assertEqual([f["id"] for f in report["findings"]], ["M2", "M3"])
        self.assertEqual(report["stats"]["confirmed_conflicts"], 0)
        self.assertEqual(report["stats"]["possible_conflicts"], 2)
        self.assertEqual(len(report["rejected"]), 3)
        reasons = {r["id"]: r["reason"] for r in report["rejected"]}
        self.assertIn("clause_not_found", reasons["M1"])  # K4 quote altered -> ungrounded
        self.assertIn("claim_not_found", reasons["M1"])   # C1 text altered -> not on screen
        self.assertIn("claim_not_found", reasons["M6"])   # M6 pairs C1 with K14
        self.assertIn("clause_not_found", reasons["M4"])
        # the out-of-bounds box is hidden (location unverified), not trusted
        c2 = [c for c in report["claims"] if c["id"] == "C2"][0]
        self.assertTrue(c2["verification"]["verified"])
        self.assertFalse(c2["verification"]["location_verified"])
        self.assertIsNone(c2["box"])
        self.assertEqual(c2["verification"]["location_chip"], "Location unverified")
        m3 = [f for f in report["findings"] if f["id"] == "M3"][0]
        self.assertIn("claim_location_unverified", m3["downgrades"])
        self.assertEqual(report["stats"]["clauses_verified"], 11)
        self.assertEqual(report["stats"]["claims_verified"], 3)
        penalty_rule = [r for r in report["audit"]["rules"] if r["rule_id"] == "US_EARLY_TERMINATION_FEE_DISCLOSURE"][0]
        self.assertEqual(penalty_rule["status"], "unverified")
        self.assertEqual(report["jurisdiction"], "US")
        self.assertIsNone(report["exit_cost"])  # contract absent
        self.assertEqual(report["notice"]["deadline"], "2027-03-15")

    def test_live_without_key_is_configuration_error(self):
        with self.assertRaises(pipeline.ConfigurationError):
            pipeline.run_live_scan(
                {"screen": {"text": "Cancel anytime"}, "terms": {"text": "Terms"}}, env={}
            )

    def test_live_scan_with_fake_transport(self):
        terms_text = (
            "4.1 If you cancel before the end of your 12-month commitment, an early termination fee "
            "equal to 30% of the remaining subscription fees for the rest of the commitment term will be charged."
        )
        calls = []

        def transport(method, url, headers, payload, timeout):
            calls.append({"url": url, "payload": payload})
            system = payload["messages"][0]["content"]
            if "List every promise" in system:
                content = json.dumps({"claims": [
                    {"id": "C1", "text": "Cancel anytime, free.", "box": [100, 500, 600, 560], "topic": "termination",
                     "product_name": "Test Service", "plan_name": "Pro", "price": "$10 / month",
                     "applies_to": "Test Service Pro subscribers"},
                ]})
            elif "extract clauses" in system:
                content = json.dumps({"effective_date": "2027-01-01", "clauses": [
                    {"id": "K4", "ref": "§4.1", "page": 1, "quote": "an early termination fee equal to 30% of the remaining subscription fees", "topic": "termination_fee", "box": [50, 100, 950, 200],
                     "applies_to": "Test Service Pro subscribers", "exceptions": [], "effective_date": "2027-01-01"},
                ]})
            else:
                content = json.dumps({"mismatches": [
                    {"id": "M1", "claim": "C1", "clause": "K4", "kind": "contradiction", "why": "Screen says free, terms charge 30%."},
                ]})
            return 200, {"choices": [{"message": {"content": "```json\n" + content + "\n```"}}]}

        env = {"NEBIUS_API_KEY": "test-key", "TAVILY_API_KEY": ""}
        report = pipeline.run_live_scan(
            {
                "mode": "live",
                "locale": "en",
                "service_name": "Test Service",
                "screen": {"text": "Cancel anytime, free."},
                "terms": {"text": terms_text},
                "contract": {"monthly_fee": 10, "currency": "USD", "contract_months": 12, "penalty_rate": 0.3, "withdrawal_window_days": 7, "elapsed_days": 30},
                "as_of": "2027-03-01",
            },
            env=env,
            transport=transport,
        )
        self.assertFalse(report["recorded"])
        self.assertEqual(report["mode"], "live")
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(c["url"] == adapters.NEBIUS_ENDPOINT for c in calls))
        self.assertTrue(all(c["payload"]["model"] == "nvidia/Nemotron-3.5-Super-VL" for c in calls))
        self.assertEqual(report["stats"]["findings"], 1)
        self.assertEqual(report["findings"][0]["clause"], "K4")
        self.assertEqual(report["findings"][0]["evidence_status"], evidence.STATUS_CONFIRMED)
        self.assertFalse(report["consensus"]["enabled"])
        self.assertEqual(report["exit_cost"]["mid_term"]["penalty"], 27.0)  # 9 * 10 * 0.3
        self.assertTrue(report["notice"]["body"])

    def test_live_scan_report_carries_measured_telemetry(self):
        terms_text = (
            "4.1 If you cancel before the end of your 12-month commitment, an early termination fee "
            "equal to 30% of the remaining subscription fees for the rest of the commitment term will be charged."
        )

        def transport(method, url, headers, payload, timeout):
            system = payload["messages"][0]["content"]
            if "List every promise" in system:
                content = json.dumps({"claims": [
                    {"id": "C1", "text": "Cancel anytime, free.", "topic": "termination",
                     "product_name": "Test Service", "applies_to": "Test Service Pro subscribers"},
                ]})
            elif "extract clauses" in system:
                content = json.dumps({"effective_date": "2027-01-01", "clauses": [
                    {"id": "K4", "ref": "§4.1", "page": 1,
                     "quote": "an early termination fee equal to 30% of the remaining subscription fees",
                     "topic": "termination_fee", "applies_to": "Test Service Pro subscribers",
                     "exceptions": [], "effective_date": "2027-01-01"},
                ]})
            else:
                content = json.dumps({"mismatches": [
                    {"id": "M1", "claim": "C1", "clause": "K4", "kind": "contradiction", "why": "screen free, terms 30%"},
                ]})
            return 200, {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            }

        rep = pipeline.run_live_scan(
            {
                "mode": "live",
                "locale": "en",
                "screen": {"text": "Cancel anytime, free."},
                "terms": {"text": terms_text},
                "as_of": "2027-03-01",
            },
            env={"NEBIUS_API_KEY": "test-key"},
            transport=transport,
        )
        self.assertFalse(rep["recorded"])
        self.assertEqual(rep["stats"]["findings"], 1)
        tel = rep["telemetry"]
        self.assertEqual(tel["calls"], 3)
        self.assertEqual(tel["usage_reported_calls"], 3)
        self.assertEqual(tel["prompt_tokens"], 300)
        self.assertEqual(tel["completion_tokens"], 150)
        # $0.30 / 1M input, $0.90 / 1M output for nvidia/Nemotron-3.5-Super-VL
        expected_cost = round(300 * 0.30 / 1_000_000 + 150 * 0.90 / 1_000_000, 6)
        self.assertEqual(tel["estimated_cost_usd"], expected_cost)
        self.assertGreaterEqual(tel["latency_ms"], 0)
        self.assertEqual(tel["source"], "measured")
        self.assertEqual(tel["pricing_per_1m_usd"], {"input": 0.30, "output": 0.90})

    def test_live_image_only_scan_grounds_against_the_model_transcript(self):
        transcript_terms = (
            "4.1 If you cancel before the end of your 12-month commitment, an early termination fee "
            "equal to 30% of the remaining subscription fees for the rest of the commitment term will be charged."
        )

        def transport(method, url, headers, payload, timeout):
            system = payload["messages"][0]["content"]
            if "List every promise" in system:
                content = json.dumps({
                    "screen_text": "CloudNote\nCancel anytime, free.",
                    "claims": [{"id": "C1", "text": "Cancel anytime, free.", "topic": "termination",
                                "product_name": "CloudNote Pro", "applies_to": "CloudNote Pro subscribers"}],  # no box when reading text-only
                })
            elif "extract clauses" in system:
                content = json.dumps({
                    "transcript": "[PAGE 1]\n" + transcript_terms,
                    "effective_date": "2027-01-01",
                    "clauses": [{"id": "K4", "ref": "§4.1", "page": 1, "topic": "termination_fee",
                                 "applies_to": "CloudNote Pro subscribers", "exceptions": [], "effective_date": "2027-01-01",
                                 "quote": "an early termination fee equal to 30% of the remaining subscription fees"}],
                })
            else:
                content = json.dumps({"mismatches": [
                    {"id": "M1", "claim": "C1", "clause": "K4", "kind": "contradiction", "why": "x"}
                ]})
            return 200, {"choices": [{"message": {"content": content}}]}

        report = pipeline.run_live_scan(
            {
                "mode": "live",
                "screen": {"images": ["data:image/png;base64,AAAA"]},
                "terms": {"images": ["data:image/png;base64,BBBB"]},
            },
            env={"NEBIUS_API_KEY": "test-key"},
            transport=transport,
        )
        self.assertEqual(report["verification_basis"], "model_transcript")
        self.assertEqual(report["stats"]["findings"], 1)
        self.assertEqual(report["findings"][0]["evidence_status"], evidence.STATUS_CONFIRMED)
        self.assertEqual(len(report["documents"]["terms"]["pages"]), 1)
        self.assertEqual(report["documents"]["terms"]["pages"][0]["page"], 1)
        self.assertEqual(report["documents"]["terms"]["pages"][0]["text"], transcript_terms)
        self.assertEqual(report["documents"]["terms"]["effective"], "2027-01-01")
        self.assertIn("Cancel anytime, free.", report["documents"]["screen"]["text"])
        self.assertEqual(report["exit_cost"], None)  # no contract supplied
        self.assertTrue(report["notice"]["body"])

    def test_live_triple_read_agrees_or_abstains(self):
        terms_text = (
            "4.1 If you cancel before the end of your 12-month commitment, an early termination fee "
            "equal to 30% of the remaining subscription fees for the rest of the commitment term will be charged.\n"
            "11. A footnote in print too small to scan."
        )
        calls = []

        def transport(method, url, headers, payload, timeout):
            calls.append(payload)
            system = payload["messages"][0]["content"]
            n = len(calls)
            if "List every promise" in system:
                content = json.dumps({"claims": [
                    {"id": "C1", "text": "Cancel anytime, free.", "topic": "termination",
                     "product_name": "Test Service", "applies_to": "Test Service Pro subscribers"},
                ]})
            elif "extract clauses" in system:
                read_no = (n - 4) % 3  # 3 independent terms reads
                blurry = [
                    "Early-termination relief may be granted after the promotional period.",
                    "Early-termination relief is waived after the promotional period.",
                    "Early-termination relief is waived after the promotional period.",
                ][read_no]
                content = json.dumps({"effective_date": "2027-01-01", "clauses": [
                    {"id": "K4", "ref": "§4.1", "page": 1, "topic": "termination_fee",
                     "quote": "an early termination fee equal to 30% of the remaining subscription fees",
                     "applies_to": "Test Service Pro subscribers", "exceptions": [], "effective_date": "2027-01-01"},
                    {"id": "K9", "ref": "§11", "page": 1, "topic": "other", "quote": blurry,
                     "applies_to": "Test Service Pro subscribers", "exceptions": [], "effective_date": "2027-01-01"},
                ]})
            else:
                content = json.dumps({"mismatches": [
                    {"id": "M1", "claim": "C1", "clause": "K4", "kind": "contradiction", "why": "screen free, terms 30%"},
                ]})
            return 200, {"choices": [{"message": {"content": content}}]}

        report = pipeline.run_live_scan(
            {
                "mode": "live",
                "triple_read": True,
                "screen": {"text": "Cancel anytime, free."},
                "terms": {"text": terms_text},
                "as_of": "2027-03-01",
            },
            env={"NEBIUS_API_KEY": "test-key"},
            transport=transport,
        )
        self.assertEqual(len(calls), 7)  # 3 screen reads + 3 terms reads + 1 pair pass
        self.assertTrue(report["triple_read"])
        cons = report["consensus"]
        self.assertTrue(cons["enabled"])
        self.assertEqual(cons["reads"], 3)
        self.assertEqual(cons["agreed"]["clauses"], 1)  # K4 agreed 3/3
        self.assertEqual(len(cons["abstained"]), 1)
        ab = cons["abstained"][0]
        self.assertEqual(ab["id"], "K9")
        self.assertEqual(ab["label"], "UNVERIFIED — Abstaining")
        self.assertEqual(ab["agreement"], "2/3")
        self.assertEqual(ab["reason"], "reads_disagree")
        # the abstained quote is never in the grounded clause set or a finding
        self.assertNotIn("K9", [k["id"] for k in report["clauses"]])
        self.assertEqual(report["stats"]["abstained"], 1)
        self.assertEqual(report["stats"]["findings"], 1)
        self.assertEqual(report["findings"][0]["evidence_status"], evidence.STATUS_CONFIRMED)

    def test_live_upstream_error_maps_to_502(self):
        def transport(method, url, headers, payload, timeout):
            return 500, {"error": {"message": "boom"}}

        with self.assertRaises(pipeline.PipelineError) as ctx:
            pipeline.run_live_scan(
                {"screen": {"text": "x" * 20}, "terms": {"text": "y" * 20}},
                env={"NEBIUS_API_KEY": "k"},
                transport=transport,
            )
        self.assertEqual(ctx.exception.status, 502)
        self.assertEqual(ctx.exception.code, "upstream_error")

    def test_live_requires_both_sides(self):
        with self.assertRaises(pipeline.BadRequestError):
            pipeline.run_live_scan({"screen": {"text": ""}, "terms": {"text": "terms"}}, env={"NEBIUS_API_KEY": "k"})
        with self.assertRaises(pipeline.BadRequestError):
            pipeline.run_live_scan({"screen": {"images": ["http://x/y.png"]}, "terms": {"text": "terms"}}, env={"NEBIUS_API_KEY": "k"})


class ApiTests(unittest.TestCase):
    def setUp(self):
        api.reset_rate_limits()

    def test_status(self):
        res = _json_request("GET", "/api/status")
        self.assertEqual(res["status"], 200)
        body = _decode(res)
        self.assertTrue(body["ok"])
        self.assertEqual(body["model"]["id"], "nvidia/Nemotron-3.5-Super-VL")
        self.assertFalse(body["live"]["configured"])
        self.assertEqual({d["id"] for d in body["demos"]}, {"cloudnote_en", "harunote_kr"})

    def test_status_never_echoes_keys(self):
        res = _json_request("GET", "/api/status", env={"NEBIUS_API_KEY": "secret-nebius-xyz", "TAVILY_API_KEY": "secret-tavily-abc", "CLAUSE_GAP_RATE_LIMIT": "0"})
        self.assertNotIn(b"secret-nebius-xyz", res["body"])
        self.assertNotIn(b"secret-tavily-abc", res["body"])
        body = _decode(res)
        self.assertTrue(body["live"]["configured"])
        self.assertTrue(body["live"]["tavily"])

    def test_scan_demo_endpoints(self):
        for demo_id, expected_findings in (("cloudnote_en", 3), ("harunote_kr", 2)):
            res = _json_request("POST", "/api/scan", {"demo_id": demo_id, "as_of": "2027-03-01"})
            self.assertEqual(res["status"], 200)
            body = _decode(res)
            self.assertTrue(body["ok"])
            self.assertEqual(body["report"]["stats"]["findings"], expected_findings)
            self.assertEqual(res["headers"]["Cache-Control"], "no-store")

    def test_scan_errors(self):
        res = _json_request("POST", "/api/scan", {"demo_id": "nope"})
        self.assertEqual(res["status"], 404)
        self.assertEqual(_decode(res)["error"]["code"], "not_found")

        res = _json_request("POST", "/api/scan", {"screen": {"text": "a"}, "terms": {"text": "b"}})
        self.assertEqual(res["status"], 503)
        self.assertEqual(_decode(res)["error"]["code"], "not_configured")

        bad = api.handle("POST", "/api/scan", {}, {}, b"{not json", dict(BASE_ENV))
        self.assertEqual(bad["status"], 400)
        self.assertEqual(_decode(bad)["error"]["code"], "bad_request")

        res = api.handle("GET", "/api/scan", {}, {}, b"", dict(BASE_ENV))
        self.assertEqual(res["status"], 405)

    def test_calculate_endpoint_matches_python_calculator(self):
        res = _json_request("POST", "/api/calculate", {"demo_id": "harunote_kr", "month": 3})
        self.assertEqual(res["status"], 200)
        result = _decode(res)["result"]
        self.assertEqual(result["penalty"], 26730)
        self.assertEqual(result["remaining_months"], 9)

        res0 = _json_request("POST", "/api/calculate", {"demo_id": "cloudnote_en", "month": 0})
        self.assertEqual(_decode(res0)["result"]["penalty"], 0)

        res_bad = _json_request("POST", "/api/calculate", {"demo_id": "harunote_kr", "month": 99})
        self.assertEqual(res_bad["status"], 400)

        res_live = _json_request("POST", "/api/calculate", {"contract": {"monthly_fee": 1000, "currency": "KRW", "contract_months": 6, "penalty_rate": 0.2, "withdrawal_window_days": 7, "elapsed_days": 60}, "month": 2})
        self.assertEqual(_decode(res_live)["result"]["penalty"], 800)  # 4 * 1000 * 0.2

    def test_static_files_and_traversal(self):
        res = api.handle("GET", "/", {}, {}, b"", dict(BASE_ENV))
        self.assertEqual(res["status"], 200)
        self.assertIn("text/html", res["headers"]["Content-Type"])
        self.assertIn(b"Clause Gap", res["body"])

        css = api.handle("GET", "/styles.css", {}, {}, b"", dict(BASE_ENV))
        self.assertIn("text/css", css["headers"]["Content-Type"])

        svg = api.handle("GET", "/demo/cloudnote_en_screen.svg", {}, {}, b"", dict(BASE_ENV))
        self.assertEqual(svg["status"], 200)
        self.assertEqual(svg["headers"]["Content-Type"], "image/svg+xml")

        for evil in ("/../server.py", "/demo/../server.py", "/%2e%2e/server.py", "/.env.example", "/demo/.hidden"):
            res = api.handle("GET", evil, {}, {}, b"", dict(BASE_ENV))
            self.assertEqual(res["status"], 404, evil)

        res = api.handle("POST", "/index.html", {}, {}, b"", dict(BASE_ENV))
        self.assertEqual(res["status"], 405)

    def test_unknown_route_and_rate_limit(self):
        res = _json_request("GET", "/api/nope")
        self.assertEqual(res["status"], 404)

        env = {"CLAUSE_GAP_RATE_LIMIT": "2"}
        for _ in range(2):
            r = _json_request("POST", "/api/scan", {"demo_id": "cloudnote_en"}, env=env, headers={"X-Forwarded-For": "1.2.3.4"})
            self.assertEqual(r["status"], 200)
        r3 = _json_request("POST", "/api/scan", {"demo_id": "cloudnote_en"}, env=env, headers={"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(r3["status"], 429)
        r4 = _json_request("POST", "/api/scan", {"demo_id": "cloudnote_en"}, env=env, headers={"X-Forwarded-For": "5.6.7.8"})
        self.assertEqual(r4["status"], 200)


    def test_demo_scan_report_carries_evidence_and_consensus(self):
        res = _json_request("POST", "/api/scan", {"demo_id": "cloudnote_en", "as_of": "2027-03-01"})
        self.assertEqual(res["status"], 200)
        report = _decode(res)["report"]
        self.assertEqual(report["evidence_statuses"], evidence.ALL_STATUSES)
        self.assertEqual(report["stats"]["confirmed_conflicts"], 1)
        self.assertEqual(report["consensus"]["abstained"][0]["label"], "UNVERIFIED — Abstaining")
        self.assertEqual(report["insufficient_evidence"][0]["status"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(report["no_conflict"][0]["status"], "NO_CONFLICT_FOUND")
        self.assertEqual(report["findings"][1]["claim_location_chip"], "Location unverified")
        self.assertNotIn("severity", report["findings"][0])

    def test_index_carries_v2_brand_copy_and_containers(self):
        res = api.handle("GET", "/", {}, {}, b"", dict(BASE_ENV))
        html = res["body"].decode("utf-8")
        self.assertIn("You clicked", html)
        self.assertIn("Here's what you actually agreed to.", html)
        self.assertIn("Read the gap.", html)
        self.assertIn("CONFIRMED CONFLICT", html)
        self.assertIn("INSUFFICIENT EVIDENCE", html)
        for needle in ('id="abstain-list"', 'id="not-issued"', 'id="location-chips"', 'class="sub-tabs"', 'id="f-triple"'):
            self.assertIn(needle, html)

    def test_cloudflare_pages_scaffold_is_prepared_not_deployed(self):
        fn = ROOT / "functions" / "api" / "[[path]].js"
        toml = ROOT / "wrangler.toml.example"
        self.assertTrue(fn.is_file())
        self.assertTrue(toml.is_file())
        js = fn.read_text(encoding="utf-8")
        self.assertIn("CLAUSE_GAP_API_ORIGIN", js)
        self.assertIn("onRequest", js)
        self.assertIn("/api/scan", js)
        self.assertNotIn("NEBIUS_API_KEY=", js)
        self.assertNotIn("Bearer ", js)
        cfg = toml.read_text(encoding="utf-8")
        self.assertIn("CLAUSE_GAP_API_ORIGIN", cfg)
        self.assertIn(".invalid", cfg)

    def test_english_demo_api_response_has_zero_korean_statute_text(self):
        res = _json_request("POST", "/api/scan", {"demo_id": "cloudnote_en", "as_of": "2027-03-01"})
        self.assertEqual(res["status"], 200)
        text = res["body"].decode("utf-8")
        report = json.loads(text)["report"]
        self.assertEqual(report["jurisdiction"], "US")
        self.assertEqual(report["audit"]["jurisdiction"], "US")
        # no Hangul, and none of the Korean statute identifiers / domains, anywhere in the EN response
        self.assertIsNone(re.search(r"[\uac00-\ud7a3]", text), "Korean text leaked into the English demo response")
        for token in ("전자상거래법", "약관법", "소비자기본법", "개인정보 보호법", "law.go.kr", "제17조", "제13조", "제18조", "약관의 규제"):
            self.assertNotIn(token, text, token)
        self.assertIn("ROSCA", text)
        self.assertIn("15 U.S.C. § 8403", text)
        self.assertIn("FTC Act", text)
        badges = [b["text"] for b in report["audit"]["law_status_badges"]]
        self.assertIn("2024 Click-to-Cancel rule: VACATED (8th Cir. 2025-07-08)", badges)
        for st in [s for r in report["audit"]["rules"] for s in r["statutes"]]:
            self.assertTrue(st["id"].startswith("US_"), st["id"])
            self.assertTrue(st["verified"], st["id"])
        for g in report["notice"]["grounds"]:
            if g["type"] == "statute":
                self.assertNotIn("law.go.kr", g.get("url") or "")
                self.assertIn("U.S.C.", g["ref"])

    def test_korean_demo_api_response_keeps_korean_statutes(self):
        res = _json_request("POST", "/api/scan", {"demo_id": "harunote_kr", "as_of": "2027-03-01"})
        self.assertEqual(res["status"], 200)
        text = res["body"].decode("utf-8")
        report = json.loads(text)["report"]
        self.assertEqual(report["jurisdiction"], "KR")
        self.assertIn("전자상거래 등에서의 소비자보호에 관한 법률", text)
        self.assertIn("약관의 규제에 관한 법률", text)
        self.assertIn("law.go.kr", text)
        self.assertNotIn("ROSCA", text)
        for st in [s for r in report["audit"]["rules"] for s in r["statutes"]]:
            self.assertFalse(st["id"].startswith("US_"), st["id"])
            self.assertEqual(st["source"], "snapshot:law.go.kr")
            self.assertTrue(st["verified"], st["id"])

    def test_no_personal_data_or_secret_values_in_project(self):
        # Synthetic sentinel tokens are assembled at runtime so this test's own
        # source and .pyc never hold a scan-matchable literal.
        forbidden = [
            "".join(["test", "-user-01", "@", "example.invalid"]),
            "".join(["Jane", "Example"]),
            "".join(["555", "-", "0100"]),
            "".join(["010-", "555-", "0100"]),
        ]
        patterns = [
            re.compile("".join(["sk", "-[A-Za-z0-9_-]{20,}"])),
            re.compile("".join(["nv", "api-[A-Za-z0-9]{20,}"])),
            re.compile("".join(["tv", "ly-[A-Za-z0-9]{20,}"])),
            # Generic personal-data shapes keep the scan meaningful without
            # naming any real person.
            re.compile(r"[A-Za-z0-9._%+-]+@(?:gmail|naver|kakao|hanmail|daum|outlook|hotmail)\.[A-Za-z]{2,}"),
            re.compile(r"\b01[016789][-. ]?\d{3,4}[-. ]?\d{4}\b"),
        ]
        # tests/ is scanned too — only VCS/node caches are skipped.
        skip_dirs = {".git", "node_modules", ".venv"}
        checked = 0
        tests_checked = 0
        scanned = set()
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in skip_dirs for part in path.parts):
                continue
            suffix = path.suffix.lower()
            if suffix not in {".py", ".pyc", ".js", ".json", ".html", ".css", ".md", ".toml", ".txt", ".svg"} and path.name not in {".env.example", ".gitignore"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            checked += 1
            rel = str(path.relative_to(ROOT)).replace("\\", "/")
            scanned.add(rel)
            if rel.startswith("tests/"):
                tests_checked += 1
            for needle in forbidden:
                self.assertNotIn(needle, text, f"{needle!r} found in {path.relative_to(ROOT)}")
            for pat in patterns:
                self.assertIsNone(pat.search(text), f"key-like value in {path.relative_to(ROOT)}")
        self.assertGreater(checked, 10)
        self.assertGreaterEqual(tests_checked, 1)
        # the scan covers the test suite itself (this file included)
        self.assertIn("tests/test_core.py", scanned)

    def test_security_headers_on_api_and_static_responses(self):
        for res in (
            _json_request("GET", "/api/status"),
            _json_request("POST", "/api/scan", {"demo_id": "cloudnote_en", "as_of": "2027-03-01"}),
            _json_request("GET", "/api/nope"),
            api.handle("GET", "/", {}, {}, b"", dict(BASE_ENV)),
            api.handle("GET", "/app.js", {}, {}, b"", dict(BASE_ENV)),
        ):
            h = res["headers"]
            self.assertEqual(h["X-Content-Type-Options"], "nosniff")
            self.assertEqual(h["X-Frame-Options"], "DENY")
            self.assertEqual(h["Referrer-Policy"], "no-referrer")
            csp = h["Content-Security-Policy"]
            self.assertIn("default-src 'self'", csp)
            self.assertIn("script-src 'self'", csp)
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("base-uri 'none'", csp)
            self.assertIn("img-src 'self' data:", csp)

    def test_version_is_0_2_2(self):
        import clause_gap
        self.assertEqual(clause_gap.__version__, "0.2.2")
        res = _json_request("GET", "/api/status")
        self.assertEqual(_decode(res)["version"], "0.2.2")

    def test_frontend_separates_demo_pill_telemetry_and_live_search_domains(self):
        js = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Recorded demo · 0 live calls", js)
        self.assertIn("Live · Nemotron 3.5 Super VL", js)
        self.assertIn("Demo · 0 calls · $0.00", js)
        self.assertIn("snapshot-verified (no live query)", js)
        self.assertIn("live_search_domains", js)
        self.assertIn("report.telemetry", js)
        # the boot status text must not claim a live run before one happens
        boot = js[js.index("function renderStatus"): js.index("function bindDemoButtons")]
        self.assertNotIn("Live · Nemotron 3.5 Super VL", boot)
        self.assertNotIn("Recorded demo · 0 live calls", boot)

SAMPLES_DIR = ROOT.parent / "samples"


@unittest.skipUnless((SAMPLES_DIR / "ground-truth.json").is_file(), "samples dataset not present next to clause-gap/")
class BenchRunnerTests(unittest.TestCase):
    def _gt(self):
        return json.loads((SAMPLES_DIR / "ground-truth.json").read_text(encoding="utf-8"))

    def test_dry_run_generates_predictions_and_scores(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "preds.json"
            report_path = Path(td) / "report.json"
            res = bench_runner.run_bench(dry_run=True, samples_dir=SAMPLES_DIR, out=out, score_out=report_path)
            self.assertTrue(out.is_file())
            self.assertTrue(report_path.is_file())
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(data["run"]["dry_run"])
            self.assertEqual(data["run"]["samples"], 5)
            self.assertEqual(len(data["findings"]), 5)
            self.assertEqual({f["sample"] for f in data["findings"]}, {s["file"] for s in self._gt()["samples"]})
            self.assertEqual(data["meta"]["gt_findings"], 81)
            self.assertEqual(data["meta"]["self_check"]["gt_quotes_grounded"], 81)
            self.assertEqual(data["meta"]["self_check"]["files_complete"], True)
            self.assertEqual(res["stats"]["self_check"]["score_py"], "ok")
            for f in data["findings"]:
                for key in ("sample", "clause_ref", "risk_level", "category", "why_risky", "suggested_redline"):
                    self.assertIn(key, f)
                self.assertTrue(f["evidence_quote_grounded"])
                self.assertIn(f["risk_level"], ("high", "medium", "low"))
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(rep["summary"]["gt_total"], 81)
            self.assertEqual(rep["summary"]["pred_total"], 5)
            self.assertEqual(res["stats"]["samples"], 5)

    def test_dry_run_cli_entrypoint(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "preds.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bench_runner.main(["--dry-run", "--samples-dir", str(SAMPLES_DIR), "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertIn("self-check", buf.getvalue())
            self.assertIn("gt_quotes_grounded=81/81", buf.getvalue())
            self.assertTrue(out.is_file())
            self.assertTrue((Path(td) / "preds.report.json").is_file())

    def test_live_without_key_raises_a_clear_error(self):
        with self.assertRaises(bench_runner.BenchError) as ctx:
            bench_runner.run_bench(dry_run=False, samples_dir=SAMPLES_DIR, env={}, out=Path("/tmp/never-written.json"))
        self.assertIn("NEBIUS_API_KEY", str(ctx.exception))
        self.assertFalse(Path("/tmp/never-written.json").exists())

    def test_live_with_fake_transport_generates_predictions(self):
        calls = []

        def transport(method, url, headers, payload, timeout):
            calls.append({"url": url, "payload": payload})
            system = payload["messages"][0]["content"]
            user = payload["messages"][1]["content"]
            self.assertIn("Allowed category keys", system)
            self.assertIn("DOCUMENT START", user)
            content = json.dumps({"findings": [{
                "clause_ref": "§4.1",
                "evidence_quote": "this sentence is not in the document",
                "risk_level": "HIGH",
                "category": "not_a_real_category",
                "title": "t",
                "why_risky": "w",
                "suggested_redline": "r",
                "verification_query": "q",
                "citations": [{"url": "https://www.law.cornell.edu/x", "title": "x", "quote": "q"}, {"url": "http://insecure.example/x"}],
            }]})
            return 200, {"choices": [{"message": {"content": content}}]}

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "live.json"
            res = bench_runner.run_bench(
                dry_run=False, samples_dir=SAMPLES_DIR, out=out, score=False,
                env={"NEBIUS_API_KEY": "test-key"}, transport=transport,
            )
            self.assertEqual(len(calls), 5)
            self.assertTrue(all(c["url"] == adapters.NEBIUS_ENDPOINT for c in calls))
            self.assertTrue(all(c["payload"]["model"] == "nvidia/Nemotron-3.5-Super-VL" for c in calls))
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(data["run"]["dry_run"])
            self.assertEqual(len(data["findings"]), 5)
            f = data["findings"][0]
            self.assertEqual(f["risk_level"], "high")
            self.assertEqual(f["category"], "other")
            self.assertEqual(f["evidence_quote"], "")  # ungrounded quote is dropped
            self.assertFalse(f["evidence_quote_grounded"])
            self.assertEqual(len(f["citations"]), 1)  # non-https citation dropped
            self.assertEqual(res["stats"]["quotes_ungrounded"], 5)

    def test_parse_predictions_validates_items(self):
        source = "§4.1 If you cancel before the end of your 12-month commitment, an early termination fee of 30% applies."
        payload = json.dumps({"findings": [
            {"clause_ref": "§4.1", "evidence_quote": "an early termination fee of 30% applies", "risk_level": "High", "category": "unfair_penalty", "title": "t", "why_risky": "w", "suggested_redline": "r"},
            {"clause_ref": "", "evidence_quote": "x", "risk_level": "high", "category": "unfair_penalty"},
            {"clause_ref": "§9", "evidence_quote": "x", "risk_level": "critical", "category": "unfair_penalty"},
            {"clause_ref": "§5", "evidence_quote": "not in the source text", "risk_level": "low", "category": "mystery"},
            "not an object",
        ]})
        cats = {"unfair_penalty": "과도한 위약금", "other": "기타"}
        out = bench_runner.parse_predictions(payload, "doc.md", source, cats)
        self.assertEqual(len(out["findings"]), 2)
        first, second = out["findings"]
        self.assertEqual(first["risk_level"], "high")
        self.assertEqual(first["category"], "unfair_penalty")
        self.assertTrue(first["evidence_quote_grounded"])
        self.assertEqual(first["sample"], "doc.md")
        self.assertEqual(second["category"], "other")
        self.assertEqual(second["evidence_quote"], "")
        self.assertFalse(second["evidence_quote_grounded"])
        reasons = sorted(d["reason"] for d in out["dropped"])
        self.assertEqual(reasons, ["invalid_risk_level", "missing_clause_ref", "not_an_object"])
        self.assertEqual(len(out["quotes_ungrounded"]), 1)

    def test_ground_truth_self_check_passes_on_the_shipped_dataset(self):
        gt = self._gt()
        samples = bench_runner.load_samples(SAMPLES_DIR, gt)
        checks = bench_runner.self_check_dataset(samples, gt)
        self.assertEqual(checks["samples_loaded"], 5)
        self.assertEqual(checks["gt_findings"], 81)
        self.assertEqual(checks["gt_quotes_grounded"], 81)


if __name__ == "__main__":
    unittest.main()
