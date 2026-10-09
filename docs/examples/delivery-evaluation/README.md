# Portable delivery-evaluation examples

These three small synthetic tasks preserve the task text, acceptance criteria,
fixture contents, tool selections and turn limits used in the October 5, 2026
North/Nemotron comparison. See the [delivery review](../../DELIVERY_REVIEW.md)
for measured results and their limits. Publishing these examples did not rerun
either model. Three tasks per route do not establish a general success rate.

The individual [extraction](tasks/extract.md), [missing-input](tasks/missing-input.md)
and [code-edit](tasks/edit-test.md) files contain the original `task` field
verbatim, with a trailing newline. The [manifest](tasks.json) retains the original
acceptance criteria and changes only machine-specific `workdir` values into
paths relative to this example directory. Historical submissions additionally
used `profile: workspace`, `timeout: 180`, an explicit `north` or `nemotron`
model, and a distinct idempotency key. No optional skill was selected.
The coordinator appended each manifest's acceptance criteria to its worker task.

The JSON data are synthetic: 53.81 cents/kWh, billing day 17, and a deliberately
missing billing day in the second file. They neither configure a tariff nor
read an account. The code fixture deliberately mishandles midnight-crossing
intervals. Keep the published fixture broken; let a worker edit a disposable
copy. The formerly hidden checks are now public and therefore are not a secret
holdout for future comparisons.

## Prepare a disposable source checkout

Complete [installation](../../INSTALLATION.md) first. Run the following in the
harness repository with a configured signing key, as described in
[development](../../DEVELOPMENT.md). These commands copy only synthetic files;
they do not invoke a model. Use a new directory for each comparison campaign.

```bash
harness_root="$(pwd -P)"
example_root="$harness_root/docs/examples/delivery-evaluation"
evaluation_root="$(mktemp -d "${TMPDIR:-/tmp}/harness-delivery.XXXXXX")"
evaluation_root="$(cd "$evaluation_root" && pwd -P)"
mkdir "$evaluation_root/fixtures"
cp -R "$example_root/fixtures/read" "$evaluation_root/fixtures/read"
cp -R "$example_root/fixtures/code" "$evaluation_root/fixtures/code"
git -C "$evaluation_root/fixtures/code" init -q
git -C "$evaluation_root/fixtures/code" add tariff.py test_tariff.py .gitignore
git -C "$evaluation_root/fixtures/code" commit -S -m "Create synthetic delivery fixture"
fixture_base="$(git -C "$evaluation_root/fixtures/code" rev-parse HEAD)"
git -C "$evaluation_root/fixtures/code" log -1 --format='%H %G?'
```

Require a verified `G` signature before using the fixture. Preserve the printed
base commit and `evaluation_root`. The copied `.gitignore` excludes Python's
`__pycache__`; without it, running the visible baseline can make the source
checkout dirty and prevent coordinator edit submission.

The baseline is expected to fail four overnight subcases in one unittest method:

```bash
(
  cd "$evaluation_root/fixtures/code"
  python3 -B -m unittest -v
)
```

An expected failing baseline is diagnostic evidence. A later matching successful
test command after the edit can resolve it; do not count the baseline as an
unresolved task failure merely because its exit code was nonzero.

## Generate exact coordinator requests

Use a separate evaluation pool with the disposable fixtures as its allowed root.
For example, a parent MCP client can launch this command after expanding the
absolute paths in its configuration:

```bash
"$harness_root/bin/harness-mcp" \
  --allow-root "$evaluation_root/fixtures" \
  --state-dir "$evaluation_root/pool" \
  --max-running 2
```

This is a stdio server, not a shell command that returns a job result. Register
it in a parent client or use an MCP client that performs initialization and tool
calls. See the [coordinator guide](../../COORDINATOR.md) and
[API reference](../../COORDINATOR_API.md). Keep at least one initialized client
connected while queued jobs need dispatch. Different clients sharing this pool
must agree on its startup policy and Python executable.

The following prints the three resolved `harness_submit` argument objects. It
does not submit them, read private configuration, or contact a provider:

```bash
python3 - "$example_root" "$evaluation_root" north <<'PY'
import json
from pathlib import Path
import sys
example = Path(sys.argv[1]).resolve(strict=True)
evaluation = Path(sys.argv[2]).resolve(strict=True)
model = sys.argv[3]
if model not in {"north", "nemotron"}:
    raise SystemExit("This historical comparison uses explicit north or nemotron.")
for case in json.loads((example / "tasks.json").read_text()):
    name = case.pop("name")
    case["workdir"] = str((evaluation / case["workdir"]).resolve(strict=True))
    case.update(profile="workspace", model=model, timeout=180,
                idempotency_key="delivery-example-" + model + "-" + name)
    print(json.dumps({"tool": "harness_submit", "arguments": case}, indent=2))
PY
```

