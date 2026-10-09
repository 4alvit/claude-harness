# Operation contracts, runtime identity and result panels

This reference describes the implemented host control plane. It does not add a
general command executor to workers. The design borrows the useful separation
of runtime identity, discoverable operations and optional views from
[PhreshOS](https://github.com/PhreshOS/system/tree/745a8a852ecaf4cbed992ffdde23c8df5bec8cc5).
No PhreshOS code, runtime, package or installer is required.

## One contract, explicit adapters

`lib/operation_contracts.py` defines an operation's name, description, input
schema, output schema and handler. A registry validates input before calling a
handler, validates the returned value and bounds its serialized response.
Malformed JSON, duplicate fields, nonfinite numbers and unknown fields in closed
schemas are rejected. The supported JSON Schema subset is intentional: objects,
arrays, scalar types, required/additional properties, enum/const, anyOf/oneOf,
length/count/range bounds, patterns and unique array items. Unsupported schema
keywords fail registration. It is not a complete JSON Schema implementation.

Discovery lists at most ten compact descriptors per page. `describe` loads the
full input and output schemas for one operation. Registry/CLI list and describe,
and the `operations` capability topic, do not open a pool,
start a scheduler or launch a worker. Validation after a handler is not a rollback:
if a mutating handler succeeds but its response is rejected or the connection
breaks, inspect the retained job using its ID or original idempotency key before
retrying. Never invent a new key merely to obtain a response.

`lib/coordinator_operations.py` owns these five operations:

- `coordinator.capabilities`: on-demand profile, model, job, memory, skill,
  recipe, operation or runtime discovery.
- `coordinator.submit`: the existing bounded, idempotent job submission policy.
- `coordinator.wait`: cursor-based events with a maximum twenty-second wait.
- `coordinator.result`: bounded report and provenance.
- `coordinator.cancel`: cooperative cancellation, not rollback of external work.

`lib/coordinator_mcp.py` maps them to the existing five `harness_*` tools.
OpenCode CLI, agy CLI, Claude CLI and other configured parent clients use the
same schemas and handlers; their installation remains described in
[Installation](INSTALLATION.md). The initial MCP catalog does not contain all
output schemas. Retrieve exactly the contract needed:

```json
{"topic":"operations","query":"result","limit":5}
```

Then call `harness_capabilities` with:

```json
{"topic":"operations","name":"coordinator.result"}
```

The equivalent host CLI is usable without an MCP client:

```bash
bin/coordinator-operations list --query result
bin/coordinator-operations describe coordinator.result
```

For execution, create a private JSON file containing a real existing job ID,
then substitute its absolute path and your actual pool directory:

```bash
bin/coordinator-operations --state-dir /absolute/existing/pool \
  execute coordinator.result --input-file /absolute/private/result-request.json
```

For job operations, the CLI reopens the pool's saved configuration. It does not silently replace
allowed roots, interpreter, runner, concurrency policy or idempotency records.
Submit uses the same existing dispatch behavior. The CLI is not a persistent
supervisor; keep the normal coordinator service/client connected for ongoing
queue reconciliation. Default response limit is 64 KiB and input limit is
128 KiB. Operation-specific limits can be smaller. Run both host CLIs with the
reviewed Python 3.14 environment described in [Installation](INSTALLATION.md).

Runtime diagnosis is an exception: executing `coordinator.capabilities` with
`{"topic":"runtime"}` uses a read-only inspection path, even for an absent or
incompatible pool. It reports compatibility without enrolling or altering the
pool. Save that JSON in a private file and pass it to `execute` as above.

## Runtime compatibility and safe upgrades

Use `harness_capabilities` with `{"topic":"runtime"}` or the corresponding
`coordinator.capabilities` operation. The response identifies the loaded
coordinator with an instance ID, PID, import timestamp, source root, checkout
revision at import, loaded source fingerprint, loaded-code fingerprint and its
explicit module scope. The revision is not proof of a clean checkout: uncommitted
Python source is included in the separate source fingerprint.

The source fingerprint covers `lib/*.py`, `bin/harness` and `bin/harness-mcp`.
The executable-code comparison covers the explicitly reported coordinator and
runtime modules, including cached bytecode checks. Documentation, skills,
generated configuration and UI files are outside this fingerprint. It is not a
signature of the entire installation or proof that every dependency is identical.

The fingerprint is captured at module import, not reconstructed from the current
checkout when a new Store is opened. An observed source change permanently marks
that participant stale, even if files are restored. Guarded write transactions
check compatibility on entry and before commit; reconciliation and dispatch
also check before proceeding. A stale process refuses queue mutations instead
of changing a valid job to `uncertain` because a new task builder disagrees with
its cached code. Read-only runtime diagnostics, job lists, results and event waits
remain available in that already-open server. Another current participant can
continue making progress. Stale-process waits do not reconcile jobs themselves.

An additive `runtime_compatibility` record stores the pool's compatibility epoch.
Version 1 is the first guarded implementation. Incompatible versions refuse
enrollment and writes; do not edit the epoch by hand. Original startup policy,
jobs, append-only event history and idempotency keys remain intact. Same-epoch
participants are protocol-compatible, not necessarily identical source builds.
This mechanism does not synchronize a live filesystem upgrade and cannot revoke
an external action that already began. It is an upgrade guard, not a sandbox.

**Older processes without this guard cannot be fenced retroactively.** The first
upgrade therefore still requires stopping/reconnecting every parent sharing the
pool, including idle clients: they may run background reconciliation. Follow
[the upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation):

1. Record checkout revision, active job IDs and the clients/services using it.
2. Finish or deliberately cancel active work; inspect partial actions. Stop the
   affected coordinator/supervisor processes through their normal client/service
   lifecycle before changing source.
3. Install the reviewed revision, regenerate local configuration where required,
   rebuild the Workbench UI and restart/reconnect every affected client.
4. Inspect runtime metadata through each real client. Require
   `source_matches_loaded`, `pool_compatible` and `mutation_allowed` to be true,
   and compare the loaded source fingerprint with the intended installation.
5. Read the original jobs/events, then perform a small independent acceptance
   check. A fresh standalone CLI process does not prove an old chat reconnected.

If the runtime reports stale source, reconnect the client; do not resubmit jobs.
If the pool epoch is incompatible, preserve the pool and use its compatible
reviewed version or an explicit migration. If a legacy mixed-version process
already wrote `uncertain`, inspect the same run's evidence and event history;
this feature does not erase that event or replay the task. See
[Troubleshooting](TROUBLESHOOTING.md) for recovery boundaries.

## Workbench results and artifacts

`workbench/operations.py` uses the same registry implementation with a separate
read-only namespace: `workbench.job.inspect`, `workbench.job.result` and
`workbench.artifact.read`. These are owner operations, not new worker tools or
additional parent MCP tools. Existing job mutations retain their own explicit
HTTP routes. This is not yet a catalog of every Workbench administrative action.

Authenticated HTTP discovery is `GET /api/operations` with optional `query`,
`limit` and `offset`. `GET /api/operations/<name>` describes one operation;
`POST /api/operations/<name>` accepts its input object. POST still requires the
normal session's `X-CSRF-Token`; Host/Origin, session and LAN rules are unchanged.
The UI convenience routes use the same registry:

- `GET /api/jobs/<id>` reads the job and raw output.
- `GET /api/jobs/<id>/result` reads a structured report and artifact descriptors.
- `GET /api/jobs/<id>/artifacts/<artifact-id>` returns the validated bytes.

The host CLI reads the existing SQLite job state in read-only mode without
constructing JobManager or starting recovery/dispatch:

```bash
bin/workbench-operations list
bin/workbench-operations describe workbench.job.result
bin/workbench-operations --state-dir /absolute/workbench/state \
  execute workbench.job.result --input-file /absolute/private/job-request.json
```

The input for that final example is `{"job_id":"job-REPLACE_WITH_REAL_ID"}`.
Use `--config` before the subcommand if the service uses a custom configuration.
For `workbench.artifact.read`, supply both `job_id` and the descriptor's
`artifact_id`; the JSON result encodes bytes as base64. Both host CLIs reject the
delegated-worker environment. This prevents accidental recursion; it is not an
OS security boundary against the same account with unrestricted shell access.

For FCC jobs, the result reader requires a completed job, the unchanged provider
policy, a configured absolute `bin/harness`, and matching persisted run ID,
workdir and original task. It opens only that run's `artifacts/` directory. It
does not follow paths mentioned in model prose or the envelope's artifact path.
Structured reports additionally pass the existing nonce/directory/fingerprint
checks. Other providers, running jobs, old incomplete records and changed
provider configurations retain raw output plus an explanatory notice; they do
not gain filesystem browsing. There is no backfill of unbound historical files.

Artifact reads use pinned directory descriptors, reject symlinks, hard links,
special files and changing reads, and require current-user ownership. A result
scan visits at most 128 entries, lists at most 32 files, descends three directory
levels and reads at most 16 MiB, with a 2 MiB individual-file limit. The descriptor
ID binds run, relative name and SHA-256 contents; changed files require a refreshed
manifest. Omitted/unsafe/oversized entries set `artifacts_truncated`. Selection
when a directory exceeds these bounds follows filesystem traversal order; the
returned bounded list is sorted by name. Workbench's explicit JSON response
ceiling is 4 MiB for base64 transport and worst-case JSON escaping of bounded raw
output; this does not increase coordinator limits. Existing job records are
bounded at 4 MiB when read through the host CLI. Control bytes in raw output are
preserved as valid escaped JSON; operation input strings still reject NUL.

The detail module and its stylesheet load only when a job is opened. It presents
the worker report, evidence, changes, blockers, safe text/raster previews and
downloads. Raw output, cancellation, resolution and explicit acceptance remain
available. HTML/SVG are downloads; nothing executes worker-authored scripts or
loads worker-specified remote URLs. Report previews keep at most sixteen entries
per list and 1,024 characters per entry; truncation is stated. Worker success is
never displayed as independent acceptance without the saved owner acceptance.

`workbench/ui/build.mjs` generates an exact asset manifest. The server serves
only index/entry assets and manifest-listed flat JS/CSS files, not arbitrary
paths or stale unlisted chunks. Rebuild and reload after changing UI source.
If a detail chunk cannot load, rebuild the UI and reload the page; if evidence
cannot be verified, inspect the original run and provider policy rather than
loosening filesystem checks. A valid report is still a worker self-report, not
proof that its assertions are true.

## Verification and publishing

Focused offline tests cover strict contracts, cross-adapter behavior, runtime
drift/epochs/rollback, evidence binding, artifact substitution and unsafe files.
The UI fixture uses the repository's isolated headless Playwright installation;
it neither attaches to a personal browser nor calls a model:

```bash
cd workbench/ui
npm ci --ignore-scripts
npm run check
npm run build
npm run test:browser
```

Install the optional pinned browser runtime as described in
[Installation](INSTALLATION.md) if it is missing. Then run the complete offline
suite from the repository root with `bash scripts/test.sh -v`. See
[Development](DEVELOPMENT.md) for signed commits, feature-branch push, PR review
and CI. A green source PR and merge do not update an already-running process;
deploy separately using the stop/reconnect procedure above. Validation records
must distinguish fixture results, actual source revision and live acceptance.
