"""Report operations work before other tests add the script library to sys.path."""
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXERCISE = textwrap.dedent('''
    import hashlib
    import importlib
    import json
    from pathlib import Path
    import sys
    import tempfile

    prefix = sys.argv[1]
    original_path = sys.path[:]
    reports = importlib.import_module(prefix + "run_reports")
    receipts = importlib.import_module(prefix + "evidence_receipts")
    report = {"outcome": "succeeded", "summary": "Fixture inspected",
              "evidence": ["Read fixture bytes"], "changes": [], "blockers": []}
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        ordinary = root / ".runs" / "20261011T010203Z-1234abcd"
        ordinary.mkdir(parents=True, mode=0o700)
        nonce = reports.prepare_run(ordinary, ordinary.name)
        assert reports.store_report(ordinary, report)["recorded"]
        assert reports.read_report(ordinary, ordinary.name, nonce) == report
        assert reports.load_evidence_contract(ordinary) is None

        source = root / "fixture.txt"
        source.write_bytes(b"fixture\\n")
        contract = {"version": 1, "requirements": [{"id": "read", "kind": "read_complete",
            "source_path": str(source), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}]}
        source_contract = root / "contract.json"
        source_contract.write_text(json.dumps(contract))
        assert reports.read_evidence_contract(source_contract) == contract
        assert reports.validate_evidence_contract(contract, root,
            ["mcp__evidence__evidence_index", "mcp__evidence__evidence_read"]) == contract
        pinned = root / ".runs" / "20261011T010203Z-abcd1234"
        pinned.mkdir(mode=0o700)
        artifacts = pinned / "artifacts"
        artifacts.mkdir(mode=0o700)
        nonce = reports.prepare_run(pinned, pinned.name, evidence_required=True, evidence_contract=contract)
        assert reports.load_evidence_contract(pinned) == contract
        blocked = {"outcome": "blocked", "summary": "Source has not been read",
                   "evidence": [], "changes": [], "blockers": ["No receipt"], "evidence_claims": []}
        assert reports.store_report(pinned, blocked)["recorded"]
        assert reports.read_report(pinned, pinned.name, nonce) == blocked
        verification = reports.verify_evidence_report(pinned, blocked, required=True)
        assert verification["task_verification"]["requirements_passed"] is False
        assert verification["task_verification"]["independently_accepted"] is False
        try:
            receipts.verify_evidence_report(artifacts, [], contract=contract)
        except receipts.EvidenceVerificationError as error:
            assert error.code == "EVIDENCE_SESSION_UNVERIFIED"
        else:
            raise AssertionError("Missing receipts must not satisfy an evidence contract")

    assert sys.path == original_path, "Report operations must not mutate the import search path"
    if prefix:
        assert not {"run_reports", "evidence_receipts", "evidence_task_contracts", "operation_contracts"}.intersection(sys.modules)
    print("report import boundary verified")
''')


class RunReportImportTests(unittest.TestCase):
    def test_package_and_script_reports_in_fresh_interpreters(self):
        for prefix, directory in (("lib.", ROOT), ("", ROOT / "lib")):
            with self.subTest(import_prefix=prefix):
                # Ignore PYTHONPATH/site packages so collection order cannot mask
                # a package import accidentally reaching a top-level sibling.
                result = subprocess.run([sys.executable, "-E", "-S", "-c", EXERCISE, prefix],
                                        cwd=directory, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout.strip(), "report import boundary verified")


if __name__ == "__main__":
    unittest.main()
