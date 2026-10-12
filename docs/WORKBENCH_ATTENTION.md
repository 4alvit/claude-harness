# Workbench attention and observed activity

The Attention panel brings work needing owner review into one view across the
configured Workbench projects. It is a presentation of host records, not another
agent or a background model loop. It adds no worker instructions, MCP tools,
provider calls or frontend dependencies.

## Use the panel

Open Workbench and expand **Attention**. Review inspection/error items first,
then completed jobs and plan proposals. Select an item to switch to its project
and open the existing job or plan details. The **All workspaces** and current
workspace filter, pagination and sidebar counts help locate work without opening
every project in turn. Each page contains at most twelve items.

Opening an item only reads it. Acceptance, cancellation, plan dispatch and
uncertain-effect resolution remain separate explicit actions in the existing
detail dialogs. A completed process still needs independent inspection. Plan
acceptance does not rewrite each child job as independently accepted.

Completed planner/step jobs represented by a live or accepted plan do not
produce duplicate review requests. Failed or uncertain child jobs still need
inspection. An operator-resolved failure is retained in job history but no longer
asks for the same inspection in Attention.

This view covers jobs and plans owned by this Workbench instance. It does not
automatically discover jobs in another Workbench instance, the separate MCP
coordinator pool, or arbitrary interactive Claude/Codex/OpenCode/agy terminals.

## What the host actually observes

Job summaries and live job inspection include an additive `observation` object:

- `reason_code` and `reason`: the host's current explanation. Queue reasons
  distinguish an unresolved workspace, provider cooldown, a busy workspace,
  occupied execution slots and ordinary dispatch waiting.
- `elapsed_seconds`: finite nonnegative seconds since queue submission for a
  queued job or since launch for a started job. Terminal durations stop at
  `finished_at`. Unknown historical timestamps produce `null`.
- `quiet_seconds`: seconds without stdout/stderr bytes while a job is running,
  measured from the last receipt or launch before the first bytes. This is not a
  model-progress timer; it is `null` when the host cannot establish that interval.
- `last_output_at`: the host receipt time of the latest stdout/stderr bytes, as
  Unix seconds, or `null` when no such receipt is known.
- `output_bytes`: raw bytes observed across stdout and stderr, or `null` when
  historical output accounting is unavailable. This is neither tokens nor cost.
- `blocking_job_id`, when present: the job preventing another launch in the
  same workspace.

After thirty quiet seconds, `running_quiet` makes the absence of output explicit.
It does not classify the process as hung, change its outcome, extend its budget
or trigger retries. Some providers buffer output; FCC may print its result only
at completion while its internal run log is receiving events. The view cannot
infer which file, tool or model step is active from silence. The UI rounds time
for readability; a browser refresh is not new provider activity.

Cancellation requested by the owner is shown as pending while the existing
supervisor confirms termination. A cancellation request is not proof of exit.
An interrupted or unconfirmed process retains the existing uncertainty rules.

## Architecture and bounds

`workbench/jobs.py` observes subprocess stream receipts and derives a detached
observation for readers. It retains byte counts and receipt timestamps with
normal lifecycle persistence; it does not write SQLite for every output chunk.
Derived queue reasons and elapsed timers are not persisted as authoritative
state. Existing records remain readable without a database migration or invented
historical receipt times.

The authenticated `/api/state` response passes compact summaries through
`workbench/operations.py`. Raw output stays in on-demand job inspection. Active,
uncertain and unresolved actionable jobs remain visible even after one hundred
newer historical jobs. Other history is limited to one hundred summaries; the
existing five-hundred-job store bound remains in force.

The frontend derives attention from host lifecycle state and plan membership,
using plain DOM elements and the existing polling cycle. It retains keyboard
focus across refreshes, uses inert text for titles/reasons, and loads report and
artifact code only when a detail panel is opened. The observation does not alter
result verification, provider selection, scheduling or acceptance.

The design takes inspiration from [Habblaud](https://github.com/marmottajr/habblaud)'s
cross-project visibility. No Habblaud source, character renderer, hooks or plugins
are installed. A future optional office viewer would need an explicit adapter;
it should consume host records without acquiring independent approval authority.

## Install, upgrade and troubleshoot

Use the existing [Workbench installation and service upgrade](WORKBENCH.md)
procedure. Build the UI from the same checkout as the server with `npm ci
--ignore-scripts`, `npm run check` and `npm run build` in `workbench/ui`, then use
the documented service restart procedure. Keep its state directory and provider
configuration. A pushed or merged PR does not upgrade a running service.

- **The panel is absent:** verify the service checkout and revision, rebuild
  that checkout's UI and reload the browser. Do not mix an old server with copied
  frontend files from another revision.
- **Output timing is unavailable:** the record may predate this feature, or no
  bytes have arrived. Inspect the raw result and the provider's bounded run
  evidence. Do not interpret missing timing as a failure.
- **A job remains queued:** read the queue reason. A provider cooldown expires
  automatically; an uncertain job requires inspection and explicit resolution.
  Retrying or changing providers is not an automatic response.
- **A completed job still needs review:** expected. Check its report, evidence
  and actual effects before choosing Accept.
- **The host disconnects:** the visible snapshot may be stale. Reconnect before
  concluding that work has stopped; browser disconnection does not establish
  process termination.
- **A separate FCC session is missing:** only this instance's supervised jobs
  are covered. Inspect the MCP coordinator separately using its own job ID.

Run `npm run test:browser` after building the UI and the focused observation/job
tests before the required repository suite. See [Development](DEVELOPMENT.md)
for signed commits, pushing a feature branch, CI verification and deployment
boundaries. Measured test and bundle results belong in [Validation](VALIDATION.md).
