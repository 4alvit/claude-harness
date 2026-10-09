"""Source-specific acceptance rejects plausible but false formatted reports."""
import copy
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import delivery_acceptance as facts


class FactContractTests(unittest.TestCase):
    def setUp(self):
        self.sources = {"plan": "Billing begins on day 17. Price is 22.56 cents. Skills never grant permissions."}
        self.contract = {"version": 1, "claims": [
            {"id": "billing-day", "source": "plan", "kind": "number", "quote": "Billing begins on day 17.", "value": "17"},
            {"id": "skill-authority", "source": "plan", "kind": "quote", "quote": "Skills never grant permissions.", "value": "Skills never grant permissions."}]}
        self.payload = {"facts": [{key: claim[key] for key in ("id", "source", "quote", "value")} for claim in self.contract["claims"]]}

    def report(self, payload=None):
        return {"outcome": "succeeded", "summary": json.dumps(payload or self.payload),
                "evidence": ["Pinned plan excerpt"], "changes": [], "blockers": []}

    def test_report_type_error_explains_string_serialization(self):
        report = self.report()
        report["summary"] = self.payload
        with self.assertRaisesRegex(facts.run_reports.ReportError, "string.*Serialize"):
            facts.run_reports.validate_report(report)

    def test_correct_facts_pass_without_claiming_independent_acceptance(self):
        receipt = facts.evaluate(self.report(), self.contract, self.sources)
        self.assertTrue(receipt["contract_passed"])
        self.assertFalse(receipt["independently_accepted"])

    def test_false_quote_wrong_number_missing_report_and_omitted_fact_fail(self):
        for mutation in ("quote", "value", "missing"):
            payload = copy.deepcopy(self.payload)
            if mutation == "missing":
                payload["facts"].pop()
            else:
                payload["facts"][0][mutation] = "18"
            self.assertFalse(facts.evaluate(self.report(payload), self.contract, self.sources)["contract_passed"])
        self.assertFalse(facts.evaluate(None, self.contract, self.sources)["contract_passed"])

    def test_host_contract_cannot_cite_unsupported_numbers_or_substituted_source(self):
        for value in ("99", "NaN", "Infinity"):
            contract = copy.deepcopy(self.contract)
            contract["claims"][0]["value"] = value
            with self.assertRaises(ValueError):
                facts.validate_contract(contract, self.sources)
        with self.assertRaises(ValueError):
            facts.validate_contract(self.contract, {"plan": "Billing starts on day 18."})

    def test_duplicate_json_fact_and_numeric_booleans_rejected(self):
        report = self.report()
        report["summary"] = '{"facts":[],"facts":[]}'
        self.assertFalse(facts.evaluate(report, self.contract, self.sources)["contract_passed"])
        self.payload["facts"][0]["value"] = True
        self.assertFalse(facts.evaluate(self.report(), self.contract, self.sources)["contract_passed"])


    def test_contract_must_fit_the_required_report_summary(self):
        quotation = "A" * 2048
        contract = {"version": 1, "claims": [{"id": "quote", "source": "s", "kind": "quote",
                                              "quote": quotation, "value": quotation}]}
        with self.assertRaisesRegex(ValueError, "cannot fit"):
            facts.validate_contract(contract, {"s": quotation})

    def test_unhashable_contract_source_or_kind_is_validation_error(self):
        for key in ("source", "kind"):
            contract = copy.deepcopy(self.contract)
            contract["claims"][0][key] = []
            with self.subTest(key=key), self.assertRaises(ValueError):
                facts.validate_contract(contract, self.sources)
