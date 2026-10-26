#!/usr/bin/env python3
"""Measure real idle stdio clients against a disposable coordinator pool.

No providers, models, production state or installed services are used. CPU is
sampled from POSIX ps accumulated process time (100% means one CPU core).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time


def cpu_seconds(processes):
    result = subprocess.run(
        ["ps", "-p", ",".join(str(p.pid) for p in processes), "-o", "time="],
        capture_output=True, text=True, check=True,
    )
    values = result.stdout.split()
    if len(values) != len(processes):
        raise RuntimeError("An MCP client disappeared during the measurement")
    total = 0.0
    for value in values:
        days, _, clock = value.rpartition("-")
        parts = [float(part) for part in clock.split(":")]
        total += sum(part * 60 ** i for i, part in enumerate(reversed(parts)))
        if days:
            total += int(days) * 86400
    return total


def database_stamps(state):
    result = {}
    for name in ("jobs.sqlite3", "jobs.sqlite3-wal", "jobs.sqlite3-shm"):
        path = state / name
        try:
            stat = path.stat()
            result[name] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        except FileNotFoundError:
            result[name] = None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--clients", type=int, default=8)
    parser.add_argument("--seconds", type=float, default=20)
    args = parser.parse_args()
    if not 1 <= args.clients <= 32 or not 5 <= args.seconds <= 60:
        parser.error("Use 1..32 clients and 5..60 seconds")
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        parser.error("Run this host diagnostic outside delegated workers")
    root = args.root.resolve(strict=True)
    processes = []
    report = None
    with tempfile.TemporaryDirectory(prefix="harness-idle-benchmark-") as temporary:
        state = Path(temporary) / "pool"
        try:
            for _ in range(args.clients):
                process = subprocess.Popen(
                    [sys.executable, str(root / "bin/harness-mcp"), "--state-dir", str(state),
                     "--allow-root", temporary],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, cwd=root,
                )
                processes.append(process)
                response = queue.Queue()
                threading.Thread(target=lambda p=process, q=response: q.put(p.stdout.readline()),
                                 daemon=True).start()
                process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                                "params": {"protocolVersion": "2025-11-25"}}) + "\n")
                process.stdin.flush()
                reply = json.loads(response.get(timeout=30))
                if reply.get("id") != 1 or "result" not in reply:
                    raise RuntimeError("MCP initialization failed")
            # Exclude imports, schema enrollment and initial maintenance election.
            time.sleep(3)
            before_db = database_stamps(state)
            before_cpu = cpu_seconds(processes)
            start = time.monotonic()
            time.sleep(args.seconds)
            elapsed = time.monotonic() - start
            used = cpu_seconds(processes) - before_cpu
            after_db = database_stamps(state)
            if any(p.poll() is not None for p in processes):
                raise RuntimeError("An MCP client exited during the measurement")
            report = {"root": str(root), "clients": args.clients, "elapsed_seconds": round(elapsed, 3),
                      "cpu_seconds": round(used, 3), "cpu_percent_one_core": round(used / elapsed * 100, 3),
                      "database_files_unchanged": before_db == after_db,
                      "database_before": before_db, "database_after": after_db,
                      "scope": "Real stdio processes; empty disposable pool; no provider/model calls"}
        finally:
            for process in processes:
                if process.stdin:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass
            for process in processes:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                if process.stdout:
                    try:
                        process.stdout.close()
                    except OSError:
                        pass
        if report is not None:
            report["all_clients_reaped"] = all(p.poll() is not None for p in processes)
            print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
