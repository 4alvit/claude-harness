# Verify an upgraded installation through its parent MCP client

This walkthrough checks the installed source, the **current parent connection**,
one free-route read worker and independent acceptance. It uses three synthetic
rows, creates private local evidence, and performs no UI or service mutation.
It does make live model requests when you submit the job. A connection check
alone does not run this task.

Complete [installation or upgrade](../../INSTALLATION.md) first. These examples
assume the maintained installation path; replace it if yours differs. The
fixture must be inside an existing allowed workspace root. JSON blocks labeled
with tool names are **tool arguments**, not shell commands or new MCP settings.

## 1. Prepare a private input and its baseline hash

Run these Bash commands from the working installation. Keep the printed path
and the `acceptance_root` variable for later steps. Preparation makes no model
request. Use a new directory for a deliberately new acceptance attempt.

```bash
cd "$HOME/victron/claude-harness"
harness_root="$(pwd -P)"
umask 077
mkdir -p "$harness_root/.state"
acceptance_root="$(mktemp -d "$harness_root/.state/post-upgrade.XXXXXX")"
python3 - "$acceptance_root" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

directory = Path(sys.argv[1])
raw = (json.dumps({"deployment": "post-upgrade", "rows": [
    {"id": "a", "units": 17}, {"id": "b", "units": 23}, {"id": "c", "units": 41}
]}) + "\n").encode()
(directory / "fixture.json").write_bytes(raw)
(directory / "fixture.sha256").write_text(hashlib.sha256(raw).hexdigest() + "\n")
print(directory / "fixture.json")
PY
```

## 2. Reconnect every parent sharing the pool

