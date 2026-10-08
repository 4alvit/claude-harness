# Workbench UI

A same-origin, single-owner interface for the workbench HTTP and WebSocket server.
The browser uses no runtime CDN and never stores the login token in local storage.

```sh
cd workbench/ui
npm ci
npm run check
npm run build
```

The server serves `dist/index.html`, `dist/app.js`, and `dist/app.css`. Generated
assets and `node_modules` are ignored. Rebuild and reload the browser after editing
`src/`. Node 18 or later is required by the build dependency.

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
