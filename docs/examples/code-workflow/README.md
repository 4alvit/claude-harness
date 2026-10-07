# Reproduce a bounded code workflow

This walkthrough runs implementation → host checks → read-only review → repair
when needed. It uses the deliberately broken interval fixture from the
[delivery evaluation](../delivery-evaluation/README.md). It changes no account,
browser page or infrastructure. The `run` command makes live provider requests;
preparing files or calling `create` alone does not.

The checked-in [manifest template](workflow.example.json) and
[host oracle](verify_interval.py) are English, portable examples. Placeholder
paths in the template are **not runnable** until Step 3 resolves them. The oracle
stays outside the editable source and checks 12,960 function cases. These are
public synthetic checks, not a hidden benchmark or a general quality guarantee.

## 1. Select the installed harness and create a disposable repository

Complete [installation](../../INSTALLATION.md) and Git signing setup first.
Run the following in Bash. Use a new evaluation directory for a deliberately new
campaign; retain earlier outcomes. Keep this shell's variables for later steps.

```bash
cd "$HOME/victron/claude-harness"
harness_root="$(pwd -P)"
export FCC_PYTHON="$HOME/.local/share/uv/tools/free-claude-code/bin/python"
COORDINATOR_PYTHON="$(command -v python3)"
umask 077
mkdir -p "$harness_root/.state"
evaluation_root="$(mktemp -d "$harness_root/.state/code-workflow.XXXXXX")"
mkdir "$evaluation_root/fixtures"
cp -R "$harness_root/docs/examples/delivery-evaluation/fixtures/code" "$evaluation_root/fixtures/code"
code_repo="$evaluation_root/fixtures/code"
git -C "$code_repo" init -q
git -C "$code_repo" add tariff.py test_tariff.py .gitignore
git -C "$code_repo" commit -S -m "Create synthetic workflow fixture"
fixture_base="$(git -C "$code_repo" rev-parse HEAD)"
git -C "$code_repo" log -1 --format='%H %G?'
printf 'Evaluation directory: %s\n' "$evaluation_root"
```

Replace `FCC_PYTHON` if your reviewed FCC environment differs. Require a verified
`G` fixture signature. `COORDINATOR_PYTHON` deliberately selects Python for a
**new isolated pool** in this example; it need not equal `FCC_PYTHON`. Reuse that
same executable whenever reopening this pool. To use an existing production
pool instead, first inspect its recorded policy and allowed roots; do not copy
this initialization onto it or change its interpreter.

## 2. Establish the failing baseline

These commands execute the synthetic local code, not a model:

```bash
(
  cd "$code_repo"
  "$FCC_PYTHON" -B -m unittest -v
)
(
  cd "$code_repo"
  "$FCC_PYTHON" -B "$harness_root/docs/examples/code-workflow/verify_interval.py"
)
git -C "$code_repo" status --short
```

The visible suite must fail its four overnight subcases. The oracle must fail
with the incorrect midnight result, `AssertionError: (1439, 1439, 0)`.
Missing files, an unavailable interpreter or another setup error is **not** this
negative control. Inspect the failure before continuing. The checkout must
remain clean; `-B` and the fixture's `.gitignore` prevent bytecode artifacts from
being mistaken for edits.

## 3. Resolve the host-authored manifest

The next command copies the template into the private evaluation directory and
fills only the actual source, Python and external-oracle paths. Read the saved
manifest before executing it. Its commands are trusted host policy; never derive
commands to execute from an untrusted worker report.

```bash
python3 - "$harness_root" "$evaluation_root" "$FCC_PYTHON" <<'PYTHON'
import json
from pathlib import Path
import sys

harness = Path(sys.argv[1]).resolve(strict=True)
evaluation = Path(sys.argv[2]).resolve(strict=True)
python = str(Path(sys.argv[3]).absolute())
if not Path(python).is_file():
    raise SystemExit("Select the existing reviewed Python interpreter")
example = harness / "docs/examples/code-workflow"
spec = json.loads((example / "workflow.example.json").read_text())
spec["workdir"] = str(evaluation / "fixtures/code")
spec["checks"][0]["argv"][0] = python
spec["checks"][1]["argv"] = [python, "-B", str(example / "verify_interval.py")]
path = evaluation / "workflow-spec.json"
path.write_text(json.dumps(spec, indent=2) + "\n")
print(path.read_text())
PYTHON
```

The template selects North with `Read,Edit,Bash`, Nemotron with `Read`, at most
three rounds/six jobs, 20 turns per job, 180 seconds per job and 900 seconds
from workflow creation. Reporting is supplied separately. The two host commands
must both pass. For another task, review the task, tools, check commands and
budgets together; a descriptive `kind` does not create an assertion.

