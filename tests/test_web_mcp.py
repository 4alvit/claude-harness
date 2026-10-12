"""Offline protocol, source pinning, public-egress and response tests."""
import asyncio
import importlib.util
import io
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("harness_web_tested", ROOT / "web/web_mcp.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)
PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443))]
PRIVATE = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 443))]


class FakeContent:
    def __init__(self, body):
        self.body = body

    async def iter_chunked(self, size):
        for position in range(0, len(self.body), size):
            yield self.body[position:position + size]


class FakeResponse:
    def __init__(self, url="https://example.com/", status=200, body=b"hello", headers=None, charset="utf-8"):
        self.url = url
        self.status = status
        self.headers = headers if headers is not None else {"content-type": "text/plain"}
        self.charset = charset
        self.content = FakeContent(body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class MockHTTP:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []
        self.sessions = []
        self.connectors = []

    def connector(self, **kwargs):
        self.connectors.append(kwargs)

        class Connector:
            async def close(self):
                return None
        return Connector()

    def session(self, **kwargs):
        self.sessions.append(kwargs)
        owner = self

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def get(self, url, **options):
                owner.requests.append((url, options))
                return next(owner.responses)
        return Session()


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = web.dependencies()

    def mocked_fetch(self, responses, url="https://example.com/", addresses=None):
        http = MockHTTP(responses)
        resolver = AsyncMock(return_value=PUBLIC) if addresses is None else addresses
        with patch.object(web, "validated_addresses", resolver), patch.object(self.modules["aiohttp"], "TCPConnector", http.connector), patch.object(self.modules["aiohttp"], "ClientSession", http.session):
            result = asyncio.run(web.fetch_document(url, self.modules))
        return result, http, resolver

    def test_check_is_offline_and_source_changes_fail_closed(self):
        with patch.object(socket, "getaddrinfo", side_effect=AssertionError("must not resolve")):
            check = web.compatibility_check()
        self.assertTrue(check["compatible"])
        self.assertFalse(check["network_used"])
        self.assertFalse(check["installed_files_modified"])
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            for filename in web.SOURCE_HASHES:
                (directory / filename).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(web.source_directory() / filename, directory / filename)
            with (directory / "runtime/web_tools/egress.py").open("a") as stream:
                stream.write("\n# simulated upstream change\n")
            self.assertFalse(web.compatibility_check(directory)["compatible"])
            with patch.object(web, "source_directory", return_value=directory), patch.object(web, "_DEPENDENCIES", None):
                with self.assertRaises(web.WebError) as error:
                    web.dependencies()
                self.assertEqual(error.exception.code, "INCOMPATIBLE_SOURCE")

    def test_imported_web_policy_types_are_checked_before_helper_execution(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            for filename in web.SOURCE_HASHES:
                (directory / filename).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(web.source_directory() / filename, directory / filename)
            with (directory / "application/web_tools/ports.py").open("a") as stream:
                stream.write("\n# simulated policy-type drift\n")
            with patch.object(web, "source_directory", return_value=directory), patch.object(web, "_DEPENDENCIES", None):
                with self.assertRaises(web.WebError) as error:
                    web.dependencies()
                self.assertEqual(error.exception.code, "INCOMPATIBLE_SOURCE")

    def test_helper_loading_does_not_initialize_application_services(self):
        script = (
            "import importlib.util,json,sys; "
            "spec=importlib.util.spec_from_file_location('checked_web',sys.argv[1]); "
            "module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); "
            "module.dependencies(); print(json.dumps(sorted(name for name in sys.modules if name.startswith('free_claude_code.'))))"
        )
        result = subprocess.run([sys.executable, "-c", script, str(ROOT / "web/web_mcp.py")], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        loaded = json.loads(result.stdout)
        self.assertIn("free_claude_code.application.web_tools.ports", loaded)
        self.assertIn("free_claude_code.core.web_tools", loaded)
        for name in loaded:
            self.assertFalse(name.startswith(("free_claude_code.api", "free_claude_code.config", "free_claude_code.runtime.bootstrap")), name)
            self.assertNotIn("service", name)

    def test_arguments_and_url_credentials_are_rejected_before_network(self):
        invalid_urls = ["file:///tmp/a", "http://localhost/", "http://a.local/", "http://127.0.0.1/", "http://[::1]/", "http://224.0.0.1/", "https://user:password@example.com/", "https://user@example.com/", "https://example.com\\@localhost/", "https://example.com:99999/", "https://example.com/\nheader"]
        for url in invalid_urls:
            with self.subTest(url=url), self.assertRaises(web.WebError):
                web.validate_arguments("web_fetch", {"url": url})
        for args in ({"url": "https://example.com", "max_chars": True}, {"url": "https://example.com", "max_chars": 24001}, {"url": "https://example.com", "headers": {}}, {"query": "x", "max_results": 11}, {"query": "x", "domains": []}, {"query": "x", "domains": ["https://example.com"]}):
            with self.subTest(args=args), self.assertRaises(web.WebError):
                web.validate_arguments("web_fetch" if "url" in args else "web_search", args)

    def test_real_pinned_egress_helper_rejects_mixed_dns_answers(self):
        with patch.object(socket, "getaddrinfo", return_value=PUBLIC + PRIVATE):
            with self.assertRaises(web.WebError) as error:
                asyncio.run(web.validated_addresses("https://example.com/", self.modules["egress"]))
        self.assertEqual(error.exception.code, "EGRESS_REJECTED")
        with patch.object(socket, "getaddrinfo", return_value=PUBLIC):
            rows = asyncio.run(web.validated_addresses("https://example.com/", self.modules["egress"]))
        resolver = web.PinnedResolver("example.com", rows)
        pinned = asyncio.run(resolver.resolve("example.com", 443))
        self.assertEqual(pinned[0]["host"], "93.184.216.34")
        with self.assertRaises(web.WebError):
            asyncio.run(resolver.resolve("different.example", 443))

    def test_http_uses_validated_pinning_without_cookies_env_proxies_or_automatic_redirects(self):
        result, http, dns = self.mocked_fetch([FakeResponse()])
        self.assertEqual(result["text"], "hello")
        dns.assert_awaited_once_with("https://example.com/", self.modules["egress"])
        self.assertIsInstance(http.connectors[0]["resolver"], web.PinnedResolver)
        self.assertFalse(http.connectors[0]["use_dns_cache"])
        self.assertFalse(http.sessions[0]["trust_env"])
        self.assertFalse(http.sessions[0]["auto_decompress"])
        self.assertIsInstance(http.sessions[0]["cookie_jar"], self.modules["aiohttp"].DummyCookieJar)
        self.assertEqual(http.requests[0][1], {"allow_redirects": False})

    def test_redirect_revalidates_credentials_and_private_hosts_before_another_http_request(self):
        for target in ("https://secret:password@example.net/", "http://127.0.0.1/"):
            with self.subTest(target=target), self.assertRaises(web.WebError):
                self.mocked_fetch([FakeResponse(status=302, headers={"location": target})])
        dns = AsyncMock(side_effect=[PUBLIC, web.WebError("EGRESS_REJECTED", "private DNS")])
        http = MockHTTP([FakeResponse(status=302, headers={"location": "https://other.example/path"})])
        with patch.object(web, "validated_addresses", dns), patch.object(self.modules["aiohttp"], "TCPConnector", http.connector), patch.object(self.modules["aiohttp"], "ClientSession", http.session):
            with self.assertRaises(web.WebError) as error:
                asyncio.run(web.fetch_document("https://example.com/", self.modules))
        self.assertEqual(error.exception.code, "EGRESS_REJECTED")
        self.assertEqual(len(http.requests), 1)
        self.assertEqual(dns.await_count, 2)

    def test_redirect_limit_body_limit_mime_and_encoding_fail_explicitly(self):
        responses = [FakeResponse(status=302, headers={"location": "/again"})] * (web.MAX_REDIRECTS + 1)
        with self.assertRaises(web.WebError) as error:
            self.mocked_fetch(responses)
        self.assertEqual(error.exception.code, "REDIRECT_REJECTED")
        cases = [(FakeResponse(headers={"content-type": "application/pdf"}), "UNSUPPORTED_CONTENT"),
                 (FakeResponse(headers={"content-type": "text/html", "content-encoding": "gzip"}), "UNSUPPORTED_ENCODING"),
                 (FakeResponse(status=403), "HTTP_ERROR")]
        for response, code in cases:
            with self.subTest(code=code), self.assertRaises(web.WebError) as error:
                self.mocked_fetch([response])
            self.assertEqual(error.exception.code, code)
        with self.assertRaises(web.WebError) as error:
            asyncio.run(web.read_body(FakeResponse(body=b"x" * 17), limit=16))
        self.assertEqual(error.exception.code, "BODY_TOO_LARGE")

    def test_total_deadline_includes_all_redirect_hops(self):
        async def delayed_dns(*args):
            await asyncio.sleep(0.035)
            return PUBLIC
        http = MockHTTP([FakeResponse(status=302, headers={"location": "/again"}), FakeResponse()])
        with patch.object(web, "TOTAL_TIMEOUT", 0.05), patch.object(web, "validated_addresses", delayed_dns), patch.object(self.modules["aiohttp"], "TCPConnector", http.connector), patch.object(self.modules["aiohttp"], "ClientSession", http.session):
            started = time.monotonic()
            with self.assertRaises(web.WebError) as error:
                asyncio.run(web.fetch_document("https://example.com/", self.modules))
        self.assertEqual(error.exception.code, "TIMEOUT")
        self.assertLess(time.monotonic() - started, 0.3)

    def test_stuck_dns_does_not_delay_asyncio_shutdown_past_deadline(self):
        def slow_dns(*args, **kwargs):
            time.sleep(0.2)
            return PUBLIC
        with patch.object(web, "TOTAL_TIMEOUT", 0.02), patch.object(socket, "getaddrinfo", slow_dns):
            started = time.monotonic()
            with self.assertRaises(web.WebError) as error:
                asyncio.run(web.fetch_document("https://example.com/", self.modules))
        self.assertEqual(error.exception.code, "TIMEOUT")
        self.assertLess(time.monotonic() - started, 0.15)

    def test_fetch_extracts_html_and_marks_actual_truncation(self):
        document = {"url": "https://example.com/", "content_type": "text/html", "text": "<title>Example</title><script>secret script</script><p>Hello public world</p>"}
        with patch.object(web, "fetch_document", AsyncMock(return_value=document)):
            result = asyncio.run(web.execute("web_fetch", {"url": document["url"], "max_chars": 5}))
        self.assertEqual(result["title"], "Example")
        self.assertEqual(result["text"], "Hello")
        self.assertTrue(result["truncated"])
        self.assertTrue(result["untrusted_content"])
        self.assertNotIn("script", result["text"])

    def test_search_parser_supports_direct_and_uddg_links_and_domain_filter(self):
        document = {"url": web.SEARCH_ENDPOINT, "content_type": "text/html", "text": '<a class="result-link" href="https://docs.example.com/a">First <b>result</b></a><a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fb">Second</a><a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fb">Duplicate</a>'}
        fetch = AsyncMock(return_value=document)
        with patch.object(web, "fetch_document", fetch):
            result = asyncio.run(web.execute("web_search", {"query": "public docs", "max_results": 10}))
            restricted = asyncio.run(web.execute("web_search", {"query": "public docs", "domains": ["example.com"]}))
        self.assertEqual([item["url"] for item in result["results"]], ["https://docs.example.com/a", "https://example.org/b"])
        self.assertEqual(result["results"][0]["title"], "First result")
        self.assertEqual(len(restricted["results"]), 1)
        self.assertTrue(fetch.await_args.args[0].startswith(web.SEARCH_ENDPOINT + "?q="))
        self.assertIn("site%3Aexample.com", fetch.await_args.args[0])

    def test_search_challenge_and_empty_response_are_errors_not_success(self):
        for body, code in (("<form id='challenge-form'>Verify you are human</form>", "SEARCH_BLOCKED"), ("<html>No results</html>", "SEARCH_EMPTY")):
            with self.subTest(code=code), patch.object(web, "fetch_document", AsyncMock(return_value={"content_type": "text/html", "text": body})):
                result = web.tool_result("web_search", {"query": "example"})
            self.assertTrue(result["isError"])
            value = json.loads(result["content"][0]["text"])
            self.assertEqual(value["code"], code)
            self.assertFalse(value["available"])
            self.assertNotIn("results", value)

    def test_html_title_text_and_search_candidates_are_bounded_before_accumulation(self):
        title, text = web.html_preview("<title>" + "<b>x</b>" * 5000 + "</title>" + "<p>visible</p>" * 5000, self.modules["parsers"])
        self.assertEqual(len(title), 1000)
        self.assertLessEqual(len(text), web.MAX_FETCH_CHARS + 1)
        _, exact_boundary = web.html_preview("<p>" + "x" * web.MAX_FETCH_CHARS + "</p><p>more</p>", self.modules["parsers"])
        self.assertEqual(len(exact_boundary), web.MAX_FETCH_CHARS + 1)
        parser = web.SearchParser()
        parser.feed("".join(f'<a class="result-link" href="https://example.com/{i}">' + ("title " * 500) + "</a>" for i in range(300)))
        self.assertEqual(len(parser.results), web.MAX_SEARCH_CANDIDATES)
        self.assertEqual(len(parser.seen), web.MAX_SEARCH_CANDIDATES)
        self.assertTrue(all(len(result["title"]) <= 500 for result in parser.results))

    def test_stdio_protocol_recovers_from_malformed_json_and_rejects_bad_args(self):
        requests = ['not json', json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}), json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}), json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "web_fetch", "arguments": {"url": "http://localhost/"}}}), json.dumps({"jsonrpc": "2.0", "id": 4, "method": "unknown"})]
        process = subprocess.run([str(ROOT / "web/web-mcp")], input="\n".join(requests) + "\n", capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stderr, "")
        responses = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(responses[0]["error"]["code"], -32700)
        self.assertEqual(responses[1]["result"]["serverInfo"]["name"], "claude-harness-web")
        self.assertEqual([tool["name"] for tool in responses[2]["result"]["tools"]], ["web_fetch", "web_search"])
        self.assertTrue(responses[3]["result"]["isError"])
        self.assertEqual(responses[4]["error"]["code"], -32601)

    def test_protocol_rejects_oversized_input_without_reading_more(self):
        output = io.StringIO()
        with patch.object(web, "REQUEST_LIMIT", 20):
            web.serve(io.StringIO("x" * 30 + "\n"), output)
        self.assertEqual(json.loads(output.getvalue())["error"]["code"], -32600)


if __name__ == "__main__":
    unittest.main()
