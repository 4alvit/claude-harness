"""Explicitly register the managed Ollama endpoint in an existing FCC install.

No FCC import, configuration write, server restart, or model download occurs at
module import. This command does not turn ordinary FCC into a local-only proxy.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

if __package__:
    from . import local_model_runtime
else:
    import local_model_runtime

ROOT = Path(__file__).resolve().parents[1]


class RegistrationError(ValueError):
    """Fixed actionable diagnostics; never expose saved configuration values."""


def _existing_store():
    try:
        from free_claude_code.config.loader import ManagedConfigStore
    except ImportError:
        raise RegistrationError("Registration requires an existing FCC installation; set FCC_PYTHON to its interpreter") from None
    return ManagedConfigStore()


def _configuration_read_error(store) -> str:
    """Explain unsupported schemas without leaking parser errors or values."""
    generic = "Cannot read an existing valid FCC configuration; initialize or repair FCC first"
    try:
        from free_claude_code.config.env_files import FCC_CONFIG_SCHEMA_ENV, dotenv_values_from_file
        from free_claude_code.config.env_migrations import CONFIG_SCHEMA_VERSION
        managed = dotenv_values_from_file(store.path)
    except (ImportError, AttributeError, OSError, TypeError, ValueError):
        return generic
    schema = managed.get(FCC_CONFIG_SCHEMA_ENV)
    if schema == "1" and CONFIG_SCHEMA_VERSION == "2":
        return ("FCC configuration uses schema 1; installed FCC requires schema 2. "
                "Back up the configuration and run FCC's explicit configuration migration "
                "before registering; no configuration was changed")
    if schema and schema != CONFIG_SCHEMA_VERSION:
        return ("FCC configuration uses an unsupported schema; use a compatible FCC "
                "version or its explicit migration before registering; no configuration was changed")
    return generic


def register(*, root: Path = ROOT, check: bool = False) -> dict:
    """Change only OLLAMA_BASE_URL using FCC's optimistic configuration lock."""
    try:
        config = local_model_runtime.verify_config(root=root)
    except local_model_runtime.LocalModelError as error:
        raise RegistrationError(str(error)) from None
    store = _existing_store()
    try:
        snapshot = store.read()
    except (OSError, ValueError, TimeoutError):
        raise RegistrationError(_configuration_read_error(store)) from None
    endpoint = config["base_url"]
    override = snapshot.process.get("OLLAMA_BASE_URL")
    if override is not None and override.strip() != endpoint:
        raise RegistrationError("Unset the conflicting OLLAMA_BASE_URL environment override before registering")
    values = dict(snapshot.managed)
    changed = values.get("OLLAMA_BASE_URL") != endpoint
    values["OLLAMA_BASE_URL"] = endpoint
    if changed and not check:
        try:
            # Expected captures the entire saved mapping and relevant process
            # overrides. A concurrent editor wins; never overwrite or retry it.
            store.commit(values, expected=snapshot)
        except (OSError, ValueError, TimeoutError):
            raise RegistrationError("FCC configuration changed or could not be saved; inspect it and retry registration") from None
    return {
        "status": "would_register" if check and changed else "registered" if changed else "already_registered",
        "changed": changed and not check,
        "would_change": changed,
        "field": "OLLAMA_BASE_URL", "base_url": endpoint,
        "model": "ollama/" + config["model"],
        "running_server_reloaded": False,
        "next_step": "Start or reload ordinary FCC, then test its Ollama provider to populate the model picker",
        "local_only_guarantee": False,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify readiness and show whether registration would change FCC; write nothing")
    args = parser.parse_args(argv)
    try:
        result = register(check=args.check)
    except RegistrationError as error:
        print(json.dumps({"status": "blocked", "error": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
