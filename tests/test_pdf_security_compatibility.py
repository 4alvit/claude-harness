"""Finite object-stream regressions; never run a large-memory attack fixture."""
import importlib.util
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def object_stream_pdf(offsets="valid"):
    """A complete PDF with two compressed objects, below 2 KiB.

    GHSA-59jv-x5x2-gg4c concerns repeated object offsets. Two tiny objects
    reach that validation branch without amplification or a large payload.
    The valid control prevents accepting a parser that rejects every input.
    """
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] >>"
    second = len(page) + 1
    pairs = {"valid": (0, second), "repeated": (0, 0), "decreasing": (1, 0)}[offsets]
    header = f"3 {pairs[0]} 5 {pairs[1]} ".encode("ascii")
    stream = header + page + b" (small fixture)"
    output = bytearray(b"%PDF-1.5\n")
    positions = {}

    def append(number, body):
        positions[number] = len(output)
        output.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")

    append(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    append(2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    append(4, f"<< /Type /ObjStm /N 2 /First {len(header)} /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    positions[6] = len(output)
    entries = [(0, 0, 65535), (1, positions[1], 0), (1, positions[2], 0),
               (2, 4, 0), (1, positions[4], 0), (2, 4, 1), (1, positions[6], 0)]
    xref = b"".join(bytes([kind]) + offset.to_bytes(4, "big") + index.to_bytes(2, "big")
                    for kind, offset, index in entries)
    append(6, f"<< /Type /XRef /Root 1 0 R /Size 7 /W [1 4 2] /Length {len(xref)} >>\nstream\n".encode() + xref + b"\nendstream")
    output.extend(f"startxref\n{positions[6]}\n%%EOF\n".encode())
    assert len(output) < 2048
    return bytes(output)


def group_exists(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False


def isolated_command(command, *, timeout, **kwargs):
    """Own the CLI *and* inherited parser group, including on test timeout."""
    process = subprocess.Popen(command, start_new_session=True, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, **kwargs)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        if group_exists(process.pid):
            raise AssertionError("Completed CLI left a descendant in its owned test group")
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    finally:
        # communicate(timeout=...) does not terminate the process. Stop the
        # exact group we created, then reap the leader and check descendants.
        for event in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, event)
            except ProcessLookupError:
                pass
            try:
                process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                continue
            until = time.monotonic() + 2
            while group_exists(process.pid) and time.monotonic() < until:
                time.sleep(0.01)
            if not group_exists(process.pid):
                break
        if process.poll() is None or group_exists(process.pid):
            raise AssertionError("Owned test process group did not close")


def probe(path):
    import resource
    from pypdf.errors import PdfReadError
    from artifacts import artifacts_mcp as target

    # Bound even the tiny regression independently of the production worker.
    # macOS has no effective RLIMIT_AS; Linux gets an actual address-space cap.
    resource.setrlimit(resource.RLIMIT_CPU, (3, 4))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    memory_limit = None
    if sys.platform != "darwin":
        memory_limit = 256 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
    result = {"cpu_limit": list(resource.getrlimit(resource.RLIMIT_CPU)),
              "address_space_limit": memory_limit}
    try:
        reader = target.pdf_reader(path)
        try:
            result.update(status="accepted", pages=len(reader.pages))
        finally:
            reader.close()
    except PdfReadError as error:
        result.update(status="rejected", reason=str(error))
    print(json.dumps(result))


@unittest.skipUnless(importlib.util.find_spec("pypdf"), "optional pypdf is unavailable")
class PdfSecurityCompatibilityTests(unittest.TestCase):
    def test_valid_and_nonmonotonic_object_streams_in_bounded_children(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "finite.pdf"
            for kind in ("valid", "repeated", "decreasing"):
                with self.subTest(offsets=kind):
                    path.write_bytes(object_stream_pdf(kind))
                    process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--probe", str(path)],
                                             capture_output=True, text=True, timeout=8)
                    self.assertEqual(process.returncode, 0, process.stderr)
                    result = json.loads(process.stdout)
                    self.assertEqual(result["cpu_limit"], [3, 4])
                    self.assertEqual(result["address_space_limit"], None if sys.platform == "darwin" else 256 * 1024 * 1024)
                    if kind == "valid":
                        self.assertEqual(result["status"], "accepted")
                        self.assertEqual(result["pages"], 1)
                    else:
                        self.assertEqual(result["status"], "rejected")
                        self.assertIn("Invalid offset", result["reason"])

    def test_oversized_page_is_rejected_before_rendering(self):
        from pypdf import PdfWriter
        from artifacts import artifacts_mcp as target

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            work, out = base / "work", base / "out"
            work.mkdir()
            out.mkdir()
            path = work / "dimensions.pdf"
            env = {"CLAUDE_HARNESS_WORKDIR": str(work), "CLAUDE_HARNESS_ARTIFACT_DIR": str(out)}
            # Only the tiny MediaBox numbers change: no image data or large
            # allocation. Cover both the edge limit and the total-pixel cap.
            for width, height in ((3001, 72), (3000, 3000), (1000000, 1000000)):
                with self.subTest(width=width, height=height), PdfWriter() as writer:
                    writer.add_blank_page(width=width, height=height)
                    writer.write(path)
                    self.assertLess(path.stat().st_size, 2048)
                    with mock.patch.dict(os.environ, env), mock.patch.object(target, "run_renderer") as renderer:
                        with self.assertRaises(target.ArtifactError) as raised:
                            target.execute("artifact_render_pdf", {"path": str(path), "page": 1, "dpi": 72})
                        self.assertEqual(raised.exception.code, "RENDER_TOO_LARGE")
                        renderer.assert_not_called()
                    self.assertEqual(list(out.iterdir()), [])

    def test_timeout_closes_its_inert_child_and_descendant(self):
        script = """import json, os, signal, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
def stop(signum, frame):
    child.wait(timeout=2)
    raise SystemExit(0)
signal.signal(signal.SIGTERM, stop)
with open(sys.argv[1], 'w') as stream:
    json.dump({'leader': os.getpid(), 'child': child.pid, 'group': os.getpgrp()}, stream)
time.sleep(30)
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.json"
            with self.assertRaises(subprocess.TimeoutExpired):
                isolated_command([sys.executable, "-c", script, str(path)], timeout=2)
            owned = json.loads(path.read_text())
            self.assertEqual(owned["leader"], owned["group"])
            self.assertFalse(group_exists(owned["group"]))
            for pid in (owned["leader"], owned["child"]):
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)

    def test_public_worker_rejects_malformed_input_and_cleans_staging(self):
        # Exercise the actual parent/worker boundary and error mapping, then a
        # valid PDF in that same workspace; no mocks of the parser or worker.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            work, out = base / "work", base / "out"
            work.mkdir()
            out.mkdir()
            sentinel = out / "keep.txt"
            sentinel.write_bytes(b"existing output")
            bad, good = work / "bad.pdf", work / "good.pdf"
            bad.write_bytes(object_stream_pdf("repeated"))
            good.write_bytes(object_stream_pdf())
            env = dict(os.environ, CLAUDE_HARNESS_WORKDIR=str(work), CLAUDE_HARNESS_ARTIFACT_DIR=str(out))
            for path, expected_code in ((bad, 2), (good, 0)):
                process = isolated_command([sys.executable, str(ROOT / "artifacts/artifacts_mcp.py"), "call", "artifact_inspect",
                                          "--arguments", json.dumps({"path": str(path)})],
                                         env=env, timeout=12)
                self.assertEqual(process.returncode, expected_code, process.stderr)
                reply = json.loads(process.stdout)
                self.assertEqual(reply["isError"], bool(expected_code))
                payload = json.loads(reply["content"][0]["text"])
                if expected_code:
                    self.assertEqual(payload["code"], "ARTIFACT_FAILED")
                    self.assertFalse(payload["verified"])
                else:
                    self.assertEqual(payload["page_count"], 1)
                self.assertEqual(list(out.iterdir()), [sentinel])
                self.assertEqual(sentinel.read_bytes(), b"existing output")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(Path(sys.argv[2]))
    else:
        unittest.main()
