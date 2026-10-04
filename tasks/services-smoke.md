# Offline services fixture

Call `mcp__services__services_status` exactly once with `{}`. This is the only
task tool permitted. Do not call service-specific status/identity probes, read
workplace content, send messages, write files, use a shell, or access the desktop.

Inspect the actual returned capability and prerequisite summary. Distinguish
catalog/configuration readiness from authenticated service or target access.
Report that authentication and target access were not verified by this offline
task. Do not infer successful login from a configured hostname or installed CLI.

Then publish exactly one report using `mcp__reporting__report_result` with the outcome, the
observed offline/catalog facts as evidence, no changes, and any real blockers.
If the reporting tool rejects the report with `INVALID_REPORT` and explicitly
returns `recorded:false`, correct only the report arguments and submit again,
with at most two validation corrections. Do not repeat the services call during
reporting, retry any other error, or submit after a report was recorded. Finish
after the first successful `recorded:true` publication without further tool calls.
The orchestrator independently
checks the calls and their returned results; a self-report alone is insufficient.
