# Coordinator idle operation and measurement

The coordinator must remain inexpensive when many parent chats are connected
but no job needs work. Each stdio connection still needs its own protocol
process; process count alone does not establish a leak. Background queue
maintenance is shared across the pool instead of multiplied by that count.

## Ownership and progress

```mermaid
flowchart LR
    A[Parent chat A] --> P[Stdio client A]
    B[Parent chat B] --> Q[Stdio client B]
    C[Parent chat C] --> R[Stdio client C]
    P --> L{Permanent kernel lock}
    Q --> L
    R --> L
    L -->|One owner| D[Read-only work probe]
    D -->|No actionable change| W[Wait]
    W --> D
    D -->|Work ready| V[Verify complete runtime content]
    V --> T[Transactional reservation or reconciliation]
    T --> E[Owned worker and retained evidence]
    style L fill:#ede9fe,stroke:#7c3aed,color:#111827
    style D fill:#dbeafe,stroke:#2563eb,color:#111827
    style V fill:#fef3c7,stroke:#d97706,color:#111827
    style T fill:#dcfce7,stroke:#16a34a,color:#111827
```

An initialized client takes an exclusive nonblocking `flock` on the pool's
`maintenance.lock`. Followers only check the lock; they do not open the jobs
database or read runtime source contents for background work. The owner runs
the existing two-second maintenance cadence. An empty queue uses read-only
SQLite probes, without beginning a writer transaction. A queue blocked by
capacity also avoids an empty writer transaction. A candidate observed by the
read-only probe is selected again inside the actual write transaction.

The lock file is permanent. Never remove it to release ownership: replacing
its inode could split ownership between different files. The implementation
checks lock identity before and after acquisition and rejects unsafe paths.
An already-held lease is also rechecked before each maintenance pass. A process exit releases the
kernel lock. EOF requests maintenance shutdown; the lock remains held until
the maintainer stops or its process exits. If that interrupts reconciliation,
the next owner inspects the persisted state without replaying uncertain work.
Another initialized client can then take over.
There is no extra daemon, wall-clock leader lease or automatic idle disconnect
that would cause a parent to reconnect repeatedly.

`uncertain` is still a reserved slot, never a completed job or permission to
replay. Changes in retained evidence or worker/execution lock ownership trigger
reinspection. Unchanged uncertainty becomes eligible for a full audit after
60 seconds, on the next maintenance pass, covering evidence outside the cheap
observation set. These hints
only schedule inspection: the original evidence and ownership checks remain
responsible for every state transition.

An unreadable ownership hint or an inspection error escaping a job's normal
evidence checks keeps that job's reservation; the tick reports its ID in
`deferred_jobs`. Maintenance
continues for other jobs, including queued deadlines. The MCP server emits a
generic warning at most once per minute without including private paths or job
content. Invalid cheap hints are checked again on the next pass; readable,
unchanged hints with a deeper inspection failure retain the 60-second audit
interval. Repair the original retained files through the normal recovery
procedure; a failed inspection is never proof that an owner exited. A runtime
identity mismatch still aborts the entire tick instead of being deferred.

Explicit operations can still reconcile or dispatch transactionally. The
shared owner limits background duplication; it does not replace SQLite's
reservation guarantees. After all parent connections close, detached workers
can finish, but queued work needs a parent coordinator to reconnect.

## Runtime checks remain strict before changes

Read-only runtime diagnostics reuse content digests when a source's device,
inode, mode, link count, size, modification time and change time are unchanged.
The source file list is refreshed too. Diagnostic responses identify this as
`source_check: "metadata-cached"`.

`assert_current()` still rereads and hashes all covered source contents before
mutations; it never grants permission using only cached metadata. An explicit
`RuntimeIdentity.status(strict=True)` also performs full content verification
and reports `source_check: "content"`. Thread synchronization protects the
cache and the permanent stale latch. A changed-then-restored source cannot
make an already stale participant current again. Bounded, nonblocking source
reads reject links and changes observed during verification.

The pool-version probe rejects symlinks and nonregular database paths before
opening SQLite, so a FIFO cannot block diagnostics indefinitely. SQLite
read-only access may still update shared-memory coordination files. Inspect a
private copy when preservation of every original file's metadata is required.

