"""Convenience operations for the optional model; the caller owns its lifecycle lock."""
from __future__ import annotations

from contextlib import contextmanager
import re

if __package__:
    from . import local_model_runtime as runtime
else:
    import local_model_runtime as runtime


def install(root=runtime.ROOT) -> dict:
    """Explicitly provision the pinned runtime, owned server, and model."""
    installed = runtime.install(root)
    runtime.serve(root)
    configured = runtime.download_model(root)
    return {**configured, "operation": "install",
            "changed": bool(installed.get("changed") or configured.get("changed"))}


def start(root=runtime.ROOT) -> dict:
    """Start a configured model's server without installing or downloading."""
    runtime.load_config(root)
    runtime.serve(root)
    return {**runtime.verify_config(root), "operation": "start", "status": "running"}


def _inventory() -> dict[str, str]:
    rows = runtime._api("/api/tags").get("models")
    if not isinstance(rows, list):
        raise runtime.LocalModelError("Cannot safely inspect the local model inventory")
    models = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("name"), str)
                or not isinstance(row.get("digest"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", row["digest"])
                or row["name"] in models):
            raise runtime.LocalModelError("Cannot safely inspect the local model inventory")
        models[row["name"]] = row["digest"]
    return models


def _matches(models: dict, name: str, digest: str) -> bool:
    if name not in models:
        return False
    if models[name] != digest:
        raise runtime.LocalModelError("A target model digest changed; unreviewed model data was preserved")
    return True


def _require_identity(root, expected: dict) -> None:
    if runtime._require_server(root) != expected:
        raise runtime.LocalModelError("Local server ownership changed; uninstall cannot continue")


@contextmanager
def _server_for_uninstall(root):
    previous = runtime._read_json(runtime.state_dir(root) / "server.json", optional=True)
    temporary = False
    owned = None
    failure = None
    try:
        if not runtime._same_process(previous, root):
            try:
                result = runtime.serve(root, preserve_cache=True)
            except BaseException:
                candidate = runtime._read_json(runtime.state_dir(root) / "server.json", optional=True)
                if candidate != previous and runtime._same_process(candidate, root):
                    owned = candidate
                    temporary = True
                raise
            candidate = runtime._read_json(runtime.state_dir(root) / "server.json", optional=True)
            if (not isinstance(candidate, dict) or type(result.get("pid")) is not int
                    or candidate.get("pid") != result["pid"]):
                raise runtime.LocalModelError("Local server ownership changed after startup; no replacement was stopped")
            owned = candidate
            temporary = result.get("started") is True
        else:
            owned = previous
        current = runtime._require_server(root)
        if owned is None or current != owned:
            raise runtime.LocalModelError("Cannot establish the local server identity for uninstall")
        yield current
    except BaseException as error:
        failure = error
        raise
    finally:
        if temporary and owned is not None:
            try:
                runtime.stop(root, expected_state=owned)
            except Exception:
                prefix = str(failure) if isinstance(failure, runtime.LocalModelError) else "Local model uninstall"
                raise runtime.LocalModelError(
                    prefix + "; temporary server cleanup could not be confirmed; inspect local-model status") from None


def uninstall(root=runtime.ROOT) -> dict:
    """Remove only the two recorded model tags; retain runtime, logs and other models."""
    config_path = runtime.state_dir(root) / "config.json"
    if runtime._read_json(config_path, optional=True) is None:
        return {"operation": "uninstall", "status": "not_configured", "changed": False,
                "removed": [], "runtime_retained": True}
    config = runtime.load_config(root)
    targets = ((config["model"], config["model_digest"]),
               (config["source_model"], config["source_digest"]))
    removed = []
    with _server_for_uninstall(root) as owned:
        models = _inventory()
        for name, digest in targets:
            _matches(models, name, digest)
        for name, digest in targets:
            _require_identity(root, owned)
            if not _matches(_inventory(), name, digest):
                continue
            info = runtime._api("/api/show", {"model": name})
            if info.get("remote_model") or info.get("remote_host"):
                raise runtime.LocalModelError("A target is cloud-backed; uninstall cannot continue")
            _require_identity(root, owned)
            if not _matches(_inventory(), name, digest):
                continue
            result = runtime._api("/api/generate", {"model": name, "keep_alive": 0, "stream": False})
            if result.get("done") is not True or result.get("done_reason") != "unload":
                raise runtime.LocalModelError("Target model unload was not confirmed; configuration was retained")
            _require_identity(root, owned)
            if not _matches(_inventory(), name, digest):
                continue
            try:
                runtime._api("/api/delete", {"model": name}, method="DELETE")
            except runtime.LocalModelError:
                # A lost response may follow a successful deletion. Inventory,
                # not the transport outcome, establishes whether the tag remains.
                _require_identity(root, owned)
                if name in _inventory():
                    raise runtime.LocalModelError(
                        "Model deletion was not confirmed; configuration was retained for a safe retry") from None
            _require_identity(root, owned)
            if name in _inventory():
                raise runtime.LocalModelError("A target model remains; configuration was retained for a safe retry")
            removed.append(name)
        _require_identity(root, owned)
        remaining = _inventory()
        if any(name in remaining for name, _ in targets):
            raise runtime.LocalModelError("A target model remains; configuration was retained for a safe retry")
    if runtime.load_config(root) != config:
        raise runtime.LocalModelError("Local model configuration changed; it was preserved")
    config_path.unlink()
    return {"operation": "uninstall", "status": "uninstalled", "changed": True,
            "removed": removed, "runtime_retained": True}