First confirm that the upgrade's
[all-client disconnection precondition](../../INSTALLATION.md#step-2-disconnect-stop-and-back-up)
was verified. An idle old stdio server can still reconcile jobs after the checkout
changes. This walkthrough's new connection cannot replace another client's
already-loaded code. Account for every client sharing the state directory;
reconnect each to the upgraded source, or keep unused entries disabled, before
submitting this acceptance job.

In the desktop app's **Settings → MCP servers**, switch the existing
**fcc-harness** entry off and on. The verified interface had no Restart button.
Keep the saved server definition and pool policy. Other clients may require
reopening their CLI session; see [reconnection](../../INSTALLATION.md#reconnect-the-parent-mcp-client).

Record an installation baseline from the intended, reviewed checkout. Set
`coordinator_state` to the **existing** pool shared by the parents; the value
below is its default. Use the pool's reviewed Python interpreter if it differs
from the maintained FCC environment shown here:

```bash
coordinator_state="$harness_root/.state/coordinator"
runtime_python="$HOME/.local/share/uv/tools/free-claude-code/bin/python"
git -C "$harness_root" rev-parse HEAD > "$acceptance_root/installation-revision.txt"
printf '%s\n' '{"topic":"runtime"}' > "$acceptance_root/runtime-request.json"
"$runtime_python" "$harness_root/bin/coordinator-operations" \
  --state-dir "$coordinator_state" execute coordinator.capabilities \
  --input-file "$acceptance_root/runtime-request.json" \
  > "$acceptance_root/installation-runtime.json"
```

This CLI operation is read-only: it does not create or enroll a pool. Before
the first guarded parent reconnects, an older pool can report no compatibility
epoch and `pool_compatible: false`; do not reset it. Normal parent startup
enrolls the compatible pool. The baseline identifies the intended source, not
the code already loaded in another client. Preserve it privately.

In **each** reconnected parent, call **harness_capabilities** from the same chat
or CLI session that will submit work:

```json
{"topic": "runtime"}
```

Accept that connection only when all of these checks pass:

- `runtime.source_matches_loaded`, `runtime.pool_compatible` and
  `runtime.mutation_allowed` are `true`.
- `compatibility_version` and `pool_compatibility_version` are the reviewed
  epoch, currently `1`.
- `source_root`, `source_revision` and `loaded_source_sha256` match the baseline
  from the intended installation, and the revision matches
  `installation-revision.txt`. `current_source_sha256` equals the loaded hash.
- The reply includes `instance_id`, `pid`, `started_at`, `loaded_code_sha256`
  and `loaded_code_scope`. Save this reply under the client's name so each
  connection is accounted for. Instance IDs and PIDs need not match across
  clients or the standalone baseline.

The source hash covers the coordinator/runner sources, not all dependencies or
UI assets; see [runtime scope](../../OPERATIONS_AND_RUNTIME.md#runtime-compatibility-and-safe-upgrades).
`legacy_participants_fenced: false` is expected and does not excuse an old
participant still running. A missing runtime topic or mismatched source means
the connection has not passed, even if earlier feature names are present.

Then call **harness_capabilities** in that same parent:

```json
{"topic": "summary"}
```

The summary must include `continue_browser_from`, `handoff_from`,
`max_handoff_utf8_bytes: 12288`, `candidate_id`, `workflow` and `optional_context`.
Its profiles must include `semantic` and `headless`. Check the allowed
roots too. A `Transport closed` response means this chat is still disconnected,
even if `bin/proxy status` or a separately launched MCP client works.
When automation is denied access to the parent app, its owner must perform the
off/on step manually. Until this same-chat call succeeds, record the connection
as unverified; do not claim that the current chat refreshed.

Verify the new contract discovery with `harness_capabilities`
`{"topic":"operations","name":"coordinator.result"}`; it must return that
operation's input and output schemas without submitting a job. Also call
`harness_capabilities` with `{"topic":"skills","limit":2}` and
`{"topic":"recipes","limit":2}`. These return bounded discovery metadata;
they do not load instructions into a worker. See [selected skills and recipes](../../TASK_RECIPES.md)
for optional follow-up submissions. The basic read below intentionally uses
no skill, so it also checks that optional context stays optional.

## 3. Generate and submit the bounded read task

This command only prints a resolved argument object. Copy that object into a
**harness_submit** call in the parent. Do not execute it as shell text.

```bash
python3 - "$acceptance_root" <<'PY'
import json
from pathlib import Path
import sys

directory = Path(sys.argv[1]).resolve(strict=True)
print(json.dumps({
    "idempotency_key": directory.name + ":read-v1",
    "task": (
        f"Read only {directory / 'fixture.json'}. Count its rows and sum their units. "
        "Do not edit files, run commands or launch workers. Before finishing, call "
        "mcp__reporting__report_result exactly once with outcome succeeded and summary "
        "as a STRING containing serialized JSON with only deployment, row_count and "
        "units_total copied or computed from the file. Provide concrete nonempty read "
        "evidence, changes: [] and blockers: []. "
        "If you cannot complete the read, report the actual blocker instead."
    ),
    "workdir": str(directory),
    "profile": "workspace",
    "mode": "read",
    "model": "north",
    "only_tools": ["Read"],
    "timeout": 120,
    "max_turns": 12,
    "acceptance_criteria": "Correct deployment, row count and sum; unchanged input; structured report."
}, indent=2))
PY
```

Save the returned `job_id` and `run_id`. A retry of the **identical** payload and
key returns the same job; changing the task under that key is an error. A new
key is a new attempt, not a remedy for a lost reply or uncertain execution.
Reporting is available separately; do not add it to `only_tools`.

## 4. Wait, reconnect if needed, and retrieve the same job

In these tool arguments, replace `job-REPLACE_WITH_SAVED_ID` with the real job
ID from Step 3. Call **harness_wait**, keeping each returned cursor:

```json
{"job_id": "job-REPLACE_WITH_SAVED_ID", "cursor": 0, "timeout": 20}
```

Page while `has_more` is true. A timeout or disconnect does not cancel the job.
After reconnection, use the saved ID and cursor. Call **harness_result**:

```json
{"job_id": "job-REPLACE_WITH_SAVED_ID"}
```

Look for `state: completed`, `result.task_outcome: succeeded` and a successful
worker report. The expected summary for this fixture is:

```json
{"deployment": "post-upgrade", "row_count": 3, "units_total": 81}
```

Missing reports remain unverified. A failed/uncertain job needs inspection;
do not resubmit blindly. `independently_accepted: false` is expected until the
host has performed its own checks; a model report never changes that fact.

## 5. Independently inspect the saved result

Use the **run ID**, not the job ID. Run `read -r run_id` below and enter the saved
`YYYYMMDDTHHMMSSZ-xxxxxxxx` value. This host-side check reads evidence and the
fixture; it does not call a model or publish an acceptance-memory receipt.

```bash
read -r run_id
python3 - "$harness_root" "$acceptance_root" "$run_id" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys

harness, directory = map(Path, sys.argv[1:3])
run_id = sys.argv[3]
if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", run_id):
    raise SystemExit("Use the saved harness run ID, not a job ID")
run = harness / ".runs" / run_id
result = json.loads((run / "result.json").read_text())
fixture = directory / "fixture.json"
raw = fixture.read_bytes()
data = json.loads(raw)
report = result.get("worker_report") or {}
observed = json.loads(report.get("summary", "null"))
calls, errors = [], []

def inspect(value):
    if isinstance(value, dict):
        if value.get("type") == "tool_use":
            calls.append(value)
        if value.get("type") == "tool_result" and value.get("is_error"):
            errors.append(value.get("tool_use_id"))
        for child in value.values():
            inspect(child)
    elif isinstance(value, list):
        for child in value:
            inspect(child)

for line in (run / "stdout.jsonl").read_text().splitlines():
    inspect(json.loads(line))
reads = [call for call in calls if call["name"] == "Read"]
names = [call["name"] for call in calls]
checks = {
    "execution_succeeded": result.get("status") == "completed" and result.get("task_outcome") == "succeeded",
    "report_succeeded": report.get("outcome") == "succeeded",
    "correct_values": observed == {"deployment": data["deployment"], "row_count": len(data["rows"]),
                                    "units_total": sum(row["units"] for row in data["rows"])},
    "input_unchanged": hashlib.sha256(raw).hexdigest() == (directory / "fixture.sha256").read_text().strip(),
    "exact_tools": sorted(names) == ["Read", "mcp__reporting__report_result"],
    "correct_read": len(reads) == 1 and Path(reads[0]["input"]["file_path"]).resolve() == fixture.resolve(),
    "no_tool_errors": not errors,
}
print(json.dumps({"passed": all(checks.values()), "checks": checks}, indent=2))
if not all(checks.values()):
    raise SystemExit(2)
PY
```

Retain the check output alongside the private job/run IDs. This proves only this
small read scenario. It does not establish GUI operation, service authentication,
general model quality or acceptance of an unrelated code candidate.

## 6. Check token diagnostics without expanding worker context

From the installed harness, run `bin/tokenizers status north` and
`bin/tokenizers status nemotron` if the optional feature is installed. Expect
`tokenizer_status: ready` and `tokenizer_exact_request: false`. For this actual
run, inspect only matching `run_id` entries in `.state/models/health.jsonl` using
the [request-metrics recipe](../../TASK_RECIPES.md#measure-what-actually-enters-context).
The metadata counts serialized request text; it is not hosted-provider usage.
Do not paste the whole health log into a worker task.

For a second stage, use a new bounded task with `handoff_from` referencing the
successful job. Keep its own tools, acceptance criteria and idempotency key;
follow the [stage recipes](../../TASK_RECIPES.md#continue-a-completed-stage-through-mcp).
For implementation/review/repair, use the [code workflow walkthrough](../code-workflow/README.md).