These checks are a cooperating-process upgrade guard, not a filesystem sandbox
or a lock against arbitrary edits by another process. A coordinated upgrade
still requires stopping every old participant. See
[installation](INSTALLATION.md#step-2-disconnect-stop-and-back-up).

## Stop an unused installation

1. Inspect job states and actual worker/execution ownership. Preserve all
   results, worktrees, and unresolved `uncertain` jobs. An empty `running` count
   alone does not prove a detached runner has stopped.
2. Disable the parent's `fcc-harness` MCP connection before stopping its stdio
   processes. For Codex, the user-level configuration supports
   `enabled = false` in the existing `[mcp_servers.fcc-harness]` table. Preserve
   the command, environment and all other entries. Do not assume a config edit
   terminated existing connections: check the process inventory.
3. Disconnect or terminate only verified processes for this installation,
   rechecking the command and identity immediately before signalling. Avoid
   broad `pkill python`, process-name matches or killing the parent app with
   unrelated chats. If a new process appears, resolve the parent's connection
   setting rather than repeatedly killing it.
4. If the optional Workbench and isolated proxies are unused, stop them with
   their own controllers. The normal shared FCC service is separate.

On macOS, from the installation root, using its reviewed Python environment
(Linux operators use the systemd procedure in [Workbench](WORKBENCH.md)):

```bash
# This example uses the existing FCC-mode interpreter; native-only installs
# use their Workbench interpreter instead.
"$HOME/.local/share/uv/tools/free-claude-code/bin/python" -m workbench.service stop
bin/proxy stop
bin/proxy stop --local-only
```

Proxy controllers only stop processes they can authenticate. If an optional
proxy belongs to another checkout, run that checkout's controller. Do not
delete an ownership receipt and guess the PID. Workbench `stop` unloads its
launchd job without deleting user state; its installed plist remains available
for an explicit start or a later login. A permanent service removal is a
separate `uninstall` action.

To resume an intentionally stopped installation, start only the services needed
by its backend and re-enable the parent connection. For native Claude, do not
start FCC proxies. Verify the runtime fingerprint from the actual parent chat.
Do not disable antivirus protection or add filesystem exclusions to conceal
an application generating excessive events.

## Reproducible isolated benchmark

```bash
python3 scripts/benchmark-coordinator-idle.py --clients 8 --seconds 20
```

This creates an empty disposable pool, initializes real stdio clients, excludes
startup from the measurement, measures accumulated process CPU, and closes and
reaps every client afterwards. It does not call a model, configure services or
open production state. `--root /absolute/path/to/checkout` compares a different
source revision using the same driver. Supported bounds are 1–32 clients and
5–60 seconds. One full CPU core is 100%; very small results are limited by `ps`
CPU-time resolution. Database file timestamps are supporting observations, not
proof that no transient SQLite access occurred.

This benchmark covers an empty pool. It does not reproduce an installation's
uncertain history, active workloads, antivirus activity or total system power.
Test those separately and do not extrapolate the result to paid-provider cost
or battery lifetime. Regression tests cover ownership handoff, idle I/O,
uncertain recovery and mutation fencing; see [validation](VALIDATION.md).

## Observed incident on 2026-10-16

On the maintained Apple Silicon Mac, 83 old stdio processes were connected
while the pool contained no queued/running/dispatching/cancelling work. Its one
uncertain job held neither worker nor execution lease. A 20-second observation
measured about 202% aggregate harness CPU. The matching parent connection was
disabled and the 83 verified processes were terminated, retaining the database
and uncertainty. No unrelated Python process or security service was stopped.

After stopping, a separate 20-second sample measured zero harness CPU and about
6% aggregate Defender CPU. Battery telemetry snapshots changed from roughly
80 W system load and 6 W battery charging to 55 W and 31 W respectively; charge
rose from 7% to 8%. These are observed stopping effects, not a before/after
benchmark of the patched implementation. Other applications remained active;
telemetry snapshots are not synchronized interval-average power measurements.
The initial local Defender sampler counted only its extension (about 109%);
that partial sample must not be compared as though it covered all components.

The local installation remains stopped until explicitly needed. Source
publication, installation and enabling the connection are separate operations.

A separate empty-pool comparison used eight real MCP processes for 20 seconds
on the same Mac. The old installed source consumed 1.55 CPU seconds (7.748% of
one core); the changed source consumed 0.01 CPU seconds (0.05%). This excludes
startup and model execution. The new run still changed the SQLite shared-memory
file timestamp during read-only probes: inexpensive idle does not mean zero
filesystem activity. All sixteen test processes exited and were reaped after
their respective measurements. These short samples are an observation, not a
performance guarantee; rerun the script on the deployment host.
