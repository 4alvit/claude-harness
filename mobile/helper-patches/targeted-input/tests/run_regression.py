#!/usr/bin/env python3
"""Verify packaged sources and run offline Java regressions. No network or device access."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    package = root.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True,
                        help="Separately patched Artemis source root containing packages/")
    args = parser.parse_args()
    source = args.source / "packages/artemis-accessibility-helper/app/src/main/java/com/artemis/helper"
    provenance = json.loads((package / "provenance.json").read_text())
    expected_java = provenance["java_sha256"]
    if not source.is_dir() or {p.name for p in source.glob("*.java")} != set(expected_java):
        parser.error("Production Java file set differs from the recorded patch")
    for name, digest in expected_java.items():
        if hashlib.sha256((source / name).read_bytes()).hexdigest() != digest:
            parser.error("Production Java source does not match provenance: " + name)
    fixtures = provenance["fixture_sha256"]
    actual_fixtures = {p.relative_to(package).as_posix() for p in (root / "regression").rglob("*") if p.is_file()}
    if actual_fixtures != set(fixtures):
        parser.error("Offline fixture file set differs from provenance")
    for name, digest in fixtures.items():
        if hashlib.sha256((package / name).read_bytes()).hexdigest() != digest:
            parser.error("Offline fixture source does not match provenance: " + name)
    java_home = os.environ.get("JAVA_HOME")
    javac = str(Path(java_home) / "bin/javac") if java_home else shutil.which("javac")
    java = str(Path(java_home) / "bin/java") if java_home else shutil.which("java")
    if not javac or not java:
        parser.error("Set JAVA_HOME to an installed JDK 17+; no downloads are performed")
    files = [*sorted((root / "regression/doubles").rglob("*.java")),
             *sorted((root / "regression/aosp").rglob("*.java")),
             *(source / name for name in ("TargetedInput.java", "TokenStore.java", "CommandServer.java")),
             root / "regression/TargetedInputRegression.java"]
    with tempfile.TemporaryDirectory(prefix="artemis-targeted-regression-") as out:
        subprocess.run([javac, "-encoding", "UTF-8", "-d", out, *map(str, files)], check=True, timeout=60)
        subprocess.run([java, "-cp", out, "com.artemis.helper.TargetedInputRegression"], check=True, timeout=30)


if __name__ == "__main__":
    main()
