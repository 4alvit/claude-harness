# Controller module overlay

`containers/pr-repair/controller_overlay.py` creates a small, deterministic image
layer for a reviewed change to **one Python module directly under `lib/`**. It is
an offline packaging utility: it never contacts a registry, executes the image,
reads credentials, changes Kubernetes, or runs a model.

Use it only when the qualified base image and the candidate have the same 173
runtime files, with exactly one changed module and 172 identical inventory rows.
Both source archives must match their pinned inventories. The Dockerfile,
Dockerfile exclusions, runtime dependency file and runtime-check script must be
byte-identical. Changes to dependencies, the runtime recipe, multiple modules or
existing Python bytecode caches require the normal build path instead.

## Review the input plan

Create a JSON plan outside the checkout and obtain an independent review of its
contents and SHA-256. The CLI requires that exact hash; the plan is an explicit
trust input, not an automatically generated approval. All hashes below are
lowercase hexadecimal; digest fields include `sha256:`, other hash fields do not.

```json
{
  "schema_version": 1,
  "source_sha": "<40-character candidate commit>",
  "base_manifest_digest": "sha256:<qualified base manifest hash>",
  "base_config_digest": "sha256:<qualified base config hash>",
  "old_inventory_sha256": "<old inventory hash>",
  "new_inventory_sha256": "<candidate inventory hash>",
  "old_archive_sha256": "<old source tar hash>",
  "new_archive_sha256": "<candidate source tar hash>",
  "base_cache_audit_sha256": "<actual base cache audit hash>",
  "module_path": "lib/example.py",
  "old_module_sha256": "<qualified module hash>",
  "new_module_sha256": "<reviewed replacement hash>",
  "base_pod_uid": "<UUID of the inspected base-image Pod>",
  "base_image": "ghcr.io/owner/package@sha256:<qualified base manifest hash>"
}
```

The inventories use the existing source-inventory schema: source revision,
archive hash and size, Dockerfile hash, and 173 file rows containing `path`,
`bytes`, `sha256`, `container_path` and `container_mode`. Additional provenance
fields in each row are preserved by the exact equality comparison.

The separately reviewed base audit must prove the actual module is a regular
file at `/opt/harness/<module_path>`, owned by `1000:1000` with mode `0664`, with
no symlink ancestors. It must record the bookended native Pod UID and exact
image digest, `complete: true`, `pycache_prefix: null`, the legacy `.pyc` path
checked, the `lib/__pycache__` directory searched, and an empty
`matching_cache_files` list. The utility validates this pinned evidence; it
does not perform or establish the native audit itself.

## Assemble locally

Use canonical absolute input paths and a new output directory:

```bash
python3 -I -B containers/pr-repair/controller_overlay.py \
  --plan /absolute/reviewed-plan.json --plan-sha256 <reviewed-plan-hash> \
  --base-manifest /absolute/base-manifest.json \
  --base-config /absolute/base-config.json \
  --base-cache-audit /absolute/base-cache-audit.json \
  --old-inventory /absolute/old-inventory.json \
  --new-inventory /absolute/new-inventory.json \
  --old-source-archive /absolute/old-source.tar \
  --source-archive /absolute/candidate-source.tar \
  --output /absolute/new-output-directory
```

The output contains `layer.tar.gz`, `config.json`, `manifest.json`, and
`PACKAGING.actual.json`. The layer contains one regular file with the original
`0664` mode and `1000:1000` ownership. No whiteouts are generated. The original
layer descriptors, runtime configuration and history are preserved; the config
adds only the new diffID, one history entry, revision and packaging-provenance
labels. An inverse comparison checks that no other config fields changed.

Tar metadata and gzip timestamp/filename are fixed. Repeated assembly must match
byte-for-byte on the recorded Python/zlib toolchain; identical compression bytes
across different zlib releases are not assumed. The receipt records the toolchain.

## Qualification, publication and rollback

This output is **not a self-contained image layout**: it references the qualified
parent blobs already held by the private registry. It is not a Dockerfile build
and does not inherit the base image's signature. It neither replaces source CI
nor proves a merge, image publication, native execution or model acceptance.

Before deployment, independently review the new descriptors and source pins,
publish through the separately authorized private-registry procedure, then run
the native runtime check against all 173 files and the required targeted behavior
tests. Keep the worker image, admission policies, credentials and resource guards
unchanged unless separately reviewed. The normal source CI and merge requirements
still apply.

Record the previously deployed controller digest and exact configuration before
rollout. If qualification or rollout fails, restore that known-good digest and
configuration using the normal guarded deployment procedure; preserve the PVC,
all repair histories and active-task authorization boundaries. This utility
performs no rollback or cleanup of live resources. See [the container guide](../containers/pr-repair/README.md)
for the full-build and runtime context.

Run the standalone synthetic controls with:

```bash
python3 -I -B -m unittest discover -s tests -p test_controller_overlay.py
```

The tests use synthetic archives and metadata and forbid network and subprocess
execution. They do not require a cluster, registry credentials or local task
artifacts.
