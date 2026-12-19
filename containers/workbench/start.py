#!/usr/bin/env python3
"""Install mounted FCC/Kubernetes config, wait for FCC, then exec a command."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

DEFAULT_SOURCE = "/run/secrets/fcc/fcc.env"
MAX_ENV_BYTES = 128 * 1024


def install_fcc_env():
    source = Path(os.environ.get("FCC_ENV_SOURCE", DEFAULT_SOURCE))
    # Kubernetes projects Secret files through ..data symlinks; follow the
    # mounted source while still rejecting missing/non-regular targets.
    if not source.is_file():
        if os.environ.get("FCC_ENV_SOURCE_MISSING") == "allow":
            return None
        raise FileNotFoundError(f"FCC env source is missing: {source}")
    data = source.read_bytes()
    if not data or len(data) > MAX_ENV_BYTES:
        raise ValueError("FCC env source must be nonempty and at most 128 KiB")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("FCC env source must be valid UTF-8") from None
    target_dir = Path.home() / ".fcc"
    if target_dir.is_symlink():
        raise ValueError("FCC config directory must not be a symlink")
    target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target_dir.chmod(0o700)
    target = target_dir / ".env"
    if target.is_symlink():
        raise ValueError("FCC managed env must not be a symlink")
    temporary = target.with_name(".env." + secrets.token_hex(6) + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            temporary.chmod(0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    target.chmod(0o600)
    return target


def wait_for_url():
    url = os.environ.get("FCC_WAIT_URL", "").strip()
    if not url:
        return
    try:
        seconds = float(os.environ.get("FCC_WAIT_SECONDS", "30"))
    except ValueError:
        raise ValueError("FCC_WAIT_SECONDS must be a number") from None
    if not 0 < seconds <= 300:
        raise ValueError("FCC_WAIT_SECONDS must be between 0 and 300")
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + seconds
    last_error = None
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=2) as response:
                if 200 <= response.status < 300:
                    return
                last_error = f"HTTP {response.status}"
        except (OSError, URLError) as error:
            last_error = str(error)
        time.sleep(0.25)
    raise TimeoutError(f"Timed out after {seconds:g}s waiting for {url}: {last_error}")


def _write_private_file(directory, filename, payload):
    if directory.is_symlink():
        raise ValueError(f"{directory} must not be a symlink")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    target = directory / filename
    if target.is_symlink():
        raise ValueError(f"{target} must not be a symlink")
    temporary = target.with_name("." + filename + "." + secrets.token_hex(6) + ".tmp")
    try:
        with temporary.open("xb") as stream:
            temporary.chmod(0o600)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    target.chmod(0o600)
    return target


def install_kubeconfig():
    source_dir = os.environ.get("KUBE_API_DIR", "").strip()
    if not source_dir:
        return None
    source = Path(source_dir)
    token = source / "token"
    ca = source / "ca.crt"
    if not token.is_file():
        raise FileNotFoundError(f"Kubernetes token is missing: {token}")
    if not ca.is_file():
        raise FileNotFoundError(f"Kubernetes CA is missing: {ca}")
    token_data = token.read_bytes()
    if not token_data or len(token_data) > 16384:
        raise ValueError("Kubernetes token must be nonempty and at most 16 KiB")
    ca_data = ca.read_bytes()
    if not ca_data or len(ca_data) > 65536:
        raise ValueError("Kubernetes CA must be nonempty and at most 64 KiB")
    server = os.environ.get("KUBE_API_SERVER", "https://kubernetes.default.svc").strip()
    namespace = os.environ.get("KUBE_NAMESPACE", "harness-workbench").strip()
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", server):
        raise ValueError("KUBE_API_SERVER must be an https URL")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", namespace):
        raise ValueError("KUBE_NAMESPACE is invalid")
    config = f"""apiVersion: v1
kind: Config
clusters:
- name: workbench
  cluster:
    certificate-authority: {json.dumps(str(ca))}
    server: {json.dumps(server)}
contexts:
- name: workbench
  context:
    cluster: workbench
    namespace: {namespace}
    user: workbench-reader
current-context: workbench
users:
- name: workbench-reader
  user:
    tokenFile: {json.dumps(str(token))}
"""
    return _write_private_file(Path.home() / ".kube", "config", config.encode("utf-8"))


def main():
    args = sys.argv[1:]
    if args and args[0] == "--":
        args = args[1:]
    if not args:
        raise SystemExit("usage: start.py -- command [args...]")
    install_fcc_env()
    install_kubeconfig()
    wait_for_url()
    # execvp replaces this PID 1 with the workload's own command: argv comes from the Pod's command/args in
    # the deployment manifest, not from any request this container serves, and no shell is involved.
    os.execvp(args[0], args)  # NOSONAR


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TimeoutError) as error:
        print(f"start.py: {error}", file=sys.stderr)
        raise SystemExit(1)
