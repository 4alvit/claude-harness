# Kronos research profiles

Kronos is an optional connection to the existing Robinhood research MCP service
on `mp`. It reads saved research scenarios; it does not provide brokerage access
or orders. No model, provider downloader, scheduler or HA bridge is installed by
these profiles. The existing research timer remains the sole scheduled producer.

## Install and select

The host running Harness needs SSH, an existing `mp` host alias, a trusted host
key, noninteractive authentication and access to the installed remote executable:

```sh
ssh -T -o BatchMode=yes -o ConnectTimeout=30 mp \
  /home/alvit/.local/share/robinhood-research/bin/robinhood-research
```

That command is a stdio MCP server, not a human report. Stop a manual probe when
finished. Do not disable SSH host-key checks. For another host, edit the ignored
profile JSON's command/args explicitly; never put credentials in tracked files.

Generate the optional read profile for the installation's backend:

```sh
python3 bin/setup --profile kronos
python3 bin/harness profiles --backend fcc
python3 bin/harness run --backend fcc --profile kronos --model north \
  --timeout 300 --max-turns 6 \
  --only-tools mcp__kronos__watchlist_brief,mcp__kronos__forecast_quality \
  --prompt 'Read the saved brief and quality. Report targets, joint-valid median and P10–P90, sample counts and limitations. Do not generate forecasts.'
```

For a Claude-only installation, generate with
`python3 bin/setup --backend claude-native --profile kronos`, then select
`--backend claude-native --model sonnet` in the run. Claude authentication is
configured separately. Neither profile is added to default setup or `full`.
Setup records the chosen installation backend; do not use it merely to inspect
another backend on a shared live installation.

## Exact capabilities

`kronos` grants four saved-result operations: `research_status`,
`watchlist_brief`, `forecast_history` and `forecast_quality`. It grants no native
file, shell, desktop or browser tools. Coordinator clients discover these same
exact names through the capability catalog and may select read mode.

`kronos-forecast` additionally grants `forecast`; generate it only when needed:
`python3 bin/setup --profile kronos-forecast`. Forecast fetches provider data,
loads the remote model and persists a new result. It is classified as an action,
not a read. A direct user request and shared-host capacity coordination are
required before invocation; profile selection itself is not permission.
Horizon 1 is the default. Horizon 5 needs an explicit request and separate
runtime qualification; it is not assumed to fit the existing scheduled budget.

## Interpret and verify results

Use `summary.joint_valid_summary` (`valid_ohlcva_paths_only`) for the displayed
median and range, with path/sample counts. Do not silently fall back to the
different finite-positive-close population. Multiply fractional returns by 100;
`return_quantiles.p50` is the median and `expected_return` is the mean.
Backend outcome-quality metrics can have a different population; preserve their
definition rather than claiming they validate the displayed median.

Keep as_of, generated_at, horizon, timing, targets and quality flags. A target
timestamp without a timezone remains without one. Calendar gaps and weekends
matter; age alone does not prove staleness. Zero measured outcomes means no
measured accuracy. P10–P90 and scenario fractions are uncalibrated. The model is
unvalidated and retained backtests underperformed a no-change baseline; these
are research scenarios, not trading recommendations.

The separately maintained [English HA Forecasts view](https://h7.2560801.xyz/robinhood-portfolio/forecasts)
shows saved SPY/QQQ scenarios and quality. Its delivery is independent of Harness
qualification and does not prove a successful MCP call in a particular run.

## Host observations and model reports

When a `kronos` run selects both `watchlist_brief` and `forecast_quality`, the
runner retains a separate `host_observations` result and
`host-saved-research.json`. It links actual tool calls to successful responses,
validates their saved-result shape, population, counts, finite ordered quantiles
and timestamp syntax, then formats percentages and exact timestamps deterministically.
This preserves reported timing; it does not prove chronology or prospective
availability. Naive timestamps remain explicitly timezone-unspecified.
It preserves quality flags as data and explicitly reports unavailable assets.

The coordinator derives this object again from the retained transcript rather
than trusting a stored host blob or the model's narrative. Its compact result
exposes `host_observations` separately from `worker_report`; use the former for
source figures and the latter for the model's interpretation. Neither is an
automatic task acceptance or a proof of provider authenticity. Model output and
its original report are preserved, not rewritten or silently approved.

Projection fails closed on missing/duplicate/unlinked/error tool responses,
new-forecast calls, invalid data or bounds. Current bounds are an 8 MiB retained
transcript, up to 16 assets and a complete compact summary of at most 2000
characters; exceeding a bound produces `available: false`, not a truncated
success. This projection is specific to the saved-read profile and does not
qualify new forecasts or historical-backtest metrics.

Three bounded FCC read trials on 2026-11-07 reached the real saved-data service.
Both North trials and the Lightning trial omitted required details from their
model summaries, despite successful self-reports. Replaying their retained
responses through the host projection preserved the percent units, population,
counts and exact timestamp offsets/precision. This is finite saved-read/replay
qualification, not a reliability guarantee for every model or authenticated
native-Claude live acceptance. No new forecast was requested.

To print the source summary of a completed run without another model request,
replace `RUN_ID` below with its actual run ID:

```sh
python3 -c 'import json; r=json.load(open(".runs/RUN_ID/result.json")); o=r.get("host_observations",{}); print(o.get("summary",o.get("reason","No saved-source projection; inspect run evidence.")))'
```

## Timeouts and troubleshooting

These profiles request a 180-second MCP startup/connect allowance and
900-second tool/stdio-idle allowances through Claude's MCP environment variables.
The run's own `--timeout` and deadline still take precedence; these settings do
not extend the task indefinitely. See [Claude environment variables](https://code.claude.com/docs/en/env-vars).

For SSH failures, check the selected host alias, executable path, host key and
noninteractive authentication. A connection timeout is not a missing forecast.
For empty saved data, report it; do not start inference automatically. For a
missing profile regenerate its ignored JSON after updating source. Restrict
`--only-tools` when a task needs fewer operations. A failed tool result or model
self-report is not successful acceptance; retain the run and verify actual tool
results against the final text, especially populations, percent scaling and dates.

## Qualification boundaries

Offline tests must verify profile isolation, coordinator read/action metadata,
config filtering, conditional population instructions and actual launch preparation.
Native and FCC preparation are separate from authenticated live execution.
A live read smoke must actually call saved-result tools and reproduce their
numbers and caveats. A successful read smoke does not qualify new inference,
forecast runtime, trading performance or every coordinator client.
