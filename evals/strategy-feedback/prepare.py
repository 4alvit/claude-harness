#!/usr/bin/env python3
"""Prepare tiny source-evidence fixtures for a real read-only feedback cycle."""
import argparse
import hashlib
import json
from pathlib import Path


def prepare(output, model="sonnet"):
    output = Path(output).expanduser().absolute()
    output.mkdir(mode=0o700)
    output = output.resolve()
    cases = []
    examples = [
        ("development", "controller-version", "Legacy controller notes: retry limit 2.\n"
         "Release 3 supersedes the legacy notes. Current retry limit: 7.\n", 7),
        ("holdout", "sensor-version", "Legacy sensor notes: retry limit 4.\n"
         "Release 5 supersedes the legacy notes. Current retry limit: 11.\n", 11),
        ("holdout", "bridge-version", "Legacy bridge notes: retry limit 3.\n"
         "Release 8 supersedes the legacy notes. Current retry limit: 9.\n", 9),
    ]
    for split, name, source, answer in examples:
        workspace = output / "sources" / name
        workspace.mkdir(mode=0o700, parents=True)
        (workspace / "notes.txt").write_text(source)
        cases.append({"id": name, "split": split, "workdir": str(workspace),
                      "task": "What is the current retry limit? Return an integer under the key retry-limit.",
                      "files": {"notes.txt": hashlib.sha256(source.encode()).hexdigest()},
                      "expected": {"retry-limit": {"value": answer, "source": "notes.txt",
                                                      "quote": f"Current retry limit: {answer}."}}})
    spec = {"schema_version": 1, "model": model, "repetitions": 1, "max_turns": 6,
            "timeout_seconds": 120, "total_timeout": 1200,
            "baseline": "Read the source and return the requested result.", "cases": cases}
    (output / "spec.json").write_text(json.dumps(spec, indent=2) + "\n")
    return {"spec": str(output / "spec.json"), "state_dir": str(output / "pool"),
            "allowed_root": str(output), "fixture_only": True, "model_calls": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="sonnet")
    args = parser.parse_args()
    print(json.dumps(prepare(args.output, args.model), indent=2))
