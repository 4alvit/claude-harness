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
        raise RegistrationError("Cannot read an existing valid FCC configuration; initialize or repair FCC first") from None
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
