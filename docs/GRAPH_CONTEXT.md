# Optional Graphify source context

For hosted queries and Graphify-first source discovery, see
[Graphify Cloud analysis](GRAPHIFY.md). This page describes the separate offline
attachment converter.

`bin/graph-context` converts an existing Graphify 0.9.95 JSON graph and its
producer's source manifest into a small advisory review attachment. It runs no
extractor, model, repository code, dependency installer, daemon or MCP server.
There is no additional Python dependency or default worker/profile change.

The descriptor-based reader targets Linux and macOS. Use WSL on Windows;
native Windows is not supported by this adapter. The recorded local validation
below was performed on macOS.

Install the complete reviewed harness revision: this command shares the
descriptor-based directory reader in `lib/nofollow.py`. Copying only the launcher
and graph module is not a supported upgrade. Its portable regression tests run
in the native suite as well as the full offline suite.

Use the attachment with ordinary scoped source review. Graph data is untrusted
input: verified file bytes and line ranges do **not** verify a claimed call or
reference, prove completeness, approve a PR, or replace required CI.

The retained conversion examples demonstrate format compatibility, not a measured
improvement in review accuracy, runtime or context use over targeted source
search. Keep this input optional and compare it against ordinary source review
before adopting it for a recurring task.

## Producer contract

Keep the original extraction evidence. The host that creates the graph must
record its input file hashes, upstream revision, dependency lock hash and
successful extraction exit status together. Rehashing changed source beside an
old graph does not repair a stale extraction. Recreate the graph instead.

The adapter takes a separate UTF-8 JSON manifest with exactly these fields:

```json
{
  "schema_version": 1,
  "repository": "example/project",
  "revision": "<40 lowercase hexadecimal commit characters>",
  "tool": {
    "name": "graphifyy",
    "version": "0.9.95",
    "dependency_lock_sha256": "<64 lowercase hexadecimal characters>"
  },
  "graph_sha256": "<SHA-256 of the exact graph.json bytes>",
  "extraction_exit_code": 0,
  "files": [
    {"path": "src/example.py", "sha256": "<SHA-256 of original input bytes>"}
  ],
  "source_fingerprint": "<fingerprint of the complete explicit files list>"
}
```

Angle-bracket values are placeholders, not a runnable manifest. Each `files`
entry has only `path` and `sha256`. The fingerprint is SHA-256 of that list sorted
by `path`, serialized as UTF-8 JSON with sorted object keys, `ensure_ascii=False`
and separators `(',', ':')`. Producers can reuse
`graph_context.source_fingerprint(files)`; this function does not read files.
Bind these fields to the producer's retained extraction record before use.

Revision provenance is **producer asserted, not authenticated** by this tool.
The requested `--revision` must equal the manifest revision. A tarball snapshot
needs no `.git`. If `.git` exists at the supplied root, a fixed `git rev-parse`
also requires matching HEAD; repository hooks and inherited Git overrides are
disabled. File hashes are not compared with Git blobs, so matching HEAD alone
does not prove that working-tree content belongs to that commit. Independent
host validation of upstream archive/commit provenance remains mandatory.

The accepted graph format has `nodes`, `links` and metadata
`graph: {"schema_version": 1, "graphify_version": "0.9.95"}`. Node and edge
locations use `source_file` and `source_location` such as `L12` or `L12-L14`.
The adapter preserves each link's recorded source/target direction even when
the graph declares `directed: false`. It never forwards arbitrary node
attributes, summaries, labels or inferred relationships into the attachment.

## Attach to a review

Run from the approved checkout, substituting real absolute paths and revision:

```bash
python3 bin/graph-context \
  --root /absolute/path/to/source-snapshot \
  --graph /absolute/path/to/graph.json \
  --manifest /absolute/path/to/extraction-manifest.json \
  --revision REPLACE_WITH_RECORDED_COMMIT_SHA \
  --path src/example.py \
  --max-output-bytes 25000 > /absolute/private/path/graph-context.json
```

`--path` is required and repeatable, at most 16 files. Only links whose recorded
source file is selected are considered. This is outgoing context for those
files, not whole-repository impact analysis. Endpoints must also belong to the
explicit manifest. All manifest files are hash-checked; no ambient source tree
inventory is performed. The tool writes only JSON to stdout. The shell redirect
above is the host's explicit output write, not an adapter-managed artifact.

Provide the resulting file and the corresponding source snapshot to the
existing [workspace review workflow](TASK_RECIPES.md). The host should explicitly
instruct the reviewer to treat graph relations as suggestions, inspect actual
source, cite the current file/line, and report uncertainty. Use only the required
read tools. An existing evidence index/search/read session can retain the
attachment as ordinary evidence; no new worker capability is necessary.

The default and hard output ceiling is **30,000 UTF-8 bytes including newline**.
The host can lower it to 4,096 bytes. At most 16 relations are returned by default
(`--max-relations` accepts 1–32). `truncated` and `omitted` report discarded
relations. Exit 0 means some advisory context is available; it is not review
acceptance. Exit 2 and `status: unavailable` mean use current source and targeted
search. Never interpret empty context as no callers, no dependencies or no risk.

## Coverage and bounds

- Only AST-origin, `EXTRACTED` links are considered: same-file Python `calls`,
  Terraform `.tf` `references`, and `module_source` with a module endpoint.
- Both endpoints and the link require a real, nonempty source location. Missing
  module endpoint lines remain unavailable; the adapter never invents line 1.
- YAML/Actions semantics, Jinja, Terraform mock tests, remote module resolution,
  dynamic/cross-file Python calls and completeness claims are excluded.
- Each excerpt is an exact nonempty source range of at most eight physical LF
  lines (including preserved CRLF terminators) and
  2,048 UTF-8 bytes. Symbol identity and relation semantics require host review.
- Inputs: graph at most 8 MiB / 20,000 nodes / 40,000 links; manifest at most
  512 KiB / 512 files; each file at most 2 MiB and total source at most 32 MiB.
- Absolute/traversing source paths, `.git` reads, symlink roots/components/files,
  special files, duplicate JSON keys and mismatched hashes fail closed.
- Sources are checked again before return. A later filesystem change requires
  fresh validation. The adapter does not lock another process's checkout.

Keep manifests, graphs and attachments private when their source is private.
This adapter cannot decide which source is safe to send to a model provider.

## Troubleshooting and verification

`SOURCE_CHANGED`, `SOURCE_FINGERPRINT_MISMATCH` or `GRAPH_DIGEST_MISMATCH`:
recover the original matching extraction or regenerate it from reviewed input.
Do not update only the stale evidence hashes. `GIT_REVISION_MISMATCH` means the
checkout and requested extraction disagree. Missing/unsupported lines and
relations are counted in `omitted`; inspect source directly. For an output limit,
select fewer paths/relations rather than increasing the hard ceiling.

```bash
python3 -m unittest discover -s tests -p test_graph_context.py -v
```

The tests cover source mutation, revision mismatch, path and symlink boundaries,
unscoped reads, malformed graphs, missing locations, unsupported coverage,
UTF-8 output bounds and CLI failure output. They launch no model or extractor.
See the dated [validation record](VALIDATION.md#2026-10-24--optional-graph-context)
for real graph compatibility. Extraction speed and review quality are separate
measurements; neither can be inferred from a successful attachment conversion.
