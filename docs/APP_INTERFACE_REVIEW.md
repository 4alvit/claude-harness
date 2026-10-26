# Working screens: design and verification

The optional `app-interface-review` skill applies a compact design-and-check
workflow to dashboards, settings and other working screens. It is inspired by
[Taste Skill v2.1.5](https://github.com/Leonxlnx/taste-skill/releases/tag/v2.1.5),
reviewed at commit
[`12af471`](https://github.com/Leonxlnx/taste-skill/tree/12af471f627f866411b4bd785b19646d3672784c).
The upstream repository is MIT licensed. This project independently implements
selected ideas; it does not bundle upstream code, prompts, styles or its browser
driver.

![Bounded application-interface review](assets/app-interface-review.svg)

## What we adopt

A working screen begins with a user's action, the current workspace and actual
data sources. Its title and controls must remain understandable when a task
fails, when no rows are retained, on a narrow screen and in a longer translation.
An attractive chart is useful only when its inputs, units, time period and
meaning are known. Production counts come from the existing API; examples in
tests are explicitly synthetic. A retained sample is not a complete history.

Reuse the product's components and visual language. Do not randomly choose a
new style on each task. Distinguish no activity from unknown activity, an empty
view from a first-ever visit, process completion from acceptance, and an old
snapshot from a current successful fetch. Keep useful old data visible during
a refresh failure, with clear freshness information.

The cycle is: inspect the current screen, fix up to three important problems,
verify the production build and ask a different reviewer to inspect the result.
There are at most three repair passes within the existing task budget. A skipped
screen, missing measurement or unavailable browser is an explicit gap, never a
passing inspection.

## Use without growing every worker's context

The bundled [skill](../skills/app-interface-review/SKILL.md) is selected only
when needed. It does not grant tools or execute a browser. Normal jobs load none
of its instructions. The complete upstream skill is about 39.5 KB, and its app
reference adds about 85.4 KB before the 74.2 KB app catalog; those are source
file sizes, not token counts. They are not injected into this harness.

After the normal [source upgrade](INSTALLATION.md#upgrade-an-existing-installation),
discover the pack with `python3 bin/harness skills` or
`harness_capabilities` using `{"topic":"skills","query":"app-interface-review"}`.
There are no additional runtime packages. The existing native Claude setup
works on macOS and Linux. FCC users choose their explicitly reviewed model as
usual; the skill does not create a provider or a free-model entitlement.

For a source-only review, create `/absolute/path/ui-review.txt` with the actual
repository and screen targets, then run:

```bash
python3 bin/harness run --backend claude-native --auth subscription \
  --model sonnet --profile workspace --workdir /absolute/path/to/project \
  --only-tools Read,Glob,Grep --skill app-interface-review \
  --timeout 300 --max-turns 12 --task-file /absolute/path/ui-review.txt
```

Example review task:

> Review the Workbench workspace screen in workbench/ui/src/index.html,
> app.js and style.css. Follow the relevant data sources in workbench/server.py.
> Check whether workspace filters, retained history and refresh errors are
> represented honestly. Return up to three actionable findings with source
> locations. Do not edit files or execute commands. Mark visual checks as not run.

For an authorized implementation task, select `Read,Glob,Grep,Edit,Write,Bash`
and give the exact permitted edits and local test commands in the task file.
Bash permits much more than testing: the allowlist is not a filesystem or
network sandbox. A separate reviewer should receive the changed paths, task
criteria, build/test results and screenshots, with read-only tools unless more
are explicitly required. A reviewer's confident prose alone does not grant
acceptance. MCP submissions use the same `skills: ["app-interface-review"]`
field with the normal profile, mode, tools and budgets.

## Workbench changes and verification

The workspace heading and actions precede the attention queue, so an active
queue does not hide which project is being operated on. Attention counts and
activity summaries follow the selected workspace scope. An empty jobs view
describes the retained view rather than claiming that the project never had a
job. Snapshot status records the last successful complete refresh; a connection
failure leaves that snapshot visible and identifies it as stale.

A malformed state response also leaves the previous usable snapshot and its
timestamp intact. The timestamp advances only after the replacement can be
rendered. Data-dependent views render before terminal reconciliation so a
rejected snapshot does not reset an established terminal connection.
Closing plan details or losing authentication invalidates outstanding
detail requests; an older response cannot replace a reopened plan or change
its available actions. A newly opened dialog can request current data without
waiting for a previous request to time out.

These changes use the existing API and components. They add no chart library,
external font, runtime CDN or second browser driver. The four translated
catalogs maintain the English, Russian, German, Spanish and French interface.

Run checks from a checkout with the existing reviewed frontend dependencies:

```bash
npm --prefix workbench/ui run check
npm --prefix workbench/ui run build
npm --prefix workbench/ui run test:browser
python3 scripts/docs.py check
```

The browser suite needs the repository's Playwright and Chromium fixture setup;
see [development](DEVELOPMENT.md) and [headless setup](HEADLESS_BROWSER.md).
`HEADLESS_PLAYWRIGHT_ROOT` may point to an existing reviewed Playwright package.
Set `PLAYWRIGHT_BROWSERS_PATH` to the matching browser installation directory
when it is outside the default cache (for example, `$PWD/.vendor/playwright`
after the repository's optional headless setup). The package path and browser
cache path are different settings; both must match the pinned version.
`WORKBENCH_UI_TEST_ARTIFACTS` saves the suite's selected screenshots to a private
directory. The suite serves the production build on loopback with synthetic
state; it does not contact models or alter live jobs. See
[validation](VALIDATION.md) for actual checks and [UI performance](UI_PERFORMANCE.md)
for recorded bundle measurements.

## Optional upstream inspector and its limits

Upstream `inspect.mjs --app` is a useful additional design opinion. Review and
pin a separate checkout before executing it. It requires Node 22+ and an
installed Chrome, Edge or Chromium. For an explicitly authorized local fixture:

```bash
node /reviewed/taste-skill/skills/taste-skill/scripts/inspect.mjs \
  http://127.0.0.1:4173 --app --widths 1440,768,390 \
  --out /private/path/taste-inspection
```

This is an optional example, not an installed harness command. The upstream
driver creates a temporary browser profile; it does not inherit the logged-in
Workbench session. Verify that screenshots show the intended app, not its login
screen. Pages can make network requests; the inspector does not isolate them.
Some missing probes are tolerated by upstream code, so zero exit status does
not prove complete inspection. Its aesthetic thresholds are not universal
accessibility or correctness requirements. It cannot establish the truth of
numbers or automatically exercise every empty/error/loading state.

Our acceptance remains the existing browser fixtures, inspected screenshots,
source review and the operator's task criteria. Upstream self-reported visual
scores are not a benchmark of our product. No upstream inspector or real-account
browser session was executed for this adoption unless separately recorded in
the validation log.

## Troubleshooting

- If the skill is missing, check the checkout/version and exact name, then
  follow the coherent upgrade procedure for already-running coordinators.
- If a browser check cannot start, check the reviewed Playwright path and its
  installed Chromium. Do not bypass authentication or call a login screenshot
  a successful app inspection.
- If a count appears inconsistent, compare the selected workspace and retained
  API sample first. Do not invent history to fill an empty view.
- If snapshot status is stale, restore the connection and refresh. The timestamp
  advances only after a successful state load; changing a filter cannot refresh
  the underlying observation.
