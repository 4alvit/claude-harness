#!/usr/bin/env python3
"""Check maintained core/native/browser import boundaries without dependencies."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from architecture_checks import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--json", action="store_true", help="Print a structured report")
    args = parser.parse_args()
    result = check(args.root.resolve())
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for item in result["violations"]:
            print(f'{item["path"]}:{item["line"]}: {item["rule"]}: {item["message"]}')
        print(f'Architecture checks: {"PASS" if result["ok"] else "FAIL"}; '
              f'{len(result["checked_python_files"])} Python files, '
              f'{result["checked_browser_files"]} browser files, {len(result["violations"])} violations')
        print(result["scope"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
