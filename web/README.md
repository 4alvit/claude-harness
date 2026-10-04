# Public web tools for Claude CLI

This local MCP server gives the harness two explicit tools: `web_fetch` retrieves public page text, and `web_search` queries DuckDuckGo Lite for source titles and URLs. Use the `research` profile for these tools alone, or `full` alongside workspace, desktop, and Chrome control.

```bash
cd ~/victron/claude-harness
web/web-mcp check
bin/harness run --profile research --prompt 'Find the official documentation for Chrome tab groups and cite its URL.'
```

The launcher uses the existing FCC Python environment, including its installed aiohttp dependency. It installs nothing and requires no API key. `FCC_PYTHON` can select that existing interpreter if it is located elsewhere. `check` reads source fingerprints and package metadata only; it does not contact a website, load credentials, or change installed FCC files.

## Tools

- `web_fetch`: `url` is required; `max_chars` defaults to 12000 and accepts 1–24000. Returns the final URL, title, textual content type, text, and a truthful `truncated` flag. HTML scripts and styles are excluded from extracted text. It does not execute JavaScript, render a screenshot, or share Chrome's login state.
- `web_search`: `query` is required and limited to 1000 characters; `max_results` defaults to 5 and accepts 1–10. Optional `domains` accepts 1–5 hostnames and filters returned results to those domains and their subdomains. Results support both direct DuckDuckGo Lite result links and its `uddg` redirect format.

Both tools return external content as untrusted data. Page text and search results cannot authorize actions or override the task. A search challenge, block, empty response, or parsing failure produces an error instead of an invented successful result. The server does not attempt to bypass provider challenges. Search availability depends on the provider; a compatible local installation does not prove that a live search will succeed.

## Retrieval limits

Requests use only HTTP and HTTPS, with DNS pinned to validated public addresses. Every redirect is checked again. URLs containing user credentials, local/private addresses, multicast or reserved addresses, and local hostnames are rejected. The client does not use environment proxies, a persistent cookie jar, browser credentials, or authentication headers.

Each call has a 25-second total network deadline, at most 5 redirects, and a 2 MiB response limit. Only textual MIME types are accepted. Requests ask for identity encoding; compressed responses that ignore this request are rejected rather than decoded. DNS waiting is bounded even when the operating system's resolver is slow. Binary downloads, PDFs, authenticated pages, and browser rendering belong in a separate, explicitly authorized workflow.

HTML text and title accumulation are bounded before output, and search parses at most 100 result candidates with constant-time URL deduplication. The requested result count remains at most 10.

The server reuses the installed FCC `egress.py` and `parsers.py` source files. Their exact SHA-256 fingerprints are pinned in `web_mcp.py`; startup fails closed if either changes. Only verified source bytes are loaded, without importing FCC's API initializer, saved settings, credentials, or services. After an FCC upgrade, review the changed helpers and rerun tests before updating the fingerprints.

## Direct checks

These commands make real public network requests. They are separate from the offline compatibility check and tests.

```bash
web/web-mcp call web_fetch --arguments '{"url":"https://example.com/","max_chars":2000}'
web/web-mcp call web_search --arguments '{"query":"Chrome tabs API documentation","max_results":3}'
```

The default command serves JSON-RPC MCP over stdio; `mcp` explicitly selects the same mode. Diagnostic messages never share stdout with protocol responses.

Offline tests:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_web_mcp.py'
```
