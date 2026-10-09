# Workbench UI

A same-origin, single-owner interface for the workbench HTTP and WebSocket server.
The browser uses no runtime CDN and never stores the login token in local storage.

```sh
cd workbench/ui
npm ci
npm run check
npm run build
```

The server serves `dist/index.html` and only the exact JS/CSS filenames listed in
`dist/asset-manifest.json`. The manifest has `version: 1`, `entry: "app.js"`, and
an `assets` array of plain filenames. It includes the entry, shared runtime chunk,
hashed job-detail chunk and stylesheets; no arbitrary file path is a public asset.
Generated assets and `node_modules` are ignored. Rebuild and reload the browser
after editing `src/`. Node 18 or later is required by the build dependency.

If this host cannot reach `registry.npmjs.org`, npm's equivalent registry endpoint
is usable with `npm ci --registry=https://registry.npmjs.com`.

The UI obtains a CSRF token from `/api/state`, attaches it to modifying requests,
and uses a cookie-authenticated WebSocket for the selected terminal. Reattaching
resets the local terminal before tmux redraws the screen. Connections retry with
bounded exponential backoff. Input frames are chunked below the host byte limit.

Job submissions carry a per-attempt idempotency key, retained after an uncertain
network result while the form inputs remain the same. The UI never retries a
submission automatically. A completed job is labeled **Needs review**; acceptance
and resolution of uncertain execution are separate, explicit owner actions.

Manual validation should include desktop and 390px mobile layouts, login, terminal
input and Ctrl-C, resize/reconnect, workspace switching, bounded job submission,
job output and failure feedback, and explicit review. Provider “Installed” status
means the host found an executable; it does not prove account or quota readiness.

## Deferred job results

Opening an existing job imports `src/job-detail.js` and loads `job-detail.css`.
The terminal, workspace list and submission forms do not load that module, its
stylesheet or any job-result endpoint until a job detail is opened. Small shared
esbuild helpers remain part of the initial load. The result module receives the
same authenticated API helper as the rest of the application; it does not read
tokens, create a second session or put credentials into artifact links.

The detail view keeps the task, status and process exit code, then shows the
worker summary, reported evidence, changes and blockers. Report provenance is
shown separately from owner acceptance. A successful worker report does not
accept a job. Cancel, accept and inspection actions retain their existing HTTP
operations and CSRF protection. Expand **Raw output** to inspect or copy the
original bounded process output, including when the structured-result endpoint
is unavailable. Running jobs without a report show an explicit empty state.

`GET /api/jobs/<id>/result` supplies the report and artifact descriptors.
`GET /api/jobs/<id>/artifacts/<artifact_id>` supplies authenticated bytes for the
descriptor. Artifact names, summaries and all text content are rendered with
DOM text nodes. Text previews show at most the first 256 KiB and say when they
are truncated. Only PNG, JPEG, GIF and WebP are embedded as images, after both
descriptor and response media types are checked; the browser enforces an 8 MiB
image limit in addition to the host's stricter file limit. HTML, SVG, office
documents and other files remain downloads. No artifact is rendered in an
iframe, inserted as HTML, or executed. Downloads use a short-lived, revoked
object URL with an octet-stream type and an explicit filename.

Switching or closing a job invalidates its pending requests. Session expiry also
clears the result, raw output and previews. A late response from an old job or
authentication generation cannot render into a new view, start a download or
sign out a newer session. A failed artifact preview remains a local error and
does not remove the task or raw output. Polling refreshes details only while the
dialog remains open; unchanged reports preserve the current preview.

If opening a job says the result view cannot load, rebuild the UI and reload the
page. The Python server must support the asset manifest from the same release;
an older server that only serves `app.js` and `app.css` will reject split chunks.
If only report/artifact requests fail, the raw-output panel remains usable. An
expired session returns to sign-in, rather than retaining a private result panel.

## Local browser fixture

After building, run the opt-in browser suite with the reviewed Playwright runtime
and Chromium described in [headless browser setup](../../docs/HEADLESS_BROWSER.md).
It starts a private loopback fixture, creates a fresh browser context for each
case and makes no model calls or production Workbench requests:

```sh
# From workbench/ui, after installing the optional runtime in ../../headless:
PLAYWRIGHT_BROWSERS_PATH="$(pwd)/../../.vendor/playwright" npm run test:browser
```

When reusing an installed package elsewhere, set `HEADLESS_PLAYWRIGHT_ROOT` to
its absolute `playwright` directory. Set `WORKBENCH_UI_TEST_ARTIFACTS` to a private
output directory to retain desktop and 390px mobile fixture screenshots.
The suite checks lazy requests, reports, image/text previews, inert HTML/SVG,
downloads, raw output, stale job/authentication responses, endpoint failures,
keyboard dismissal and the existing cancel/accept/resolve actions.

On the implementation baseline, the initial JS was 335,773 bytes (86,083 gzip).
With splitting, the entry plus shared helper is 333,439 bytes (85,773 gzip); the
deferred result JS is 9,202 bytes (3,807 gzip), and its stylesheet is 3,158 bytes
(1,055 gzip). Including HTML and CSS, the complete UI increases by 4,599 gzip
bytes while the initial load decreases by 263 gzip bytes. These are measured
build sizes, not transfer-size claims about a particular HTTP server. Recheck
the manifest's files after future edits; hashing changes chunk names.
