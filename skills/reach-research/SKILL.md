---
name: reach-research
description: Research public technical sources and YouTube transcripts through the installed research-public adapter when ordinary web search or GitHub tools do not provide the needed evidence.
---

# Public source research

Use existing web and GitHub tools first when they cover the request. The useful
addition here is public source extraction and YouTube subtitles. Do not turn a
simple repository lookup into a multi-platform search.

In a harness `research-public` worker, use the `mcp__reach__` tools. In a local
Codex session, use the same validated adapter via its one-shot CLI. Locate the
harness checkout from this skill's resolved path; the adapter is
`../../web/reach_mcp.py`. The installed CLI must be the pinned Agent-Reach 1.6.1
build; `python3 web/reach_mcp.py check` verifies its source before use.

Available calls:

```bash
python3 web/reach_mcp.py call web_search --arguments '{"query":"public technical question","max_results":5}'
python3 web/reach_mcp.py call github_search --arguments '{"query":"public repository terms","max_results":5}'
python3 web/reach_mcp.py call youtube_search --arguments '{"query":"device firmware tutorial","max_results":5}'
python3 web/reach_mcp.py call youtube_subtitle --arguments '{"url":"PUBLIC_YOUTUBE_URL","languages":"en","max_chars":20000}'
```

Pass actual public URLs in place of placeholders. `web_fetch` accepts `url` and
`max_chars`; `github_read` accepts `target` and `max_chars`. Read the JSON result
and its `isError` flag. Do not claim a tool worked because its process exited 0.
Stop a blocked request rather than retrying with browser sessions or cookies.
The adapter exposes only these read operations and neutralizes yt-dlp config
and plugin loading; do not bypass it with setup, login or arbitrary upstream
actions as part of this workflow.

For engineering research, retain the original URL, retrieval date, device and
firmware version when known. Separate author claims from measurements and mark
missing versions explicitly. Corroborate consequential compatibility claims
against manufacturer documentation or upstream code. A subtitle is evidence
of what the speaker said, not a physical test of our hardware; captions returned
here omit timestamps. Do not manufacture video time references.

Use public, nonsensitive queries. Web extraction sends URLs to Jina/Exa; this
workflow does not use paid audio transcription. Return the actionable findings
with links and limitations, in chat or standard Markdown/HTML. When measuring
whether the adapter helps, compare the same questions against existing tools
and retain failures as well as successes.
