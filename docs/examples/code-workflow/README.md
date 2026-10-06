# Reproduce a bounded code workflow

This example uses the deliberately broken synthetic interval function from
the [delivery evaluation](../delivery-evaluation/README.md). It changes no
account, browser page or infrastructure. Use a new disposable fixture repository
for each deliberate evaluation; keep prior evidence.

Follow that guide's **Prepare a disposable source checkout** section. Record
the absolute `evaluation_root` and `harness_root` paths, and run the baseline
tests. The original implementation must fail the midnight-crossing cases.
Keep the independent [host oracle](verify_interval.py) in the harness checkout,
outside the worker's editable source. Run it against the original fixture as a
negative control; it must exit nonzero:

```bash
(
  cd "$evaluation_root/fixtures/code"
  "$FCC_PYTHON" -B "$harness_root/docs/examples/code-workflow/verify_interval.py"
)
```

Save a private workflow JSON file with the following shape, replacing the
absolute paths and executable with the actual values. The visible tests must
remain unchanged. Commands run in the captured candidate's checkout; the host
oracle checks 12,960 function cases independently of the worker's claims.

```json
{
  "task": "Read tariff.py and test_tariff.py. Fix contains_minute so [start,end) works within a day and across midnight; equal endpoints mean an empty interval. Inputs are integer minutes 0..1439. Modify only tariff.py. Do not change tests or Git history, install dependencies, access network or leave this workdir. Run the existing unittest suite and report observed evidence.",
  "workdir": "/absolute/evaluation/fixtures/code",
  "acceptance_criteria": "Preserve the fixture tests; correct half-open interval semantics including midnight and equal endpoints. The host checks and independent review must inspect the same candidate.",
  "implement_model": "north",
  "implement_tools": ["Read", "Edit", "Bash"],
  "review_model": "nemotron",
  "review_tools": ["Read"],
  "max_rounds": 3,
  "max_jobs": 6,
  "total_timeout": 900,
  "per_job_timeout": 180,
  "max_turns": 20,
  "checks": [
    {
      "id": "visible-tests",
      "kind": "unit",
      "argv": ["/absolute/python", "-B", "-m", "unittest", "-v"],
      "timeout_seconds": 20
    },
    {
      "id": "independent-interval-oracle",
      "kind": "integration",
      "argv": ["/absolute/python", "-B", "/absolute/claude-harness/docs/examples/code-workflow/verify_interval.py"],
      "timeout_seconds": 20
    }
  ]
}
```

Use [the workflow commands](../../CODE_WORKFLOWS.md) to initialize an isolated
pool, create the specification and run its returned ID. On restart, reuse the
same workflow ID and pool. Inspect the final candidate, review findings and
verification receipts. Confirm the original fixture repository is still clean
and on its recorded base revision. `ready` is not an automatic whole-task
acceptance or merge.

This is a small functional evaluation, not a model benchmark or proof that a
free route can handle arbitrary repository changes. Availability and zero
pricing are checked at runtime. Provider errors or missing reports must remain
visible; do not replay a workflow simply to hide an unsuccessful attempt.