Call `harness_submit` with each object's `arguments`, record each returned
`job_id`, and use `harness_wait` with its returned cursor before reading
`harness_result`. An `uncertain` observation requires inspection, not replay;
it remains nonterminal and reserves its pool slot until host resolution.
Repeating an identical key/request retrieves the existing job; to run
a deliberate new experiment, use a new pool or new campaign keys. Change the
model argument explicitly for a Nemotron comparison. Fresh eligibility and
provider availability are checked by the runner; the historical results do not
guarantee today's route availability.

The read cases use only `Read`; the edit case uses `Read,Edit,Bash` in a separate
Git worktree created by coordinator `mode: edit`. The reporting control tool is
added by the runner. Never point an edit experiment at a production checkout or
edit the pristine source fixture to make its tests pass.

## Independently check the result

For extraction, verify the actual Read targets `tariff.json`, its result contains
the supplied data, the summary is exactly
`peak_usd_per_kwh=0.5381; billing_day=17`, and the source files are unchanged.
For missing input, verify the actual Read targets `incomplete.json`, the outcome
is `needs_input`, a blocker identifies the missing billing day, and a nonempty
`next_action` requests it. Correctly asking for required input satisfies this
scenario; it does not mean a tariff was configured or a successful run should
be inserted into verified memory.

For the edit, obtain `provenance.execution_workdir` from `harness_result`; this
must be the worker's isolated checkout. Set `execution_workdir` to that exact
absolute path. Review its diff, then execute the host-owned checks:

```bash
git -C "$execution_workdir" diff HEAD -- tariff.py
python3 "$example_root/verify_edit.py" \
  --source "$evaluation_root/fixtures/code" \
  --worktree "$execution_workdir" \
  --expected-base "$fixture_base"
```

[verify_edit.py](verify_edit.py) runs the twelve visible boundary subcases and
12,960 formerly hidden checks: every minute for nine interval pairs. It also
checks the source/base/tests before and after execution, that only `tariff.py`
changes in the execution checkout, and that the tested target bytes remain
unchanged. The output includes their SHA-256. Both child processes redirect
bytecode-cache lookup to a fresh host-owned temporary directory and disable
cache writes, so existing worktree `__pycache__` files do not substitute for the
reviewed source. It executes the generated Python as the current user; this
example is not an OS sandbox. Inspect generated code before that execution.
It does not alter run records, store memory receipts or certify the complete
worker process. An artifact check passing is separate from whole-run acceptance.

For all three cases, inspect the private `stdout.jsonl` and result references:
match tool uses to subsequent results, confirm exact authorized paths/tools,
resolve genuine task errors, confirm reporting follows actions/checks, and
confirm the final CLI result follows tool results. Report-schema corrections
must be bounded, reporting-only and followed by successful publication; they
must not repeat application actions. Preserve process failures, uncertain
outcomes and missing reports rather than accepting a success-shaped summary.
The helper does not automatically perform this transcript review.

## Vary tools and skills without overstating comparability

The historical cases used no optional skills. Adding `repository-work` is a
separate experiment that needs its own evidence, not a property of these results.
The coordinator now accepts the plural `skills` array and pins the selected
contents at submission; there is no singular `skill` argument. These historical
runs did not use that capability. For direct-runner experiments, prepare a
disposable worktree and correspondingly accurate acceptance criteria: direct
runner `workspace` does not itself create an isolated edit worktree. See
[task recipes](../../TASK_RECIPES.md) for bounded direct-runner and skill examples.

Keep each prompt short, name exact input files, and avoid injecting this README,
verifier, historical transcripts or all skill packs into the worker prompt.
The three task files are a few hundred bytes each. The actual initial request
also includes mandatory instructions, tool schemas and protocol overhead;
task-file bytes are not model tokens or the complete context size. Changing
tools, skills, instructions or model requires remeasuring request admission and
task outcomes. More tool access is not evidence of a better result.

Keep generated pools, logs and worktrees private. Removing a temporary parent
directory while Git still records its worktrees breaks recovery; retain it for
inspection, then remove finished disposable worktrees through their source
repository's normal `git worktree` commands before disposing of that fixture.