## 4. Initialize the private pool and save the workflow

```bash
"$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
  --state-dir "$evaluation_root/pool" init --allow-root "$code_repo"
"$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
  --state-dir "$evaluation_root/pool" create \
  --spec "$evaluation_root/workflow-spec.json" --key interval-fix-v1 \
  > "$evaluation_root/created.json"
workflow_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workflow_id"])' "$evaluation_root/created.json")"
printf 'Workflow ID: %s\n' "$workflow_id"
```

`create` saves state but launches nothing. Its deadline starts now, including
queue/driver delay. Retrying the same spec and key returns the same workflow;
changing that spec under the same key is rejected. This isolated state directory
is part of the example, not a way to replay a production task whose outcome is
unknown. Save `evaluation_root`, `workflow_id`, `fixture_base` and the absolute
coordinator executable in your private notes.

## 5. Run and inspect the terminal checkpoint

```bash
if "$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
    --state-dir "$evaluation_root/pool" run "$workflow_id" \
    > "$evaluation_root/checkpoint.json"; then
  printf 'Ready for host inspection.\n'
else
  printf 'Driver stopped without readiness; inspect the retained checkpoint.\n'
fi
cat "$evaluation_root/checkpoint.json"
```

Progress goes to stderr and the JSON checkpoint to stdout. Exit 0 means `ready`;
other terminal outcomes or a local wait expiry return 2. If not ready, inspect
`state`, `phase`, `reason`, `active_job_id`, findings and check evidence. Do not
continue the acceptance steps below as though the workflow passed.

A ready checkpoint should show a candidate ID, passing required checks,
candidate-bound approval and `independently_accepted: false`. The last value is
intentional: host acceptance remains a separate decision.

## 6. Inspect the candidate, receipts and original checkout

Run this step only after `ready`. The code reads saved metadata; it does not
apply the candidate or execute verification commands again.

```bash
candidate_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["candidate_id"])' "$evaluation_root/checkpoint.json")"
round_number="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["round"])' "$evaluation_root/checkpoint.json")"
"$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
  --state-dir "$evaluation_root/pool" candidate "$candidate_id" \
  > "$evaluation_root/candidate.json"
candidate_commit="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"])' "$evaluation_root/candidate.json")"
git -C "$code_repo" diff "$fixture_base" "$candidate_commit" --
cat "$evaluation_root/pool/workflows/$workflow_id/round-$round_number/checks/receipt.json"
git -C "$code_repo" status --short
test "$(git -C "$code_repo" rev-parse HEAD)" = "$fixture_base"
```

The candidate command revalidates the retained source, manifest and Git objects.
Inspect the **whole** diff: only `tariff.py` should change. Confirm both required
checks passed on that candidate. Read their referenced logs, including the
oracle's `function_cases: 12960`, and inspect the review in checkpoint history.
The original repository should remain clean on `fixture_base`; the candidate
lives in retained separate worktrees. Missing/tampered evidence is a failure,
not a reason to recreate a receipt by rerunning its command.

For a real project, integrate reviewed file changes through its normal signed
commit/PR procedure. The private unsigned `refs/harness/candidates/` commits are
transport objects; do not publish them as delivery history. This synthetic
example does not merge, push, deploy or automatically record accepted memory.

## 7. Resume, cancel or investigate an interrupted workflow

Restore the saved absolute paths, coordinator executable and workflow ID after
opening a new shell. Read status before deciding what to do:

```bash
"$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
  --state-dir "$evaluation_root/pool" status "$workflow_id"
```

For an inspected nonterminal workflow that still has time, continue the same ID
with `run`; do not create a replacement workflow. A driver interrupt leaves
saved jobs alive. To request cancellation instead:

```bash
"$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
  --state-dir "$evaluation_root/pool" cancel "$workflow_id"
"$COORDINATOR_PYTHON" "$harness_root/bin/coordinator-workflow" \
  --state-dir "$evaluation_root/pool" status "$workflow_id"
```

Inspect `execution_may_be_live` and `host_checks_may_be_live`. Use `advance` or
`run` to reconcile a still-cancelling workflow, then verify actual ownership and
partial effects. A terminal `uncertain` outcome is not automatically resumable;
inspect retained jobs/check intents before any deliberate new campaign. An
expired deadline is not reset by reconnecting. Required manual/skipped checks
need host action, and repeated candidate trees stop a stalled repair loop.

See [the workflow reference](../../CODE_WORKFLOWS.md) for every field and bound,
and [the validation record](../../VALIDATION.md) for actual runs. The successful
live interval campaign needed one round; multi-round repair/recovery has
separate deterministic fixture coverage. Earlier unsuccessful campaigns remain
part of the evidence.
