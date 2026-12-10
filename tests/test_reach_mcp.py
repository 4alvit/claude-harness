"""Public research input boundaries, real subprocess limits and CLI projection."""
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import select
import signal
import socket
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tested_reach", ROOT / "web/reach_mcp.py")
reach = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reach)
bootstrap = runpy.run_path(str(ROOT / "web/reach_runner.py"))


def response(channel="web", action="search", backend="exa", items=None):
    return {"schema_version": 1, "ok": True, "channel": channel, "action": action,
            "backend": backend, "error": None, "items": items if items is not None else [
                {"url": "https://example.com/a", "title": "source", "text": "evidence"}]}


class ReachTests(unittest.TestCase):
    def ready(self):
        return mock.patch.object(reach, "compatibility_check", return_value={
            "compatible": True, "executable": "/installed/agent-reach",
            "command": ["/installed/python", "-I", "/adapter/reach_runner.py"]})

    def test_catalog_does_not_offer_login_install_auto_dispatch_or_shell(self):
        self.assertEqual(set(reach.CATALOG), {"web_search", "web_fetch", "github_search", "github_read", "youtube_search", "youtube_subtitle"})
        invalid = [
            ("read", {"url": "https://reddit.com/a"}),
            ("web_search", {"query": "x", "backend": "browser"}),
            ("web_search", {"query": "x", "max_results": True}),
            ("web_search", {"query": "x", "max_results": 11}),
            ("web_fetch", {"url": "http://127.0.0.1"}),
            ("web_fetch", {"url": "https://secret:password@example.com"}),
            ("web_fetch", {"url": "http://service.local"}),
            ("web_fetch", {"url": "https://example.com", "max_chars": 24001}),
            ("youtube_subtitle", {"url": "https://youtube.com.evil.test/watch?v=x"}),
            ("youtube_subtitle", {"url": "https://youtube.com/watch?v=x", "languages": "en,--exec"}),
            ("github_read", {"target": "https://github.com/a/b/security/advisories/x"}),
            ("github_read", {"target": "https://github.com/a/b?token=secret"}),
            ("github_search", {"query": "x OR is:private"}),
        ]
        with mock.patch.object(reach, "run_json", side_effect=AssertionError("must not execute")):
            for name, arguments in invalid:
                with self.subTest(name=name, arguments=arguments):
                    self.assertTrue(reach.tool_result(name, arguments)["isError"])

    def test_search_query_cannot_be_parsed_as_flags(self):
        with self.ready(), mock.patch.object(reach, "run_json", return_value=response()) as run:
            result = reach.execute("web_search", {"query": "--backend browser; $(id)", "max_results": 3})
        argv = run.call_args.args[0]
        self.assertEqual(argv[-2:], ["--", "--backend browser; $(id)"])
        self.assertEqual(argv[3:5], ["web", "search"])
        self.assertEqual(argv[argv.index("--backend") + 1], "exa")
        self.assertEqual(result["items"][0]["text"], "evidence")
        self.assertTrue(result["untrusted_content"])

    def test_fetch_caps_aggregate_text_and_omits_raw_fields(self):
        result = response(action="read", backend="jina", items=[
            {"url": "https://example.com/a", "text": "12345", "raw": {"secret": "omit"}},
            {"url": "https://example.com/b", "text": "67890"}])
        with self.ready(), mock.patch.object(reach, "run_json", return_value=result):
            actual = reach.execute("web_fetch", {"url": "https://example.com", "max_chars": 3})
        self.assertEqual([x["text"] for x in actual["items"]], ["123", ""])
        self.assertTrue(actual["truncated"])
        self.assertNotIn("secret", json.dumps(actual))
        self.assertIn("retrieved_at", actual)

    def test_backend_mismatch_empty_and_malformed_items_fail(self):
        for bad in (response(backend="browser"), response(channel="reddit"), response(items=[]),
                    response(items=[{"text": "no citation"}]),
                    response(items=[{"url": "http://localhost", "text": "bad"}])):
            with self.subTest(bad=bad), self.ready(), mock.patch.object(reach, "run_json", return_value=bad):
                self.assertTrue(reach.tool_result("web_search", {"query": "x"})["isError"])

    def test_rate_limit_does_not_retry_or_expose_upstream_hints(self):
        bad = response()
        bad.update(ok=False, error={"code": "RATE_LIMITED", "message": "secret-value", "hint": "install browser"})
        with self.ready(), mock.patch.object(reach, "run_json", return_value=bad) as run:
            result = reach.tool_result("web_search", {"query": "x"})
        self.assertEqual(run.call_count, 1)
        self.assertEqual(json.loads(result["content"][0]["text"])["code"], "RATE_LIMITED")
        self.assertNotIn("secret-value", json.dumps(result))

    def test_github_read_requires_public_visibility_before_content(self):
        with self.ready(), mock.patch.object(reach, "require_public_repository", side_effect=reach.WebError("PUBLIC_VISIBILITY_UNVERIFIED", "no public metadata")), mock.patch.object(reach, "run_json") as run:
            result = reach.tool_result("github_read", {"target": "https://github.com/owner/repo"})
        self.assertTrue(result["isError"])
        run.assert_not_called()
        found = response(channel="github", backend="github-api", items=[{"url": "https://github.com/a/b", "text": "repo"}])
        with self.ready(), mock.patch.object(reach, "run_json", return_value=found) as run:
            reach.execute("github_search", {"query": "zigbee language:C"})
        self.assertEqual(run.call_args.args[0][-1], "zigbee language:C is:public")

    def test_public_visibility_probe_does_not_forward_auth_or_allow_redirects(self):
        stream = io.BytesIO(json.dumps({"private": False, "full_name": "Owner/Repo"}).encode())
        opener = mock.Mock()
        opener.open.return_value = stream
        with mock.patch.object(reach.urllib.request, "build_opener", return_value=opener) as build:
            reach.require_public_repository("owner/repo/issues/1")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/owner/repo")
        self.assertNotIn("Authorization", dict(request.header_items()))
        self.assertEqual(build.call_args.args[0].proxies, {})
        self.assertIsInstance(build.call_args.args[1], reach._NoRedirect)

    def test_youtube_shim_disables_configs_and_plugins_before_upstream_arguments(self):
        original = lambda *args: ["/python", "-m", "yt_dlp", "--no-warnings", *args]
        actual = bootstrap["config_free_argv"](original, "--dump-json", "https://youtube.com/watch?v=x")
        self.assertEqual(actual[:5], ["/python", "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs"])
        with self.assertRaises(RuntimeError):
            bootstrap["config_free_argv"](lambda *args: ["sh", "-c", "anything"])

    def test_environment_drops_credentials_and_injection_variables(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "secret", "ANTHROPIC_API_KEY": "secret", "PYTHONPATH": "/injected", "CDP_URL": "http://browser", "REACH_API_SUPERVISED": "0"}):
            env = reach.command_environment()
        for key in ("GH_TOKEN", "ANTHROPIC_API_KEY", "PYTHONPATH", "CDP_URL"):
            self.assertNotIn(key, env)
        self.assertEqual(env["REACH_API_SUPERVISED"], "1")
        self.assertEqual(env["YTDLP_NO_PLUGINS"], "1")

    def test_version_and_source_attestation_are_required(self):
        for version in ("1.5.0", "1.6.2", "1.6.1", None):
            value = {"schema_version": 1, "ok": True, "action": "version", "result": {"version": version}}
            with mock.patch.object(reach, "executable", return_value="/fake/agent-reach"), mock.patch.object(reach, "runtime_command", return_value=["/fake/python"]), mock.patch.object(reach, "run_json", return_value=value):
                self.assertFalse(reach.compatibility_check()["compatible"])

    def test_caption_default_requests_one_language(self):
        args = reach.validate("youtube_subtitle", {"url": "https://www.youtube.com/watch?v=abcdefghijk&list=large-playlist"})
        self.assertEqual(args["languages"], "en")
        self.assertEqual(args["url"], "https://www.youtube.com/watch?v=abcdefghijk")
        with self.assertRaises(reach.WebError):
            reach.validate("youtube_subtitle", {"url": "https://youtube.com/playlist?list=anything"})

    def test_timeout_stops_descendants_that_keep_pipes_open(self):
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "escaped"
            descendant = "import time,pathlib;time.sleep(1);pathlib.Path(" + repr(str(marker)) + ").write_text('bad')"
            parent = "import subprocess,sys;subprocess.Popen([sys.executable,'-c'," + repr(descendant) + "]);print('{\"schema_version\":1,\"ok\":true}',flush=True)"
            with self.assertRaises(reach.WebError) as error:
                reach.run_json([sys.executable, "-c", parent], .3)
            self.assertEqual(error.exception.code, "TIMEOUT")
            time.sleep(1)
            self.assertFalse(marker.exists())

    def control_descendant(self, root, endpoint, nonce):
        return f'''import json,os,pathlib,socket
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as channel:
    channel.connect({str(endpoint)!r})
    channel.sendall((json.dumps({{'nonce':{nonce!r},'pid':os.getpid(),'pgid':os.getpgrp()}})+'\\n').encode())
    if channel.recv(1)==b'R':
        pathlib.Path({str(root / 'escaped')!r}).write_text('orphan')
'''

    def descendant_handshake(self, listener, deadline, nonce):
        remaining = deadline - time.monotonic()
        self.assertGreater(remaining, 0, 'descendant readiness allowance exhausted')
        listener.settimeout(remaining)
        channel, _ = listener.accept()
        try:
            payload = b''
            while not payload.endswith(b'\n'):
                remaining = deadline - time.monotonic()
                self.assertGreater(remaining, 0, 'descendant handshake exceeded readiness allowance')
                channel.settimeout(remaining)
                chunk = channel.recv(256)
                self.assertTrue(chunk, 'descendant closed before handshake')
                payload += chunk
                self.assertLessEqual(len(payload), 512)
            identity = json.loads(payload)
            self.assertEqual(identity['nonce'], nonce)
            self.assertIs(type(identity['pid']), int)
            self.assertIs(type(identity['pgid']), int)
            self.assertEqual(os.getpgid(identity['pid']), identity['pgid'])
            return channel, identity
        except BaseException:
            channel.close()
            raise

    def caption_child(self, root, endpoint=None, nonce=None):
        """Exercise the real bootstrap temp shim without an installed package."""
        descendant = (self.control_descendant(root, endpoint, nonce) if endpoint is not None else
            'import pathlib,time;time.sleep(1);pathlib.Path(' + repr(str(root / 'escaped')) + ').write_text("orphan")')
        return f'''import json,os,pathlib,runpy,subprocess,sys,time,types
shim = runpy.run_path({str(ROOT / 'web/reach_runner.py')!r})
youtube = types.SimpleNamespace(_ytdlp_argv=lambda *args: [sys.executable, '-m', 'yt_dlp', *args])
shim['install_youtube_shims'](youtube)
with youtube.private_temporary_directory(prefix='agent-reach-subs-') as caption:
    pathlib.Path(caption, 'video.en.vtt.part').write_text('partial caption')
    descendant=subprocess.Popen([sys.executable, '-c', {descendant!r}])
    pathlib.Path({str(root / 'ready')!r}).write_text(json.dumps({{'scratch':os.environ['HARNESS_REACH_SCRATCH'],'pid':os.getpid(),'home':os.environ.get('HOME'),'descendant':descendant.pid}}))
    time.sleep(20)
'''

    def test_deadline_removes_parent_owned_partial_caption_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(reach.WebError) as error:
                reach.run_json([sys.executable, '-c', self.caption_child(root)], .5)
            self.assertEqual(error.exception.code, 'TIMEOUT')
            ready = json.loads((root / 'ready').read_text())
            self.assertFalse(Path(ready['scratch']).exists())
            self.assertEqual(ready['home'], os.environ.get('HOME'))
            time.sleep(1.1)
            self.assertFalse((root / 'escaped').exists())

    def test_signal_mcp_cancel_and_disconnect_stop_descendants_and_remove_captions(self):
        for mode in ('signal', 'notification', 'disconnect', 'overflow_cancel', 'overflow_disconnect'):
            with (self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder,
                  tempfile.TemporaryDirectory(prefix='reach-control-', dir='/tmp') as control_folder,
                  socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener):
                root = Path(folder)
                endpoint = Path(control_folder) / 'control'
                nonce = secrets.token_hex(16)
                listener.bind(str(endpoint))
                endpoint.chmod(0o600)
                listener.listen(1)
                outer = f'''import importlib.util,sys
spec=importlib.util.spec_from_file_location('reach',{str(ROOT / 'web/reach_mcp.py')!r})
reach=importlib.util.module_from_spec(spec);spec.loader.exec_module(reach)
command=[sys.executable,'-c',{self.caption_child(root, endpoint, nonce)!r}]
'''
                if mode == 'signal':
                    outer += 'reach.run_json(command,20)\n'
                else:
                    outer += 'reach.execute=lambda name,arguments,cancel=None: reach.run_json(command,20,cancel=cancel)\nreach.serve()\n'
                process = subprocess.Popen([sys.executable, '-c', outer], stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, start_new_session=True)
                child_pid = None
                channel = None
                try:
                    if mode != 'signal':
                        process.stdin.write(json.dumps({'jsonrpc':'2.0','id':7,'method':'tools/call','params':{'name':'youtube_subtitle'}}) + '\n')
                        process.stdin.flush()
                    deadline = time.monotonic() + 5
                    while not (root / 'ready').exists() and time.monotonic() < deadline:
                        time.sleep(.02)
                    self.assertTrue((root / 'ready').exists(), 'caption child did not start')
                    ready = json.loads((root / 'ready').read_text())
                    child_pid = ready['pid']
                    channel, identity = self.descendant_handshake(listener, deadline, nonce)
                    self.assertEqual(identity['pid'], ready['descendant'])
                    self.assertEqual(identity['pgid'], child_pid)
                    self.assertFalse((root / 'escaped').exists())
                    self.assertFalse(select.select([channel], [], [], 0)[0], 'descendant must be waiting before cancellation')
                    if mode.startswith('overflow_'):
                        process.stdin.write(''.join(json.dumps({'jsonrpc':'2.0','id':100+i,'method':'ping'}) + '\n' for i in range(20)))
                        if mode == 'overflow_cancel':
                            process.stdin.write(json.dumps({'jsonrpc':'2.0','method':'notifications/cancelled','params':{'requestId':7}}) + '\n')
                        process.stdin.flush()
                        if mode == 'overflow_cancel':
                            # The full queue must cancel without waiting for
                            # EOF or the action's 20-second deadline.
                            process.wait(timeout=3)
                    if mode == 'signal':
                        os.killpg(process.pid, signal.SIGTERM)
                    elif mode == 'notification':
                        process.stdin.write(json.dumps({'jsonrpc':'2.0','method':'notifications/cancelled','params':{'requestId':7}}) + '\n')
                        process.stdin.flush()
                        readable, _, _ = select.select([process.stdout], [], [], 3)
                        self.assertTrue(readable, 'MCP cancellation did not return promptly')
                        reply = json.loads(process.stdout.readline())
                        self.assertEqual(json.loads(reply['result']['content'][0]['text'])['code'], 'CANCELLED')
                        process.stdin.write(json.dumps({'jsonrpc':'2.0','id':8,'method':'ping'}) + '\n')
                        process.stdin.flush()
                        readable, _, _ = select.select([process.stdout], [], [], 3)
                        self.assertTrue(readable, 'cancellation must leave MCP server usable')
                        self.assertEqual(json.loads(process.stdout.readline())['result'], {})
                    process.stdin.close()
                    process.stdin = None
                    stdout, stderr = process.communicate(timeout=3)
                    self.assertEqual(process.returncode, 143 if mode == 'signal' else 0, stderr)
                    if mode in ('disconnect', 'overflow_cancel', 'overflow_disconnect'):
                        reply = json.loads(stdout)
                        self.assertEqual(json.loads(reply['result']['content'][0]['text'])['code'], 'CANCELLED')
                    self.assertFalse(Path(ready['scratch']).exists())
                    self.assertEqual(ready['home'], os.environ.get('HOME'))
                    # The identified descendant owns this socket and blocks on
                    # our release byte, which cancellation never sends. EOF
                    # therefore observes its exit, independent of outer pipes.
                    channel.settimeout(1.1)
                    self.assertEqual(channel.recv(1), b'', 'descendant survived cancellation')
                    self.assertFalse((root / 'escaped').exists())
                finally:
                    if channel is not None:
                        channel.close()
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate()
                    if child_pid:
                        try:
                            os.killpg(child_pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            pass

    def test_descendant_control_positive_release_produces_marker(self):
        with (tempfile.TemporaryDirectory() as folder,
              tempfile.TemporaryDirectory(prefix='reach-control-', dir='/tmp') as control_folder,
              socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener):
            root = Path(folder)
            endpoint = Path(control_folder) / 'control'
            nonce = secrets.token_hex(16)
            listener.bind(str(endpoint))
            endpoint.chmod(0o600)
            listener.listen(1)
            process = subprocess.Popen([sys.executable, '-c', self.control_descendant(root, endpoint, nonce)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            channel = None
            try:
                channel, identity = self.descendant_handshake(listener, time.monotonic() + 5, nonce)
                self.assertEqual(identity['pid'], process.pid)
                self.assertEqual(identity['pgid'], process.pid)
                self.assertFalse((root / 'escaped').exists())
                self.assertFalse(select.select([channel], [], [], 0)[0], 'probe must wait for release')
                channel.sendall(b'R')
                _, stderr = process.communicate(timeout=3)
                self.assertEqual(process.returncode, 0, stderr)
                self.assertEqual((root / 'escaped').read_text(), 'orphan')
                channel.settimeout(1.1)
                self.assertEqual(channel.recv(1), b'')
            finally:
                if channel is not None:
                    channel.close()
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()

    def test_subprocess_protocol_and_limits(self):
        value = {"schema_version": 1, "ok": True}
        command = [sys.executable, "-c", "import json; print(" + repr(json.dumps(value)) + ")"]
        self.assertEqual(reach.run_json(command, 5), value)
        for code, expected in (("print('not json')", "INVALID_RESPONSE"),
                               ("import time; time.sleep(10)", "TIMEOUT"),
                               ("import sys; sys.stderr.write('x'*5000); sys.stderr.flush()", "OUTPUT_LIMIT")):
            with self.subTest(expected=expected), mock.patch.object(reach, "MAX_OUTPUT_BYTES", 1024):
                with self.assertRaises(reach.WebError) as error:
                    reach.run_json([sys.executable, "-c", code], .3 if expected == "TIMEOUT" else 5)
                self.assertEqual(error.exception.code, expected)

    def test_oversized_and_unknown_mcp_requests_do_not_execute(self):
        requests = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "setup"}}]
        out = io.StringIO()
        with mock.patch.object(reach, "run_json", side_effect=AssertionError("no process")):
            reach.serve(io.StringIO("\n".join(json.dumps(x) for x in requests) + "\n"), out)
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(rows[0]["result"]["tools"]), 6)
        self.assertTrue(rows[1]["result"]["isError"])
        out = io.StringIO()
        reach.serve(io.StringIO("x" * (reach.MAX_REQUEST_BYTES + 1)), out)
        self.assertIn("error", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
