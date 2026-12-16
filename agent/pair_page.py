"""Self-contained HTML pages for the device pairing flow.

No external assets, scripts or frames are used. Every dynamic value is escaped.
"""
from __future__ import annotations

from html import escape

_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
       background: #f4f5f7; color: #16181d; line-height: 1.5; }
main { max-width: 32rem; margin: 8vh auto; padding: 2rem; background: #fff;
       border-radius: 14px; box-shadow: 0 10px 30px rgba(0,0,0,.08); }
h1 { font-size: 1.35rem; margin: 0 0 .75rem; }
p { margin: .5rem 0; }
code, .code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.code { display: inline-block; font-size: 2rem; letter-spacing: .35em; padding: .35rem .6rem;
        border: 1px solid #c9ced8; border-radius: 10px; background: #f8f9fb; }
label { display: block; font-weight: 600; margin: .75rem 0 .25rem; }
input[type=text] { width: 100%; font-size: 1.4rem; letter-spacing: .25em; text-transform: uppercase;
                   padding: .6rem .75rem; border: 1px solid #b8bfcc; border-radius: 10px; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem .75rem; margin: 1rem 0; }
dt { color: #5a6272; }
dd { margin: 0; font-weight: 600; overflow-wrap: anywhere; }
button { font: inherit; font-weight: 600; padding: .65rem 1.1rem; margin: .5rem .5rem 0 0;
         border-radius: 10px; border: 1px solid transparent; cursor: pointer; }
button[value=approve] { background: #1a7f37; color: #fff; }
button[value=deny] { background: #fff; color: #b42318; border-color: #e3b1ac; }
.error { color: #b42318; font-weight: 600; }
.notice { color: #5a6272; font-size: .92rem; }
a { color: #1558d6; }
@media (prefers-color-scheme: dark) {
  body { background: #0f1115; color: #e8eaf0; }
  main { background: #181b22; box-shadow: none; }
  input[type=text] { background: #11141a; color: inherit; border-color: #3a4150; }
  .code { background: #11141a; border-color: #3a4150; }
  dt, .notice { color: #9aa3b5; }
  button[value=deny] { background: #11141a; border-color: #5b2b26; }
}
"""


def _page(title, body):
    return (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{escape(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n"
        f"<main>\n<h1>{escape(title)}</h1>\n{body}\n</main>\n</body>\n</html>\n"
    )


def render_code_form(message=""):
    error = f'<p class="error" role="alert">{escape(message)}</p>\n' if message else ""
    body = (
        f"{error}<p>Enter the four-letter code shown by the device you want to pair "
        "with this Harness hub.</p>\n"
        '<form method="post" action="/pair" autocomplete="off">\n'
        '<label for="code">Pairing code</label>\n'
        '<input id="code" name="code" type="text" maxlength="4" minlength="4" '
        'inputmode="latin" autocapitalize="characters" spellcheck="false" '
        'pattern="[A-Za-z]{4}" required autofocus>\n'
        '<button type="submit" value="continue" style="background:#1558d6;color:#fff;'
        'border-color:#1558d6">Continue</button>\n'
        "</form>\n"
        '<p class="notice">Only approve a device you started yourself. '
        "The code expires after ten minutes.</p>"
    )
    return _page("Pair a device", body)


def render_confirm(pending):
    body = (
        "<p>A device wants to connect to this Harness hub. Check the details before "
        "approving.</p>\n"
        "<dl>\n"
        f"<dt>Device</dt><dd>{escape(str(pending['name']))}</dd>\n"
        f"<dt>Platform</dt><dd>{escape(str(pending['platform']))}</dd>\n"
        f"<dt>Version</dt><dd>{escape(str(pending['version']))}</dd>\n"
        f"<dt>Code</dt><dd class=\"code\">{escape(str(pending['user_code']))}</dd>\n"
        "</dl>\n"
        '<form method="post" action="/pair/decision">\n'
        f'<input type="hidden" name="code" value="{escape(str(pending["user_code"]))}">\n'
        '<button type="submit" name="decision" value="approve">Approve device</button>\n'
        '<button type="submit" name="decision" value="deny">Deny</button>\n'
        "</form>\n"
        '<p class="notice">If you did not start a pairing request, choose Deny.</p>'
    )
    return _page("Approve device", body)


def render_result(approved):
    if approved:
        body = (
            "<p>The device is approved. You can close this page and return to the app.</p>\n"
            '<p class="notice">If this was not you, revoke the device in the hub with '
            "<code>bin/harness-device-hub revoke --device-id ID</code>.</p>"
        )
        return _page("Device approved", body)
    body = (
        "<p>The request was denied. No access was granted to the device.</p>\n"
        '<p class="notice"><a href="/pair">Pair another device</a></p>'
    )
    return _page("Device denied", body)


def render_error(message, status_message="Request failed"):
    body = (
        f'<p class="error" role="alert">{escape(message)}</p>\n'
        '<p class="notice"><a href="/pair">Back to pairing</a></p>'
    )
    return _page(status_message, body)
