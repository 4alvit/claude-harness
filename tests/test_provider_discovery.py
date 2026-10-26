"""Offline adversarial checks for discovery-only provider catalog handling."""
from __future__ import annotations

from copy import deepcopy
from email.message import Message
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import provider_discovery as discovery


REVISION = "639807877a43bb85b34348ccf7146d7376fc75eb"
REPOSITORY = "https://github.com/mnfst/awesome-free-llm-apis"
RAW_URL = "https://raw.githubusercontent.com/mnfst/awesome-free-llm-apis/" + REVISION + "/data.json"


def catalog_fixture(count=3):
    models = [{"id": "fixture/model-" + str(i), "name": "Fixture model " + str(i),
               "context": "~128K", "maxOutput": "—", "modality": "Text (reasoning)",
               "rateLimit": "Limits undocumented; ask provider"} for i in range(count)]
    models.append({"id": None, "name": "+ thousands of other models", "context": "Varies",
                   "maxOutput": "Varies", "modality": "Various", "rateLimit": "Varies"})
    return {"lastUpdated": "2026-10-23", "providers": [{"name": "Fixture Provider",
            "category": "inference_provider", "country": "US", "flag": "🇺🇸",
            "url": "https://provider.invalid/keys", "baseUrl": "https://provider.invalid/v1",
            "description": "Unverified monthly allowance; conditions may change.",
            "footnoteRef": 1, "models": models}],
            "footnotes": [{"id": 1, "text": "Unverified terms: https://provider.invalid/terms"}],
            "glossary": [{"abbreviation": "RPM", "meaning": "Requests per minute"}]}


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def source_fixture(raw):
    return {"schema_version": 1, "repository": REPOSITORY, "revision": REVISION,
            "path": "data.json", "url": RAW_URL, "sha256": hashlib.sha256(raw).hexdigest(),
            "retrieved_at": "2026-10-23T12:00:00Z", "license": "CC0-1.0"}


class Response(io.BytesIO):
    def __init__(self, body, status=200, headers=()):
        super().__init__(body)
        self.status = status
        self.headers = Message()
        for key, value in headers:
            self.headers[key] = value
        self.read1 = mock.Mock(wraps=super().read1)


class ProviderDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name).resolve()
        # Every test is offline, including failure paths accidentally reaching a provider.
        for name in ("connect", "connect_ex"):
            guard = mock.patch.object(socket.socket, name, side_effect=AssertionError("network attempted"))
            guard.start()
            self.addCleanup(guard.stop)
        guard = mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS attempted"))
        guard.start()
        self.addCleanup(guard.stop)
        self.isolated_download = discovery._download
        guard = mock.patch.object(discovery, "_download", side_effect=AssertionError("unmocked catalog fetch"))
        guard.start()
        self.addCleanup(guard.stop)

    def bundle(self, catalog=None, *, raw=None, source=None, name="catalog.json"):
        raw = raw if raw is not None else encode(catalog if catalog is not None else catalog_fixture())
        source = source if source is not None else source_fixture(raw)
        path = self.directory / name
        path.write_bytes(encode({"schema_version": 1, "source": source,
                                 "catalog_text": raw.decode("utf-8")}))
        return path

    def loaded(self, count=3):
        return discovery.load_catalog(self.bundle(catalog_fixture(count)))

    def assert_candidate_only(self, value):
        self.assertEqual(value["selection_status"], "candidate_only")
        self.assertIs(value["inference_allowed"], False)
        self.assertIs(value["claims_verified"], False)

    def cli(self, *args, timeout=8, environment=None):
        home = self.directory / "home"
        home.mkdir(exist_ok=True)
        env = {"PATH": os.defpath, "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": str(ROOT / "tests" / "offline_network")}
        if environment:
            env.update(environment)
        return subprocess.run([sys.executable, str(ROOT / "bin/provider-candidates"), *map(str, args)],
                              cwd=self.directory, env=env, text=True, capture_output=True, timeout=timeout)

    def test_bundled_catalog_digest_and_null_rows(self):
        path = ROOT / "catalogs/free-llm-apis"
        raw = (path / "data.json").read_bytes()
        source = json.loads((path / "source.json").read_text())
        self.assertEqual(source["revision"], REVISION)
        self.assertEqual(source["repository"], REPOSITORY)
        self.assertEqual(source["sha256"], "368969e6647125d4ebbdccd832e078388425fe4f5c68304ff8d580240e9edceb")
        self.assertEqual(source["sha256"], hashlib.sha256(raw).hexdigest())
        loaded = discovery.load_catalog()
        result = discovery.list_candidates(loaded, limit=100)
        self.assert_candidate_only(result)
        expected = sum(m["id"] is not None for p in json.loads(raw)["providers"] for m in p["models"])
        self.assertEqual(result["total"], expected)
        self.assertLessEqual(len(result["candidates"]), 100)
        for candidate in result["candidates"]:
            self.assertIsNotNone(candidate["model_id"])
            self.assert_candidate_only(candidate)

    def test_raw_claims_are_preserved_without_rate_or_capability_inference(self):
        result = discovery.inspect_candidate(self.loaded(), "fixture provider", "fixture/model-1")
        self.assert_candidate_only(result)
        candidate = result.get("candidate", result)
        self.assert_candidate_only(candidate)
        self.assertEqual(candidate["claims"]["context"], "~128K")
        self.assertEqual(candidate["claims"]["max_output"], "—")
        self.assertEqual(candidate["claims"]["rate_limit"], "Limits undocumented; ask provider")
        self.assertTrue(candidate["qualification_required"])

    def test_paging_is_bounded_stable_and_does_not_include_aggregate(self):
        loaded = self.loaded(125)
        first = discovery.list_candidates(loaded)
        self.assertEqual((first["total"], first["offset"], first["limit"]), (125, 0, 20))
        self.assertEqual(len(first["candidates"]), 20)
        page = discovery.list_candidates(loaded, provider="FIXTURE PROVIDER", limit=7, offset=20)
        all_rows = (discovery.list_candidates(loaded, limit=100)["candidates"] +
                    discovery.list_candidates(loaded, limit=100, offset=100)["candidates"])
        self.assertEqual(page["candidates"], all_rows[20:27])
        self.assertEqual(len({row["model_id"] for row in all_rows}), 125)
        self.assertEqual(discovery.list_candidates(loaded, offset=999)["candidates"], [])
        for kwargs in ({"limit": 0}, {"limit": -1}, {"limit": 101}, {"offset": -1},
                       {"limit": True}, {"offset": False}, {"limit": 1.5}):
            with self.subTest(kwargs=kwargs), self.assertRaises(discovery.DiscoveryError):
                discovery.list_candidates(loaded, **kwargs)

    def test_inspection_requires_exact_model_and_provider(self):
        loaded = self.loaded()
        for provider, model in (("Fixture", "fixture/model-1"), ("Fixture Provider", "fixture/model"),
                                ("Fixture Provider", "FIXTURE/MODEL-1"),
                                ("Fixture Provider", "+ thousands of other models")):
            with self.subTest(provider=provider, model=model), self.assertRaises(discovery.DiscoveryError):
                discovery.inspect_candidate(loaded, provider, model)

    def test_duplicate_json_keys_are_rejected_at_every_schema_level(self):
        raw = encode(catalog_fixture()).decode("utf-8")
        variants = [raw.replace('"lastUpdated":', '"lastUpdated":"2000-01-01","lastUpdated":', 1),
                    raw.replace('"baseUrl":', '"baseUrl":"https://evil.invalid","baseUrl":', 1),
                    raw.replace('"id":"fixture/model-0"', '"id":"hidden","id":"fixture/model-0"', 1)]
        for text in variants:
            with self.subTest(raw=text[:100]), self.assertRaises(discovery.DiscoveryError):
                discovery.parse_catalog(text.encode("utf-8"))

    def test_duplicate_provider_and_model_identifiers_are_rejected(self):
        duplicated_model = catalog_fixture()
        duplicated_model["providers"][0]["models"].append(deepcopy(duplicated_model["providers"][0]["models"][0]))
        duplicated_provider = catalog_fixture()
        second = deepcopy(duplicated_provider["providers"][0])
        second["name"] = "FIXTURE PROVIDER"
        duplicated_provider["providers"].append(second)
        for value in (duplicated_model, duplicated_provider):
            with self.subTest(value=value), self.assertRaises(discovery.DiscoveryError):
                discovery.parse_catalog(encode(value))

    def test_nonfinite_deep_truncated_and_invalid_utf8_json_are_rejected(self):
        raw = encode(catalog_fixture())
        variants = [raw[:-1], b"\xff", b"[" * 2000 + b"0" + b"]" * 2000]
        for value in (b"NaN", b"Infinity", b"-Infinity", b"1e999"):
            variants.append(raw.replace(b'"~128K"', value, 1))
        for value in variants:
            with self.subTest(raw=value[:80]), self.assertRaises(discovery.DiscoveryError):
                discovery.parse_catalog(value)

    def test_oversized_catalog_and_bundle_are_rejected(self):
        with self.assertRaises(discovery.DiscoveryError):
            discovery.parse_catalog(b" " * (2 * 1024 * 1024 + 1))
        oversized = self.directory / "oversized.json"
        with oversized.open("wb") as stream:
            stream.truncate(16 * 1024 * 1024 + 1)
        with self.assertRaises(discovery.DiscoveryError):
            discovery.load_catalog(oversized)

    def test_control_characters_cannot_reach_terminal_or_identity_fields(self):
        for character in ("\x00", "\n", "\t", "\x1b", "\x7f", "\x85", "\u202e", "\u2066", "\ud800"):
            for field in ("id", "name", "rateLimit"):
                value = catalog_fixture()
                value["providers"][0]["models"][0][field] += character
                with self.subTest(character=repr(character), field=field), self.assertRaises(discovery.DiscoveryError):
                    discovery.parse_catalog(json.dumps(value, ensure_ascii=True).encode())

    def test_arbitrary_schema_fields_cannot_authorize_inference(self):
        for field, entry in (("inference_allowed", True), ("supported_parameters", ["tools"]),
                             ("checked_at", "2026-10-23")):
            value = catalog_fixture()
            value["providers"][0]["models"][0][field] = entry
            with self.subTest(field=field), self.assertRaises(discovery.DiscoveryError):
                discovery.parse_catalog(encode(value))

    def test_catalog_provenance_is_exact_and_hash_covers_original_bytes(self):
        raw = encode(catalog_fixture())
        original = source_fixture(raw)
        mutations = {"repository": "https://github.com/attacker/catalog", "revision": "main",
                     "path": "../data.json", "url": RAW_URL + "?redirect=https://evil.invalid",
                     "sha256": "0" * 64, "license": "proprietary", "schema_version": True}
        for key, value in mutations.items():
            source = dict(original, **{key: value})
            with self.subTest(key=key), self.assertRaises(discovery.DiscoveryError):
                discovery.load_catalog(self.bundle(raw=raw, source=source))
        with self.assertRaises(discovery.DiscoveryError):
            discovery.load_catalog(self.bundle(raw=raw + b"\n", source=original))
        path = self.bundle(raw=raw + b"\n")
        self.assertEqual(discovery.load_catalog(path)["source"]["sha256"], hashlib.sha256(raw + b"\n").hexdigest())

    def test_raw_catalog_and_duplicate_bundle_metadata_are_rejected(self):
        path = self.directory / "raw.json"
        path.write_bytes(encode(catalog_fixture()))
        with self.assertRaises(discovery.DiscoveryError):
            discovery.load_catalog(path)
        path = self.bundle()
        path.write_text(path.read_text().replace('"schema_version":1', '"schema_version":2,"schema_version":1', 1))
        with self.assertRaises(discovery.DiscoveryError):
            discovery.load_catalog(path)

    def test_nonregular_catalogs_rejected_without_blocking(self):
        regular = self.bundle()
        link = self.directory / "link.json"
        link.symlink_to(regular)
        for path in (link, self.directory):
            with self.subTest(path=path.name), self.assertRaises(discovery.DiscoveryError):
                discovery.load_catalog(path)
        fifo = self.directory / "pipe.json"
        os.mkfifo(fifo)
        result = self.cli("list", "--catalog-file", fifo, "--json", timeout=3)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_list_and_inspect_are_offline_and_do_not_write_state(self):
        path = self.bundle()
        before = {p.relative_to(self.directory): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        with mock.patch.object(discovery, "_download", side_effect=AssertionError("download attempted")) as download:
            loaded = discovery.load_catalog(path)
            discovery.list_candidates(loaded)
            discovery.inspect_candidate(loaded, "Fixture Provider", "fixture/model-0")
            download.assert_not_called()
        after = {p.relative_to(self.directory): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        self.assertEqual(after, before)

    def test_cli_list_inspect_and_invalid_options(self):
        path = self.bundle()
        for args in (("list", "--limit", "2"),
                     ("inspect", "--provider", "Fixture Provider", "--model", "fixture/model-0")):
            result = self.cli(*args, "--catalog-file", path, "--json")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            parsed = json.loads(result.stdout)
            self.assert_candidate_only(parsed)
            if args[0] == "list":
                self.assertEqual(parsed["total"], 3)
                self.assertEqual(len(parsed["candidates"]), 2)
        self.assertEqual(list((self.directory / "home").iterdir()), [])
        for args in (("list", "--limit", "101"), ("list", "--offset", "-1"),
                     ("fetch", "--revision", "main"), ("run",)):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_cli_does_not_leak_synthetic_credentials_or_change_user_files(self):
        path = self.bundle()
        home = self.directory / "home"
        home.mkdir()
        canary = "SYNTHETIC_PROVIDER_SECRET_CANARY_27d15c"
        secret_file = home / ".env"
        secret_file.write_text("OPENAI_API_KEY=" + canary + "\n")
        environment = {key: canary for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "FCC_API_KEY",
                                              "OPENROUTER_API_KEY", "GROQ_API_KEY", "AWS_SECRET_ACCESS_KEY")}
        before = {p.relative_to(self.directory): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        for args in (("list",), ("inspect", "--provider", "Fixture Provider", "--model", "fixture/model-0")):
            result = self.cli(*args, "--catalog-file", path, "--json", environment=environment)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn(canary, result.stdout + result.stderr)
        after = {p.relative_to(self.directory): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_existing_route_annotation_requires_exact_provider_and_endpoint(self):
        # An executable statement makes this fixture fail if inspected via import.
        # Discovery may read the source registry, but must not start its runtime.
        repo = self.directory / "registry-root"
        (repo / "lib").mkdir(parents=True)
        (repo / "lib/model_policy.py").write_text(
            'REGISTRY = {"fixture": {"id": "fixture/model-0"}}\n'
            'raise AssertionError("provider runtime must not be imported")\n')
        for provider, endpoint, expected in (("OpenRouter", "https://openrouter.ai/api/v1", True),
                                              ("Other Provider", "https://openrouter.ai/api/v1", False),
                                              ("OpenRouter", "https://other.invalid/api/v1", False)):
            catalog = catalog_fixture(1)
            catalog["providers"][0].update(name=provider, baseUrl=endpoint)
            loaded = discovery.load_catalog(self.bundle(catalog))
            with self.subTest(provider=provider, endpoint=endpoint), mock.patch.object(discovery, "ROOT", repo):
                row = discovery.list_candidates(loaded)["candidates"][0]
                self.assert_candidate_only(row)
                if expected:
                    self.assertEqual(row["existing_route"]["selector"], "fixture")
                    self.assertIs(row["existing_route"]["availability_verified"], False)
                else:
                    self.assertIsNone(row["existing_route"])

    def test_fetch_requires_explicit_revision_hash_and_bounded_timeout(self):
        output = self.directory / "fetched.json"
        digest = hashlib.sha256(encode(catalog_fixture())).hexdigest()
        invalid = [(revision, digest, 30) for revision in
                   ("main", "HEAD", REVISION[:12], "../" + REVISION, REVISION + "/data.json",
                    "https://evil.invalid/" + REVISION, REVISION.upper(), REVISION + "\n")]
        invalid += [(REVISION, value, 30) for value in ("", "0" * 63, "g" * 64, digest.upper())]
        invalid += [(REVISION, digest, timeout) for timeout in (0, -1, 121, True, float("nan"), float("inf"))]
        with mock.patch.object(discovery, "_download") as download:
            for revision, expected, timeout in invalid:
                with self.subTest(revision=revision, expected=expected, timeout=timeout), self.assertRaises(discovery.DiscoveryError):
                    discovery.fetch_catalog(revision, expected, output, timeout=timeout)
            download.assert_not_called()
        self.assertFalse(output.exists())

    def test_fetch_roundtrip_preserves_raw_bytes_and_never_replaces_files(self):
        raw = encode(catalog_fixture()) + b"\n"
        digest = hashlib.sha256(raw).hexdigest()
        output = self.directory / "fetched.json"
        with mock.patch.object(discovery, "_download", return_value=raw) as download:
            result = discovery.fetch_catalog(REVISION, digest, output)
        self.assertEqual(download.call_count, 1)
        self.assert_candidate_only(result)
        bundle = json.loads(output.read_bytes())
        self.assertEqual(bundle["catalog_text"].encode("utf-8"), raw)
        self.assertEqual(bundle["source"]["repository"], REPOSITORY)
        self.assertEqual(bundle["source"]["revision"], REVISION)
        self.assertEqual(bundle["source"]["sha256"], digest)
        self.assert_candidate_only(discovery.list_candidates(discovery.load_catalog(output)))
        sentinel = output.read_bytes()
        with mock.patch.object(discovery, "_download", return_value=raw):
            with self.assertRaises(discovery.DiscoveryError):
                discovery.fetch_catalog(REVISION, digest, output)
        self.assertEqual(output.read_bytes(), sentinel)

    def test_fetch_invalid_content_hash_and_output_types_leave_no_output(self):
        raw = encode(catalog_fixture())
        digest = hashlib.sha256(raw).hexdigest()
        for number, (payload, expected) in enumerate(((raw, "0" * 64), (b"{}", hashlib.sha256(b"{}").hexdigest()),
                                                      (b"\xff", hashlib.sha256(b"\xff").hexdigest()))):
            output = self.directory / ("bad-" + str(number))
            with mock.patch.object(discovery, "_download", return_value=payload):
                with self.subTest(number=number), self.assertRaises(discovery.DiscoveryError):
                    discovery.fetch_catalog(REVISION, expected, output)
            self.assertFalse(output.exists())
        target = self.directory / "protected"
        target.write_text("unchanged")
        link = self.directory / "output-link"
        link.symlink_to(target)
        fifo = self.directory / "output-pipe"
        os.mkfifo(fifo)
        for output in (link, fifo, self.directory):
            with mock.patch.object(discovery, "_download", return_value=raw):
                with self.subTest(output=output), self.assertRaises(discovery.DiscoveryError):
                    discovery.fetch_catalog(REVISION, digest, output)
        self.assertEqual(target.read_text(), "unchanged")

    def test_fetch_rejects_parent_symlink_and_output_created_during_download(self):
        raw = encode(catalog_fixture())
        digest = hashlib.sha256(raw).hexdigest()
        real_parent = self.directory / "real"
        real_parent.mkdir()
        alias = self.directory / "alias"
        alias.symlink_to(real_parent, target_is_directory=True)
        with mock.patch.object(discovery, "_download", return_value=raw):
            with self.assertRaises(discovery.DiscoveryError):
                discovery.fetch_catalog(REVISION, digest, alias / "new.json")
        self.assertEqual(list(real_parent.iterdir()), [])
        output = self.directory / "raced.json"

        def create_output(*args, **kwargs):
            output.write_text("other writer's data")
            return raw

        with mock.patch.object(discovery, "_download", side_effect=create_output):
            with self.assertRaises(discovery.DiscoveryError):
                discovery.fetch_catalog(REVISION, digest, output)
        self.assertEqual(output.read_text(), "other writer's data")

    def connection(self, response):
        connection = mock.Mock()
        connection.sock = None
        connection.getresponse.return_value = response
        return connection

    def test_download_uses_only_fixed_https_host_and_exact_commit_path(self):
        raw = encode(catalog_fixture())
        response = Response(raw, headers=(("Content-Length", str(len(raw))),))
        connection = self.connection(response)
        with mock.patch.object(discovery.http.client, "HTTPSConnection", return_value=connection) as factory:
            with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://provider.invalid/proxy",
                                              "OPENAI_API_KEY": "synthetic-secret-never-send"}):
                actual = discovery._download_once(REVISION, 5)
        self.assertEqual(actual, raw)
        factory.assert_called_once_with("raw.githubusercontent.com", timeout=5)
        args, kwargs = connection.request.call_args
        self.assertEqual(args, ("GET", "/mnfst/awesome-free-llm-apis/" + REVISION + "/data.json"))
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertNotIn("synthetic-secret-never-send", repr(kwargs))
        connection.request.assert_called_once()
        connection.close.assert_called_once()

    def test_redirects_and_non_success_status_never_fetch_target_or_read_body(self):
        for status in (301, 302, 303, 307, 308, 401, 404, 429, 500):
            response = Response(b"do not read", status=status,
                                headers=(("Location", "https://provider.invalid/chat/completions"),))
            connection = self.connection(response)
            with self.subTest(status=status):
                with mock.patch.object(discovery.http.client, "HTTPSConnection", return_value=connection) as factory:
                    with self.assertRaises(discovery.DiscoveryError):
                        discovery._download_once(REVISION, 5)
                factory.assert_called_once()
                connection.request.assert_called_once()
                response.read1.assert_not_called()
                connection.close.assert_called_once()

    def test_ambiguous_encoded_and_oversized_http_headers_are_rejected(self):
        raw = encode(catalog_fixture())
        cases = [(("Content-Length", str(len(raw))), ("Content-Length", str(len(raw)))),
                 (("Content-Length", "-1"),), (("Content-Length", "1.5"),),
                 (("Content-Length", "2097153"),), (("Content-Encoding", "gzip"),),
                 (("Content-Length", str(len(raw))), ("Transfer-Encoding", "chunked"))]
        for headers in cases:
            response = Response(raw, headers=headers)
            connection = self.connection(response)
            with self.subTest(headers=headers):
                with mock.patch.object(discovery.http.client, "HTTPSConnection", return_value=connection):
                    with self.assertRaises(discovery.DiscoveryError):
                        discovery._download_once(REVISION, 5)
                response.read1.assert_not_called()
                connection.close.assert_called_once()

    def test_truncated_oversized_and_deadline_http_reads_are_rejected(self):
        raw = encode(catalog_fixture())
        cases = [Response(raw, headers=(("Content-Length", str(len(raw) + 1)),)),
                 Response(b"x" * (2 * 1024 * 1024 + 1))]
        for response in cases:
            connection = self.connection(response)
            with mock.patch.object(discovery.http.client, "HTTPSConnection", return_value=connection):
                with self.assertRaises(discovery.DiscoveryError):
                    discovery._download_once(REVISION, 5)
            connection.close.assert_called_once()
        connection = self.connection(Response(raw))
        with mock.patch.object(discovery.http.client, "HTTPSConnection", return_value=connection):
            with mock.patch.object(discovery.time, "monotonic", side_effect=(0, 6)):
                with self.assertRaises(discovery.DiscoveryError):
                    discovery._download_once(REVISION, 5)
        connection.close.assert_called_once()

    def test_transport_failure_leaves_no_bundle(self):
        raw = encode(catalog_fixture())
        output = self.directory / "failure.json"
        for failure in (OSError("synthetic connection failure"), http.client.IncompleteRead(b"partial")):
            with mock.patch.object(discovery, "_download", side_effect=failure):
                with self.subTest(failure=type(failure).__name__), self.assertRaises((discovery.DiscoveryError, OSError, http.client.HTTPException)):
                    discovery.fetch_catalog(REVISION, hashlib.sha256(raw).hexdigest(), output)
            self.assertFalse(output.exists())

    def test_isolated_fetch_clears_environment_and_enforces_parent_deadline(self):
        raw = encode(catalog_fixture())
        result = subprocess.CompletedProcess([], 0, stdout=raw)
        with mock.patch.object(discovery.subprocess, "run", return_value=result) as run:
            self.assertEqual(self.isolated_download(REVISION, 7), raw)
        command = run.call_args.args[0]
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(command[1:4], ["-E", "-s", "-S"])
        self.assertEqual(Path(command[4]), Path(discovery.__file__).resolve())
        self.assertEqual(command[5:], ["--_fetch-child", REVISION, "7"])
        self.assertEqual(run.call_args.kwargs["env"], {})
        self.assertEqual(run.call_args.kwargs["timeout"], 7)
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
        with mock.patch.object(discovery.subprocess, "run", side_effect=subprocess.TimeoutExpired(command, 7)):
            with self.assertRaisesRegex(discovery.DiscoveryError, "deadline"):
                self.isolated_download(REVISION, 7)
        for result in (subprocess.CompletedProcess([], 2, stdout=b""),
                       subprocess.CompletedProcess([], 0, stdout=b"x" * (2 * 1024 * 1024 + 1))):
            with mock.patch.object(discovery.subprocess, "run", return_value=result):
                with self.assertRaises(discovery.DiscoveryError):
                    self.isolated_download(REVISION, 7)

    def test_atomic_publication_leaves_no_partial_file_after_sync_failure(self):
        raw = encode(catalog_fixture())
        output = self.directory / "atomic.json"
        with mock.patch.object(discovery, "_download", return_value=raw):
            with mock.patch.object(discovery.os, "fsync", side_effect=OSError("synthetic disk failure")):
                with self.assertRaises(discovery.DiscoveryError):
                    discovery.fetch_catalog(REVISION, hashlib.sha256(raw).hexdigest(), output)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_real_http_parser_rejects_incomplete_chunked_body(self):
        raw = encode(catalog_fixture())
        chunk = (hex(len(raw))[2:].encode() + b"\r\n" + raw + b"\r\n")
        for suffix, valid in ((b"0\r\n\r\n", True), (b"", False)):
            stream = io.BytesIO(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + chunk + suffix)
            transport = mock.Mock()
            transport.makefile.return_value = stream
            response = http.client.HTTPResponse(transport)
            response.begin()
            connection = self.connection(response)
            with self.subTest(valid=valid):
                with mock.patch.object(discovery.http.client, "HTTPSConnection", return_value=connection):
                    if valid:
                        self.assertEqual(discovery._download_once(REVISION, 5), raw)
                    else:
                        with self.assertRaises((discovery.DiscoveryError, http.client.HTTPException)):
                            discovery._download_once(REVISION, 5)
                connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
