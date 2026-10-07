# Installed Claude CLI compatibility

The runner must validate behavior at the installed Claude boundary. A fake
executable can prove command construction and result parsing, but cannot prove
that the actual CLI exposes or executes a selected native tool.

## Native tool availability in Claude Code 2.1.267

On October 2, 2026, the installed `/opt/homebrew/bin/claude` was tested against a
synthetic HTTP server bound to loopback. The server deterministically requested
one `Write` into a temporary directory and then returned a final response. No
model or external provider was called and no model quota was consumed.

With `--bare --tools Read,Write`, the actual initialization catalog contained
only `Read`, and dispatch rejected the forced `Write`. Adding `Edit` did not
restore `Write`. The installed implementation sets `CLAUDE_CODE_SIMPLE=1` for
bare mode; the simple-mode native catalog does not contain `Write`, `Glob`, or
`Grep`. With all six workspace tools requested, bare mode exposes only `Read`,
`Edit`, and `Bash`. Separate standard-mode checks demonstrate that exact `Glob`
and `Grep` subsets initialize and execute successfully on synthetic files.

Without `--bare`, both `--tools Write` and `--tools Read,Write` produced exactly
the requested native catalog, and the forced `Write` created the expected file.
An explicitly omitted `Write` was rejected even when the synthetic provider
requested it. Explicitly denying `Edit` did not remove `Write` in standard mode;
an earlier permission-alias hypothesis was disproved by this check.

The runner selects standard mode when the task-action set includes native
`Write`, `Glob`, or `Grep`. All other selections retain bare mode. `cli_mode`
records the decision,
and `--tools` continues to enforce the exact selected native catalog. The mode
does not expand the profile or authorize an omitted action.

## Standard-mode isolation evidence

The FCC environment adapter also overrides inherited
`CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS` with `4096`. The installed-CLI fixture
forces a large synthetic Read followed by a five-line range in both bare and
standard mode, with and without an explicit oversized line limit. The full
600-line source must never enter a tool result; the five requested lines must
remain available. CLI behavior may return a bounded prefix or a size error.
The fixture uses a synthetic size-dependent count response, not a model tokenizer
or a live inference call. This per-read ceiling does not bound all tools or
guarantee that an entire conversation fits. See [context policy](CONTEXT_BUDGET.md).

The fixture uses a temporary `CLAUDE_CONFIG_DIR`, temporary workdir, dummy token,
minimal child environment, and disabled nonessential traffic. It plants distinct
synthetic canaries in personal and project `CLAUDE.md`, a nested `CLAUDE.md`, and
a temporary `MEMORY.md`. A forced `Read` of a nested ordinary file exercises lazy
instruction discovery before the forced `Write`. Auto-memory is explicitly
enabled and pointed at the temporary memory directory as a stronger check.

The positive control with normal setting sources includes personal, project,
and memory canaries in the first provider request. The nested instruction appears
after the `Read`. With `--setting-sources ''`, personal, project, and nested
instructions are absent, while explicitly enabled auto-memory still appears.

With empty setting sources and the supported
`CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, and
`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` guards, all four canaries are absent from
every provider request. `Read` and `Write` still execute successfully. The launch
also retains `disableAllHooks` and strict explicit MCP configuration; temporary
user-hook and project-MCP marker commands are not executed. Plugin MCP discovery
is disabled separately by the launcher. These observations establish the tested
instruction, memory, hook, and MCP behavior, not complete equivalence to every
internal optimization of bare mode or a filesystem sandbox.

## Repeating the checks

Run the optional installed-CLI tests with the executable under review:

```bash
HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude \
  ~/.local/share/uv/tools/free-claude-code/bin/python \
  -m unittest discover -s tests -p test_claude_catalog.py -v
```

Without `HARNESS_TEST_CLAUDE_CLI`, these tests are explicitly skipped. They can be
included in the full test suite by setting the same variable. They intentionally
check the reviewed release's bare-mode limitation so that a CLI behavior change
prompts review of the workaround rather than a silent catalog change.

For an inspectable JSON observation, run the fixture directly:

```bash
python3 tests/claude_catalog_fixture.py --cli /opt/homebrew/bin/claude \
  --no-bare --isolate-context --nested-read --tools Read,Write
```

The helper exposes only names, canary-presence booleans, message block shapes,
synthetic tool results, version, and exit status. Its configuration, instructions, marker files, and
generated file are deleted when the check finishes. These checks verify CLI
compatibility; they do not measure a live model's reliability, service health,
or success at a user's task.
