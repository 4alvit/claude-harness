# Migrate an existing FCC configuration before local model registration

Use this procedure when `bin/register-local-model --check` reports:

```text
FCC configuration uses schema 1; installed FCC requires schema 2.
```

The optional [local model registration](LOCAL_MODELS.md) changes only
`OLLAMA_BASE_URL`. It deliberately does not initialize, migrate or replace an
invalid FCC configuration. An existing `~/.fcc/.env` can still use schema 1
after installing FCC 6.16.0: its `ManagedConfigStore.read()` and `commit()` require
schema 2. The error does not mean that the Ollama model needs reinstalling.

This recovery procedure is for the pinned **FCC 6.16.0** API and an existing
schema 1 configuration. It stops on another package version, a missing file,
schema 2 or an unknown schema. For an already migrated configuration, skip it
and run the registration check directly. Native Claude installations without
FCC do not need this procedure.

## What changes and what is checked

FCC's supported migration entry point is
`ManagedConfigStore().initialize(env={})`. For schema 1, it changes the schema
marker and normalizes provider credentials into the schema 2 representation.
Passing an empty environment prevents unrelated process settings from being
imported into the saved configuration.

The script below first previews the migration using FCC 6.16.0's own parsing,
normalization and rendering functions. It permits only changes to the schema
marker and credential representations. It requires exact preservation of
`MODEL` and every `MODEL_*` field, including aliases and fallbacks, and compares
the parsed credential values and all effective settings before any write.

The preview uses version-specific internal APIs, including
`_normalize_credential_lists()` and `_storage_lock()`. This is an explicit
troubleshooting script for the pinned release, not a general migration API or
part of ordinary harness startup. Reassess it before using a newer FCC release.

FCC's atomic writer does not create a backup. This script creates a unique
backup beside `~/.fcc/.env`, verifies its bytes and `0600` permissions, and only
then invokes the standard migration. **The backup contains credentials. Keep
it private and outside Git, issue attachments and shared logs.** Its path is
the only backup information printed.

Avoid editing FCC settings in another terminal or application during this
procedure. The backup and migration use FCC's storage locks, and the subsequent
comparison requires the entire saved mapping to match the verified preview.
If another editor changes it between operations, stop and inspect the situation
instead of automatically restoring or retrying over that editor's changes.

## Run the explicit migration

Run this as the user who owns the existing FCC installation. Set `FCC_PYTHON`
to that installation's interpreter if it is not at the default uv location.
This script does not download dependencies, register a model, contact a model
provider, or start/restart an FCC server.

```bash
FCC_PYTHON="${FCC_PYTHON:-$HOME/.local/share/uv/tools/free-claude-code/bin/python}"
"$FCC_PYTHON" - <<'PY'
import json
import os
import uuid
from importlib.metadata import version
from loguru import logger
from free_claude_code.config import env_migrations as migration
from free_claude_code.config.api_keys import normalize_api_keys
from free_claude_code.config.env_files import (
    FCC_CONFIG_SCHEMA_ENV, dotenv_values_from_text,
)
from free_claude_code.config.loader import (
    ManagedConfigStore, compose_settings_snapshot,
)
from free_claude_code.config.model_refs import normalize_retired_model_settings
from free_claude_code.config.provider_catalog import PROVIDER_CATALOG

logger.remove()  # Do not print configuration values from migration diagnostics.
store = ManagedConfigStore()
backup = None
stage = "preflight"
try:
    if version("free-claude-code") != "6.16.0":
        raise RuntimeError("This procedure requires FCC 6.16.0")
    with store._storage_lock():
        original = store.path.read_bytes()
        before = dotenv_values_from_text(original.decode("utf-8"))
        if before.get(FCC_CONFIG_SCHEMA_ENV) != "1" or migration.CONFIG_SCHEMA_VERSION != "2":
            raise RuntimeError("This procedure supports only schema 1 to 2")

        settings_before = compose_settings_snapshot(before, {}).settings.model_dump()
        repaired = normalize_retired_model_settings(before, preserve_empty_overrides=False)
        candidate = migration._normalize_credential_lists(repaired, {})
        candidate[FCC_CONFIG_SCHEMA_ENV] = "2"
        expected = dotenv_values_from_text(migration.render_managed_config(candidate))

        credentials = {p.credential_env for p in PROVIDER_CATALOG.values() if p.credential_env}
        keys = before.keys() | expected.keys()
        changed = {k for k in keys if before.get(k) != expected.get(k)}
        if not changed <= credentials | {FCC_CONFIG_SCHEMA_ENV}:
            raise RuntimeError("Migration would change other settings")
        if any(before.get(k) != expected.get(k) for k in keys
               if k == "MODEL" or k.startswith("MODEL_")):
            raise RuntimeError("Migration would change model routes")
        if any(normalize_api_keys(before.get(k)) != normalize_api_keys(expected.get(k))
               for k in credentials):
            raise RuntimeError("Migration would change credentials")
        if compose_settings_snapshot(expected, {}).settings.model_dump() != settings_before:
            raise RuntimeError("Migration would change effective settings")

        backup = store.path.with_name(store.path.name + ".before-schema2." + uuid.uuid4().hex + ".bak")
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        if backup.read_bytes() != original or (backup.stat().st_mode & 0o777) != 0o600:
            raise RuntimeError("Backup verification failed")

    stage = "migration"
    store.initialize(env={})
    stage = "postcheck"
    after = store.read(env={})
    if dict(after.managed) != expected or after.settings.model_dump() != settings_before:
        raise RuntimeError("Post-migration verification failed")

    print(json.dumps({"status": "verified", "backup": str(backup)}))
except Exception as error:
    print(json.dumps({
        "status": "stopped", "stage": stage,
        "error_type": type(error).__name__,
        "backup": str(backup) if backup else None,
    }))
    raise SystemExit(1)
PY
```

Continue only when the process exits successfully and prints
`"status": "verified"`. That result means the saved schema 2 mapping matches
the preview and its effective settings match the original settings. It does
not claim that any running FCC process has reloaded them.

If it prints `"status": "stopped"`, do not proceed to registration. The
reported stage distinguishes a preflight refusal, a migration failure, and a
post-write verification failure; raw exception text is deliberately omitted
because configuration errors can contain secrets. In particular, configurations
whose migration would also repair retired model names, remove unrelated empty
settings, or rewrite custom provider definitions require a separate reviewed
migration rather than bypassing these checks. Preserve the backup when present
and review the configuration locally. Do not automatically restore it over
concurrent configuration changes.

## Check and register the local endpoint separately

After a successful migration, return to the harness checkout. These are
separate, explicit actions; the local runtime must already be installed and
running as described in [LOCAL_MODELS.md](LOCAL_MODELS.md).

```bash
bin/register-local-model --check
bin/register-local-model
bin/register-local-model
```

For an endpoint not previously registered, expect `would_register` with
`changed: false`, then `registered` with `changed: true`, and finally
`already_registered` with `changed: false`. If it was already registered, all
three commands may report `already_registered`. Registration changes only
`OLLAMA_BASE_URL` relative to the migrated mapping and preserves the default
model, aliases, fallbacks and credentials. It never silently migrates or
restarts FCC.

The ordinary FCC server must load its saved configuration before its picker
can discover the endpoint. Follow the separate ordinary-FCC instructions in
[the local model guide](LOCAL_MODELS.md); a migrated or registered configuration
alone is not evidence of a reloaded server or a successful inference request.
