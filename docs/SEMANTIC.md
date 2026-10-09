# Bounded semantic code queries

The optional `semantic` profile exposes three read-only worker tools backed by
[Serena](https://github.com/oraios/serena): `semantic_outline`,
`semantic_definition` and `semantic_references`. They query a private source
snapshot rather than activating the user's mutable repository in a general
Serena session. The coordinator still exposes five tools; select this profile
only for a task that benefits from symbol information.

## Install

The reviewed Serena source revision is
`262c0e3f12184bb874e66885c835a9635e625042` (GPL-3.0-or-later). It runs as a separate,
optional process; its source is not vendored into this repository. Follow the
[upstream installation guidance](https://oraios.github.io/serena/02-usage/020_running.html)
when updating, then recheck the API and the fixtures before changing the pin.
From the harness checkout:

```bash
uv venv .vendor/serena-env
uv pip install --python .vendor/serena-env/bin/python \
  'serena-agent @ git+https://github.com/oraios/serena.git@262c0e3f12184bb874e66885c835a9635e625042' \
  'jedi-language-server==0.46.0'
npm install --prefix .vendor/semantic-node --ignore-scripts --no-audit --no-fund \
  typescript@5.9.3 typescript-language-server@5.1.3
mkdir -p .vendor/semantic-bin
GOBIN="$PWD/.vendor/semantic-bin" go install golang.org/x/tools/gopls@v0.21.1
export SERENA_EXECUTABLE="$PWD/.vendor/serena-env/bin/serena"
export SERENA_LANGUAGE_PATH="$PWD/.vendor/serena-env/bin:$PWD/.vendor/semantic-bin:$PWD/.vendor/semantic-node/node_modules/.bin"
python3 semantic/semantic_mcp.py check
bin/setup
```

Python, Go and TypeScript language servers are needed only when the captured
project contains those languages. Go itself must be installed. No task installs
language servers, enables a JetBrains subscription or switches backends. Keep
these environment variables in the parent coordinator's launch environment and
restart its connection after changes. `check` checks the executable path; an
actual symbol query is required to verify the language server.

## Use

MCP submission example, with real paths substituted:

```json
{
  "task": "Read the outline of lib/model_policy.py, locate select_model and identify its callers. Cite source locations and distinguish missing dependencies from no references.",
  "workdir": "/absolute/path/to/claude-harness",
  "profile": "semantic",
  "mode": "read",
  "only_tools": ["mcp__semantic__semantic_outline", "mcp__semantic__semantic_definition", "mcp__semantic__semantic_references"],
  "model": "north",
  "timeout": 180,
  "max_turns": 8,
  "acceptance_criteria": "Correct definition and observed call sites, all needed response pages read, no changes.",
  "idempotency_key": "semantic-model-policy-v1"
}
```

A worker calls `semantic_outline({"path":"lib/model_policy.py"})`, then
`semantic_definition({"path":"lib/model_policy.py","symbol":"select_model"})`.
`include_body:true` is optional for definitions. References require the file
where the symbol is defined. `Class/method` is a symbol path, not a file path.
Use `offset` from `next_offset` to continue; `limit` defaults to 4,000 characters
and may be 256–8,000. Every response carries a snapshot hash and query hash.
The explicit `source_line_base:0` field records that Serena's source locations
are zero-based; convert them before human-facing
one-based citations. Report missing dependency or truncation warnings.

## Scope, budgets and failure handling

- The workdir must be in Git. The snapshot includes only visible supported
  Python/Go/JavaScript/TypeScript files and module identity. Hidden paths,
  ignored untracked files, dependencies, build output and symlinks are excluded/refused.
  A narrower workdir can be used for a large repository.
- Git inventory disables repository filesystem-monitor execution and inherited
  Git environment overrides. Its output is limited to 2 MiB and 10 seconds.
- At most 5,000 files, 2 MiB per file and 64 MiB overall are captured. Queries
  use at most 32 KiB of backend text; output is paged. A session has 32 distinct
  queries and a 128 KiB returned-text budget. Narrow the task or start a bounded
  handoff when a limit is reached.
- Original Serena configuration and execution hooks are not copied. TypeScript
  uses a generated simple configuration; Go keeps its module name without
  dependency downloads or local replace directives. This deliberately limits
  monorepo aliases, generated code and dependency-aware references. Results do
  not prove whole-repository completeness when required inputs are excluded.
- The source fingerprint is checked before every call. A changed source needs a
  fresh session; stale indexes are never silently reused. Private snapshots are
  removed when the adapter closes. The harness owns cancellation of its process
  group, including the adapter and language servers.
- No source-editing, rename, shell, project-activation or generic Serena MCP
  forwarding tool is exposed. Language servers are local trusted programs, not
  an operating-system sandbox. Use a separately isolated environment for
  untrusted repositories; this adapter does not claim filesystem isolation of
  a compromised language server.

`tests/test_semantic.py` covers path/symlink scope, revision invalidation,
pagination identity, cleanup, malformed MCP parameter recovery and prevention of
repository filesystem-monitor execution during inventory. Real Python, Go and TypeScript results are
recorded separately in [validation](VALIDATION.md), not inferred from mocks.

To repeat the real three-language fixture after installation, run `HARNESS_TEST_SERENA=1 python3 -m unittest discover -s tests -p test_semantic_live.py -v` with the two Serena environment variables above. This checks definitions and actual caller references against known fixture content; it is not a large-repository performance benchmark.
