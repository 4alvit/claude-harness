## Browser

Call `browser_status` first. Use `browser_open` for task-owned tabs; modify only
those or tabs the user explicitly adopted for this run in the extension popup.
Use group tools for organization. A continuation reuses ownership; a browser
restart/extension reload clears it. Report missing tabs instead of adopting
them silently. Keep task tabs unless cleanup was requested; report tab IDs and
group name. Do not inspect unrelated tabs, accounts or browsing history.

Site permission is separate from tab ownership and action authorization. If an
origin is denied, report the required extension permission; do not switch
interfaces to bypass it. Website access alone does not authorize submissions,
messages, purchases or account changes.

Before each click/fill/select/check/submit/scroll, get `browser_snapshot` and use
its exact IDs/options; each action consumes it. Preserve native form validation
and observe afterward. Dispatch does not prove server acceptance; avoid blind
repeated submissions. History navigation is limited to owned tabs. On
`NO_NAVIGABLE_HISTORY`, stop; do not fake user activation or override JavaScript
history. Explicit navigation to a known URL needs its own task authorization.
