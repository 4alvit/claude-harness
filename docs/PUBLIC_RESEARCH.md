# Public research without the FCC web adapter

`research-public` is an optional profile for native Claude and FCC workers. It
provides six read-only tools through a separately installed Agent Reach 1.6.1:
public web search/read, GitHub repository search/read, and YouTube search/captions.
It does not grant Bash, file editing, browser control, social login, installation,
transcription, or account-management tools. Legacy `research` and `full` retain
their existing FCC-backed web adapter.

Use the agent's existing web tools first when they already cover the task. This
profile adds a common result format and video captions; it does not guarantee
that upstream platforms are accessible or that all source text is complete.

## Install and configure

Install the reviewed upstream revision in its own environment. The PyPI package
named `agent-reach` is not this upstream project. This is an explicit host setup
step; workers cannot install or update it.

```bash
uv tool install https://github.com/Panniantong/Agent-Reach/archive/7a38047acf26a729cbb27851e3cb81639da86b29.zip
python3 web/reach_mcp.py check
python3 bin/setup --backend claude-native --auth subscription --profile research-public
python3 bin/doctor --backend claude-native --profile research-public
```

The harness setup writes a profile configuration and its normal installation
record. It does not run upstream `setup`, add channels, import cookies, install a
global upstream skill, or install any optional dependencies. An existing FCC
installation can use `bin/setup --profile research-public` to keep its backend.
Use `HARNESS_AGENT_REACH=/absolute/path/to/agent-reach` if the console script is
not on PATH; setup records that resolved path in the generated MCP configuration.

The bridge runs with the harness's standard-library Python. Its bootstrap runs
with the Python named in the installed Agent Reach console script, in isolated
mode (`-I`). The bootstrap checks upstream version 1.6.1 and the reviewed
`channels/youtube.py` SHA-256. It adds `--ignore-config --no-plugin-dirs` to
YouTube's yt-dlp calls in memory, so personal yt-dlp configuration cannot add
cookie import, downloads, or execution hooks. Caption files go into a private
per-call directory owned by the adapter; the bootstrap redirects only the
pinned caption temporary-directory helper. It never edits installed source.
An upstream update needs a compatibility review before this profile accepts it.

`check` and `doctor` establish local runtime compatibility, **not live platform
health**. The existing native Python requirements also apply here: Python 3.13+
on macOS or 3.11+ on Linux with `waitid`/`WNOWAIT`. There is no Windows process
supervisor in this adapter.

## Use

Start with one host-side request before a longer worker task:

```bash
python3 web/reach_mcp.py call youtube_search --arguments '{"query":"ESPHome XIAO MG24 Thread RCP","max_results":3}'
python3 web/reach_mcp.py call github_read --arguments '{"target":"esphome/esphome","max_chars":6000}'
python3 web/reach_mcp.py call web_fetch --arguments '{"url":"https://example.com/","max_chars":2000}'
```

The one-shot command returns the same MCP `content`/`isError` envelope as the
server; the text block contains structured JSON with source items or an error.
For a selected public video, call `youtube_subtitle` with its URL and optionally
`languages`. The default is `en`; use one desired caption language where
possible. Requesting several languages can make an unavailable or rate-limited
translation fail the entire upstream call even if another caption was fetched.
The bridge normalizes video URLs and removes playlist and tracking parameters.
Captions are plain text without timestamps; this is not visual understanding.

```bash
python3 bin/harness run --backend claude-native --profile research-public \
  --model sonnet --workdir "$PWD" --timeout 180 --max-turns 5 \
  --only-tools mcp__reach__github_read \
  --prompt 'Read esphome/esphome and report what the returned README establishes, with its URL. Report unavailable or truncated evidence explicitly.'
```

Exact tools and arguments:

- `mcp__reach__web_search`: `query`, optional `max_results` (1–10).
- `mcp__reach__web_fetch`: `url`, optional `max_chars` (1–24,000).
- `mcp__reach__github_search`: `query`, optional `max_results`; repository search
  only. The bridge adds `is:public` and rejects visibility/boolean overrides.
- `mcp__reach__github_read`: `target` (`owner/repo` or public repository/issue/PR
  URL), optional `max_chars`. It does not retrieve PR diffs or review threads.
  Ordinary comments are limited by upstream to the first 50.
- `mcp__reach__youtube_search`: `query`, optional `max_results`.
- `mcp__reach__youtube_subtitle`: one video `url`, optional `languages` and
  `max_chars`.

All tools return source URLs, retrieval time, available publication metadata and
an explicit truncation flag. A publication date is not the retrieval date. Keep
the source's device/firmware/version context when turning results into a report.

## Data flow and failure behavior

Web queries go to hosted Exa and page URLs go to Jina Reader. GitHub requests go
to GitHub's API. YouTube uses the pinned yt-dlp dependency. No source text is
sent to a model by this adapter. A worker may subsequently analyze that text as
part of its authorized task.

GitHub environment tokens are not forwarded. Upstream can still read a token
already stored in its own configuration. Repository reads first require a
successful, unauthenticated public-visibility check; failed checks prevent the
content request. Search is restricted to public repositories. Local upstream
state, including its rate-limit cooldown, remains in `~/.agent-reach`; this is
not an operating-system sandbox or a separate upstream account profile.

Each source command has a 45-second deadline and a combined stdout/stderr limit
of 2 MiB. A local version check precedes it; GitHub reads also have a bounded
public-visibility check. Timeouts, SIGTERM/SIGINT, MCP cancellation and connection
closure stop the owned command group, including descendants. After stopping the
group, the adapter removes its own per-call directory, including partial caption
downloads. It never sweeps shared upstream directories or resets cooldown state.
MCP calls execute serially; cancellation is read while a call is running. If the
16-request waiting queue fills, the connection closes after cancelling the
active call and discarding queued work. A
GitHub visibility check may take up to its 10-second network timeout to notice
MCP cancellation. Only fixed channels, actions and backends are accepted. The adapter
does not use a shell or automatically fall back to a browser, login, another
channel, or another backend. Upstream stderr and action hints are not passed
through as instructions.

Treat `RATE_LIMITED`, `PLATFORM_BLOCKED`, `NEED_LOGIN`, `NOT_FOUND`, and other
structured errors as unavailable evidence. Do not clear upstream state or
change identities to evade them. Exa limits can pause the entire upstream `web`
channel, including Jina reads. YouTube caption errors can likewise pause its
channel. A successful version check does not remove these platform limits.

## Provenance and validation

Upstream: [Agent Reach v1.6.1 source](https://github.com/Panniantong/Agent-Reach/tree/7a38047acf26a729cbb27851e3cb81639da86b29).
This profile is a local adapter around that project; it is not the upstream
global skill. The in-memory YouTube shim addresses the configuration-loading
behavior in the reviewed upstream implementation.

Offline tests cover argument/URL restrictions, public-visibility preflight,
fixed backend selection, JSON/exit-code validation, credential environment
filtering, caption configuration, output truncation, cancellation and partial
caption cleanup, timeout cleanup and native
capability selection. Live retrieval must be recorded separately with query,
source URL, retrieval time and failures; tests do not establish research quality.
