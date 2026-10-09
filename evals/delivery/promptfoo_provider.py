"""Optional Promptfoo Python provider; all execution remains in the harness."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from evaluate import run_case


def call_api(prompt, options, context):
    import json
    config = options.get("config", {})
    result = run_case(prompt.strip(), config.get("model", "north"), timeout=config.get("harnessTimeoutSeconds", 120))
    return {"output": json.dumps({"passed": result["passed"], "case_id": result["case_id"],
                                  "attempt_id": result["attempt_id"], "report_present": result["report_present"],
                                  "evidence_directory": result["evidence_directory"]})}
