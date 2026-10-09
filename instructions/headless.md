## Owned headless browser

Use only the headless tools for this task's explicit sites and workflow. The host
supplies an immutable origin allowlist. A missing origin is a scope blocker;
never substitute Bash, another browser, a proxy or an unrequested account.
This is a new isolated Chromium session, without the user's cookies or profiles.
Do not attempt login with secrets in tool arguments, import authentication state,
attach to another browser, bypass a CAPTCHA, or evaluate arbitrary JavaScript.

Start with headless_open, inspect the returned DOM, and use a CSS selector and
snapshot_id from the latest snapshot for each action. Request a narrower subtree
or bounded next page when the snapshot is truncated; use frame selectors to
inspect an iframe explicitly. Stale or changed targets require a fresh snapshot.
Declare an expected dialog's accept/dismiss choice before the triggering action.
Uploads need an explicitly authorized regular workdir file and destination.

Every action returns readback. Check that it proves the intended application
state; a successful tool receipt is not acceptance. After a timeout or uncertain
action, inspect existing evidence before deciding whether another action is safe.
Use screenshots when visual layout is part of acceptance. Close the owned session
when finished. Closed or cancelled sessions cannot be resumed or replayed.
