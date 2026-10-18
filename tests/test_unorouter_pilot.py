"""The optional UnoRouter probe must remain bounded, explicit and synthetic."""
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import unorouter_pilot as pilot


MODEL = "fixture-coder:free"
GROUP = "fixture-free-lane"
SECRET = "sk-fixture-secret-never-in-evidence"
EXPECTED = {"case": "sum-v1", "total": 42, "count": 3}


def catalog_row():
    return {
        "model_name": MODEL, "type": "text", "is_free": True, "online": True,
        "input_price": 0, "output_price": 0, "fixed_price": 0, "tags": ["Text", "Tools"],
        "chat": True, "is_fixed_price": False, "is_tiered": False,
        "supported_endpoint_types": ["openai"],
    }


def detail():
    return {
        **catalog_row(), "model_ratio": 0, "completion_ratio": 1, "cache_ratio": 1,
        "group_ratio": {GROUP: 1}, "enable_groups": [GROUP], "auto_chain": [GROUP],
        "metadata": {
            "contextWindow": 16384, "maxInputTokens": 8192, "maxOutputTokens": 2048,
            "inputModalities": ["text"], "outputModalities": ["text"],
            "supportsTools": True, "supportsResponseFormat": True,
            "supportedParameters": ["max_tokens", "response_format", "tools", "tool_choice"],
        },
    }


def response(case="structured"):
    message = {"role": "assistant", "content": json.dumps(EXPECTED)}
    reason = "stop"
    if case == "tool-call":
        message = {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call-fixture", "type": "function", "function": {
                "name": "record_probe", "arguments": json.dumps(EXPECTED),
            },
        }]}
        reason = "tool_calls"
    return {"model": MODEL, "choices": [{"index": 0, "finish_reason": reason, "message": message}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100}}


class RoutePolicyTests(unittest.TestCase):
    def test_valid_pinned_free_route_and_synthetic_responses(self):
        for case in ("structured", "tool-call"):
            with self.subTest(case=case):
                self.assertIsInstance(pilot.validate_route(detail(), MODEL, GROUP, case), dict)
                self.assertTrue(pilot.validate_response(response(case), case, model=MODEL)["passed"])

    def test_catalog_rejects_paid_offline_nontext_and_unsupported_rows(self):
        invalid = [
            {"is_free": False}, {"online": False}, {"type": "image"},
            {"input_price": 0.001}, {"output_price": "NaN"},
            {"supported_endpoint_types": ["anthropic"]},
        ]
        for mutation in invalid:
            with self.subTest(mutation=mutation):
                result = pilot.catalog_candidates({"models": [{**catalog_row(), **mutation}]})
                self.assertEqual(result, [])

    def test_catalog_http_200_failure_cannot_be_a_successful_empty_catalog(self):
        with self.assertRaises(pilot.PilotError):
            pilot.catalog_candidates({"success": False, "message": SECRET})

    def test_exact_nonautomatic_free_model_and_group_are_required(self):
        for model in ("", "auto", "openrouter/free", "fixture-coder", MODEL + "\n", "../" + MODEL):
            with self.subTest(model=model), self.assertRaises(pilot.PilotError):
                pilot.validate_route(detail(), model, GROUP, "structured")
        for group in ("", "auto", "missing", GROUP + "\r\nAuthorization: bad", [GROUP], None):
            with self.subTest(group=group), self.assertRaises(pilot.PilotError):
                pilot.validate_route(detail(), MODEL, group, "structured")

    def test_price_components_fail_closed_even_if_product_would_be_zero(self):
        for field in ("input_price", "output_price", "model_ratio", "completion_ratio", "cache_ratio"):
            for bad in (None, True, -1, "NaN", "Infinity", "unknown", {}, []):
                value = detail()
                value[field] = bad
                with self.subTest(field=field, bad=bad), self.assertRaises(pilot.PilotError):
                    pilot.validate_route(value, MODEL, GROUP, "structured")
        for field in ("input_price", "output_price", "model_ratio"):
            value = detail()
            value[field] = 0.001
            with self.subTest(field=field), self.assertRaises(pilot.PilotError):
                pilot.validate_route(value, MODEL, GROUP, "structured")

    def test_cheapest_price_is_not_pinned_group_price(self):
        value = detail()
        value.update(model_ratio=1, group_ratio={GROUP: 1, "other-free-lane": 0})
        with self.assertRaises(pilot.PilotError):
            pilot.validate_route(value, MODEL, GROUP, "structured")

    def test_unknown_pinned_group_and_unavailable_group_are_rejected(self):
        for mutation in ({"group_ratio": {}}, {"enable_groups": []}, {"group_ratio": {GROUP: "NaN"}},
                         {"model_name": "different:free"}, {"success": False}):
            with self.subTest(mutation=mutation), self.assertRaises(pilot.PilotError):
                pilot.validate_route({**detail(), **mutation}, MODEL, GROUP, "structured")

    def test_missing_price_or_context_fields_block_dispatch(self):
        for field in ("input_price", "output_price", "model_ratio", "completion_ratio", "cache_ratio"):
            value = detail()
            value.pop(field)
            with self.subTest(field=field), self.assertRaises(pilot.PilotError):
                pilot.validate_route(value, MODEL, GROUP, "structured")
        for field in ("contextWindow", "maxInputTokens", "maxOutputTokens"):
            for bad in (None, 0, True, -1, "16384"):
                value = detail()
                value["metadata"][field] = bad
                with self.subTest(field=field, bad=bad), self.assertRaises(pilot.PilotError):
                    pilot.validate_route(value, MODEL, GROUP, "structured")

    def test_tool_call_case_needs_explicit_tools_capability(self):
        value = detail()
        value["metadata"]["supportsTools"] = False
        with self.assertRaises(pilot.PilotError):
            pilot.validate_route(value, MODEL, GROUP, "tool-call")

    def test_unknown_prices_and_extreme_ratios_fail_safely(self):
        for mutation in ({"cache_write_price": 1}, {"request_price": None},
                         {"model_ratio": "1e9999999", "group_ratio": {GROUP: "1e9999999"}}):
            with self.subTest(mutation=mutation), self.assertRaises(pilot.PilotError):
                pilot.validate_route({**detail(), **mutation}, MODEL, GROUP, "structured")

    def test_duplicate_catalog_model_is_not_an_unambiguous_candidate(self):
        with self.assertRaises(pilot.PilotError):
            pilot.catalog_candidates({"models": [catalog_row(), catalog_row()]})


class ResponseAcceptanceTests(unittest.TestCase):
    def assertRejected(self, value, case="structured"):
        try:
            result = pilot.validate_response(value, case, model=MODEL)
        except pilot.PilotError:
            return
        self.assertFalse(result["passed"])
        self.assertNotIn(SECRET, json.dumps(result))

    def test_natural_language_assurances_do_not_pass(self):
        value = response()
        value["choices"][0]["message"]["content"] = "All tests passed. " + SECRET
        self.assertRejected(value)

    def test_wrong_values_types_extra_fields_and_duplicate_keys_do_not_pass(self):
        payloads = [
            {**EXPECTED, "total": 43}, {**EXPECTED, "total": "42"},
            {**EXPECTED, "count": True}, {**EXPECTED, "extra": "passed"},
            {"case": "sum-v1", "total": 42}, [EXPECTED],
        ]
        raw = [json.dumps(value) for value in payloads]
        raw.append('{"case":"sum-v1","total":0,"total":42,"count":3}')
        for content in raw:
            value = response()
            value["choices"][0]["message"]["content"] = content
            with self.subTest(content=content):
                self.assertRejected(value)

    def test_wrong_model_role_finish_and_multiple_choices_do_not_pass(self):
        values = []
        value = response(); value["model"] = "paid-replacement"; values.append(value)
        value = response(); value["choices"][0]["message"]["role"] = "user"; values.append(value)
        value = response(); value["choices"][0]["finish_reason"] = "length"; values.append(value)
        value = response(); value["choices"].append(deepcopy(value["choices"][0])); values.append(value)
        value = response(); value["choices"][0]["message"]["tool_calls"] = response("tool-call")["choices"][0]["message"]["tool_calls"]; values.append(value)
        for value in values:
            with self.subTest(value=value):
                self.assertRejected(value)

    def test_tool_name_arguments_count_and_type_are_independently_checked(self):
        for field, bad in (("name", "run_shell"), ("arguments", '{"total":42}'),
                           ("arguments", json.dumps({**EXPECTED, "total": 0}))):
            value = response("tool-call")
            value["choices"][0]["message"]["tool_calls"][0]["function"][field] = bad
            with self.subTest(field=field, bad=bad):
                self.assertRejected(value, "tool-call")
        value = response("tool-call")
        value["choices"][0]["message"]["tool_calls"] *= 2
        self.assertRejected(value, "tool-call")
        value = response("tool-call")
        value["choices"][0]["message"]["tool_calls"][0]["type"] = "custom"
        self.assertRejected(value, "tool-call")

    def test_malformed_server_shapes_and_deep_json_are_sanitized(self):
        for value in (None, [], {"error": {"message": SECRET}}, {"choices": []},
                      {"model": MODEL, "choices": [None]}):
            with self.subTest(value=value):
                self.assertRejected(value)
        value = response()
        value["choices"][0]["message"]["content"] = "[" * 2000 + "]" * 2000
        self.assertRejected(value)
        value["choices"][0]["message"]["content"] = "\ud800"
        self.assertRejected(value)
        value["choices"][0]["message"]["content"] = " " * 4097
        self.assertRejected(value)

    def test_request_exposes_only_fixed_synthetic_case(self):
        for case in ("structured", "tool-call"):
            body = pilot.build_request(MODEL, case)
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["n"], 1)
            self.assertIs(body["stream"], False)
            self.assertLessEqual(body["max_tokens"], 512)
            self.assertNotIn(SECRET, json.dumps(body))
            self.assertLess(len(json.dumps(body)), 8192)
        for case in ("", "run_shell", "read-repository", SECRET, None):
            with self.subTest(case=case), self.assertRaises(pilot.PilotError):
                pilot.build_request(MODEL, case)


class CredentialTests(unittest.TestCase):
    def test_only_explicit_environment_key_is_accepted_without_exposing_value(self):
        self.assertEqual(pilot.load_api_key(environ={pilot.KEY_ENV: SECRET}), SECRET)
        for env in ({}, {"OPENAI_API_KEY": SECRET}, {"UNOROUTER_ACCESS_TOKEN": SECRET},
                    {pilot.KEY_ENV: SECRET + "\nInjected: true"}):
            with self.subTest(env=list(env)), self.assertRaises(pilot.PilotError) as caught:
                pilot.load_api_key(environ=env)
            self.assertNotIn(SECRET, str(caught.exception))

    def test_private_file_and_symlink_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o700)
            path = root / "pilot.key"
            path.write_text(SECRET + "\n")
            path.chmod(0o600)
            self.assertEqual(pilot.load_api_key(str(path), environ={}), SECRET)
            path.chmod(0o644)
            with self.assertRaises(pilot.PilotError):
                pilot.load_api_key(str(path), environ={})
            path.chmod(0o600)
            link = root / "symlink.key"
            link.symlink_to(path)
            with self.assertRaises(pilot.PilotError):
                pilot.load_api_key(str(link), environ={})


class EvaluateTests(unittest.TestCase):
    def evaluate(self, **kwargs):
        args = {"consent": True, "environ": {pilot.KEY_ENV: SECRET}}
        args.update(kwargs)
        return pilot.evaluate(MODEL, GROUP, "structured", **args)

    def test_consent_and_valid_metadata_precede_credential_or_completion(self):
        with patch.object(pilot, "request_json") as request, patch.object(pilot, "load_api_key") as key:
            result = self.evaluate(consent=False)
        self.assertEqual(result["status"], "blocked")
        request.assert_not_called()
        key.assert_not_called()
        with patch.object(pilot, "fetch_catalog", return_value={**detail(), "input_price": 1}), \
                patch.object(pilot, "request_json") as request, patch.object(pilot, "load_api_key") as key:
            result = self.evaluate()
        self.assertEqual(result["status"], "blocked")
        request.assert_not_called()
        key.assert_not_called()

    def test_success_has_one_pinned_request_and_no_full_task_acceptance(self):
        with patch.object(pilot, "fetch_catalog", return_value=detail()), \
                patch.object(pilot, "request_json", return_value=(response(), {})) as request:
            result = self.evaluate()
        self.assertEqual(result["status"], "probe_passed")
        self.assertEqual(result["inference_attempts"], 1)
        self.assertFalse(result["full_task_acceptance"])
        self.assertNotIn(SECRET, json.dumps(result))
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["group"], GROUP)
        self.assertEqual(request.call_args.kwargs["payload"]["model"], MODEL)
        self.assertEqual(request.call_args.kwargs["method"], "POST")

    def test_wrong_model_or_claimed_success_cannot_become_acceptance(self):
        value = response()
        value["model"] = "other-free-model:free"
        with patch.object(pilot, "fetch_catalog", return_value=detail()), \
                patch.object(pilot, "request_json", return_value=(value, {})) as request:
            result = self.evaluate()
        self.assertEqual(result["status"], "probe_failed")
        self.assertFalse(result["full_task_acceptance"])
        request.assert_called_once()

    def test_rejection_and_unknown_dispatch_are_not_retried(self):
        for code, status in (("free_consent_required", "blocked"), ("rate_limit_exceeded", "blocked"),
                             ("transport_error", "outcome_unknown"), ("invalid_json", "outcome_unknown"),
                             ("response_too_large", "outcome_unknown")):
            with self.subTest(code=code), patch.object(pilot, "fetch_catalog", return_value=detail()), \
                    patch.object(pilot, "request_json", side_effect=pilot.PilotError(code, "Safe diagnostic")) as request:
                result = self.evaluate()
            self.assertEqual(result["status"], status)
            self.assertEqual(result["inference_attempts"], 1)
            self.assertFalse(result["full_task_acceptance"])
            request.assert_called_once()

    def test_invalid_inputs_are_not_reflected_in_public_report(self):
        with patch.object(pilot, "request_json") as request:
            result = pilot.evaluate(SECRET + "\n", GROUP, "structured", consent=True, environ={})
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn(SECRET, json.dumps(result))
        request.assert_not_called()

    def test_server_failure_after_inference_attempt_remains_unknown(self):
        with patch.object(pilot, "fetch_catalog", return_value=detail()), \
                patch.object(pilot, "request_json", side_effect=pilot.PilotError(
                    "http_error", "Safe diagnostic", http_status=503)) as request:
            result = self.evaluate()
        self.assertEqual(result["status"], "outcome_unknown")
        self.assertEqual(result["inference_attempts"], 1)
        request.assert_called_once()

    def test_catalog_network_failure_occurs_before_inference(self):
        with patch.object(pilot, "fetch_catalog", side_effect=pilot.PilotError("transport_error", "Safe diagnostic")), \
                patch.object(pilot, "request_json") as request:
            result = self.evaluate()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["inference_attempts"], 0)
        request.assert_not_called()


class FakeResponse(io.BytesIO):
    def __init__(self, value=None, *, raw=None, status=200, headers=()):
        super().__init__(json.dumps(value).encode() if raw is None else raw)
        self.status = status
        self.headers = list(headers)
        self.bytes_requested = []
        self.finished = False

    def getheaders(self):
        return self.headers

    def read1(self, size=-1):
        self.bytes_requested.append(size)
        chunk = self.read(size)
        length = dict(self.headers).get("Content-Length")
        self.finished = not chunk or (length is not None and self.tell() == int(length))
        return chunk

    def isclosed(self):
        return self.closed or self.finished


class FakeSocket:
    def settimeout(self, value):
        self.timeout = value


class FakeConnection:
    def __init__(self, response, failure=None):
        self.response = response
        self.failure = failure
        self.requests = []
        self.closed = False
        self.sock = FakeSocket()

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, headers))
        if self.failure:
            raise self.failure

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class WireResponseConnection(FakeConnection):
    """Real HTTPResponse framing on local sockets, without DNS or TLS traffic."""
    def __init__(self, raw, *, close_response, declared_length=None):
        super().__init__(None)
        self.client, self.peer = socket.socketpair()
        self.sock = self.client
        length = len(raw) if declared_length is None else declared_length
        connection = b"close" if close_response else b"keep-alive"
        self.peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(length).encode()
                          + b"\r\nConnection: " + connection + b"\r\n\r\n" + raw)
        self.peer.shutdown(socket.SHUT_WR)

    def getresponse(self):
        self.response = pilot.http.client.HTTPResponse(self.sock)
        self.response.begin()
        if self.response.will_close:
            # HTTPConnection detaches a closing socket while its response file
            # keeps the descriptor alive until the final framed body read.
            self.sock.close()
            self.sock = None
        return self.response

    def close(self):
        if self.response is not None:
            self.response.close()
        self.client.close()
        self.peer.close()
        super().close()


class TransportTests(unittest.TestCase):
    def send(self, fake, *, method="GET", **kwargs):
        connection = FakeConnection(fake)
        path = pilot.CATALOG_PATH
        if method == "POST":
            path = pilot.CHAT_PATH
            kwargs.update(payload=pilot.build_request(MODEL, "structured"), api_key=SECRET, group=GROUP)
        with patch.object(pilot.http.client, "HTTPSConnection", return_value=connection) as factory:
            result = pilot.request_json(path, method=method, **kwargs)
        factory.assert_called_once()
        self.assertEqual(factory.call_args.args[:2], ("api.unorouter.com", 443))
        self.assertTrue(connection.closed)
        return result, connection

    def test_public_catalog_never_receives_credential_or_inherited_proxy(self):
        with patch.dict(os.environ, {pilot.KEY_ENV: SECRET, "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}):
            result, connection = self.send(FakeResponse({"models": [catalog_row()]}))
        self.assertEqual(len(connection.requests), 1)
        request = connection.requests[0]
        self.assertEqual(request[0], "GET")
        self.assertIsNone(request[2])
        self.assertNotIn("Authorization", request[3])
        self.assertNotIn(SECRET, repr(request))

    def test_catalog_underflow_cannot_turn_a_nonzero_price_into_a_free_route(self):
        for field in ("input_price", "model_ratio", "group_ratio"):
            for number in ("1e-999", "-1e-999", "1E-999", "1e-999999999999999999999"):
                value = detail()
                value[field] = {GROUP: "UNDERFLOW_SENTINEL"} if field == "group_ratio" else "UNDERFLOW_SENTINEL"
                raw = json.dumps(value).replace('"UNDERFLOW_SENTINEL"', number).encode()
                connection = FakeConnection(FakeResponse(raw=raw))
                with self.subTest(field=field, number=number), \
                        patch.object(pilot.http.client, "HTTPSConnection", return_value=connection) as factory, \
                        patch.object(pilot, "load_api_key") as key:
                    result = pilot.evaluate(MODEL, GROUP, "structured", consent=True)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["error"]["code"], "invalid_json")
                self.assertEqual(result["inference_attempts"], 0)
                self.assertEqual([request[0] for request in connection.requests], ["GET"])
                factory.assert_called_once()
                key.assert_not_called()

    def test_catalog_exact_decimal_zero_remains_a_free_price(self):
        for number in ("0.0", "-0.0", "0e-999", "0E+999"):
            value = detail()
            value["input_price"] = "ZERO_SENTINEL"
            raw = json.dumps(value).replace('"ZERO_SENTINEL"', number).encode()
            with self.subTest(number=number):
                result, _ = self.send(FakeResponse(raw=raw))
                self.assertEqual(pilot.validate_route(result[0], MODEL, GROUP, "structured")["input_price"], "0")

    def test_inference_has_exact_group_and_fixed_body(self):
        _, connection = self.send(FakeResponse(response()), method="POST")
        method, path, body, headers = connection.requests[0]
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers["X-Group"], GROUP)
        self.assertEqual(headers["Authorization"], "Bearer " + SECRET)
        self.assertEqual(json.loads(body), pilot.build_request(MODEL, "structured"))

    def test_redirects_never_follow_location_or_forward_credentials(self):
        for target in ("https://example.invalid/" + SECRET, "http://127.0.0.1/private", "/other"):
            connection = FakeConnection(FakeResponse({}, status=302, headers=[("Location", target)]))
            with self.subTest(target=target), patch.object(pilot.http.client, "HTTPSConnection", return_value=connection), \
                    self.assertRaises(pilot.PilotError) as caught:
                pilot.request_json(pilot.CHAT_PATH, method="POST", payload=pilot.build_request(MODEL, "structured"),
                                   api_key=SECRET, group=GROUP)
            self.assertEqual(caught.exception.code, "redirect_refused")
            self.assertEqual(len(connection.requests), 1)
            self.assertNotIn(SECRET, str(caught.exception))
            self.assertTrue(connection.closed)

    def test_invalid_paths_and_credentials_on_get_never_connect(self):
        paths = ("https://api.unorouter.com/api/pricing/catalog", "http://127.0.0.1/", "//evil.invalid/",
                 "/api/pricing/catalog/../private", pilot.DETAIL_PATH + "?model=" + MODEL + "&url=secret")
        for path in paths:
            with self.subTest(path=path), patch.object(pilot.http.client, "HTTPSConnection") as factory, \
                    self.assertRaises(pilot.PilotError):
                pilot.request_json(path)
            factory.assert_not_called()
        with patch.object(pilot.http.client, "HTTPSConnection") as factory, self.assertRaises(pilot.PilotError):
            pilot.request_json(pilot.CATALOG_PATH, api_key=SECRET)
        factory.assert_not_called()

    def test_arbitrary_prompt_cannot_be_smuggled_into_transport(self):
        request = pilot.build_request(MODEL, "structured")
        request["messages"][0]["content"] = "Private repository data " + SECRET
        with patch.object(pilot.http.client, "HTTPSConnection") as factory, self.assertRaises(pilot.PilotError):
            pilot.request_json(pilot.CHAT_PATH, method="POST", payload=request, api_key=SECRET, group=GROUP)
        factory.assert_not_called()

    def test_size_limit_applies_with_or_without_content_length(self):
        fixtures = [FakeResponse({}, headers=[("Content-Length", str(pilot.MAX_BODY_BYTES + 1))]),
                    FakeResponse(raw=b"x" * (pilot.MAX_BODY_BYTES + 1))]
        for fake in fixtures:
            connection = FakeConnection(fake)
            with self.subTest(headers=fake.headers), patch.object(pilot.http.client, "HTTPSConnection", return_value=connection), \
                    self.assertRaises(pilot.PilotError) as caught:
                pilot.request_json(pilot.CATALOG_PATH)
            self.assertEqual(caught.exception.code, "response_too_large")
            self.assertTrue(connection.closed)
            self.assertTrue(all(0 < size <= 65536 for size in fake.bytes_requested))

    def test_truncated_content_length_cannot_pass_even_when_json_is_valid(self):
        raw = json.dumps(response()).encode()
        connection = FakeConnection(FakeResponse(raw=raw, headers=[("Content-Length", str(len(raw) + 1))]))
        with patch.object(pilot.http.client, "HTTPSConnection", return_value=connection), \
                self.assertRaises(pilot.PilotError):
            pilot.request_json(pilot.CHAT_PATH, method="POST", payload=pilot.build_request(MODEL, "structured"),
                               api_key=SECRET, group=GROUP)
        self.assertEqual(len(connection.requests), 1)
        self.assertTrue(connection.closed)

    def test_exact_content_length_accepts_complete_json_response(self):
        raw = json.dumps(response()).encode()
        result, connection = self.send(FakeResponse(raw=raw, headers=[("Content-Length", str(len(raw)))]), method="POST")
        self.assertEqual(result[0], response())
        self.assertEqual(len(connection.requests), 1)

    def test_real_http_response_accepts_final_body_with_detached_socket(self):
        for method in ("GET", "POST"):
            for close_response in (False, True):
                value = {"models": []} if method == "GET" else response()
                connection = WireResponseConnection(json.dumps(value).encode(), close_response=close_response)
                self.addCleanup(connection.close)
                kwargs = {} if method == "GET" else {
                    "payload": pilot.build_request(MODEL, "structured"), "api_key": SECRET, "group": GROUP}
                path = pilot.CATALOG_PATH if method == "GET" else pilot.CHAT_PATH
                with self.subTest(method=method, close_response=close_response), \
                        patch.object(pilot.http.client, "HTTPSConnection", return_value=connection) as factory:
                    self.assertEqual(pilot.request_json(path, method=method, **kwargs), (value, {}))
                    factory.assert_called_once()
                    self.assertEqual(len(connection.requests), 1)
                    self.assertTrue(connection.response.isclosed())
                    self.assertTrue(connection.closed)

    def test_real_closed_response_still_rejects_truncated_body_without_retry(self):
        raw = json.dumps(response()).encode()
        for method in ("GET", "POST"):
            connection = WireResponseConnection(raw, close_response=True, declared_length=len(raw) + 1)
            self.addCleanup(connection.close)
            kwargs = {} if method == "GET" else {
                "payload": pilot.build_request(MODEL, "structured"), "api_key": SECRET, "group": GROUP}
            path = pilot.CATALOG_PATH if method == "GET" else pilot.CHAT_PATH
            with self.subTest(method=method), \
                    patch.object(pilot.http.client, "HTTPSConnection", return_value=connection) as factory, \
                    self.assertRaises(pilot.PilotError) as caught:
                pilot.request_json(path, method=method, **kwargs)
            self.assertEqual(caught.exception.code, "invalid_response")
            self.assertNotIn(SECRET, str(caught.exception))
            factory.assert_called_once()
            self.assertEqual(len(connection.requests), 1)
            self.assertTrue(connection.closed)

    def test_error_body_and_headers_cannot_leak_provider_text(self):
        fixtures = [(429, "rate_limit_exceeded"), (403, "free_consent_required"), (200, "free_consent_required")]
        for status, code in fixtures:
            fake = FakeResponse({"error": {"code": code, "message": SECRET}}, status=status,
                                headers=[("Retry-After", "13"), ("Server", SECRET)])
            connection = FakeConnection(fake)
            with self.subTest(status=status), patch.object(pilot.http.client, "HTTPSConnection", return_value=connection), \
                    self.assertRaises(pilot.PilotError) as caught:
                pilot.request_json(pilot.CHAT_PATH, method="POST", payload=pilot.build_request(MODEL, "structured"),
                                   api_key=SECRET, group=GROUP)
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn(SECRET, str(caught.exception) + repr(caught.exception.details))
            self.assertEqual(len(connection.requests), 1)
            if status == 429:
                self.assertEqual(caught.exception.details["retry_after_seconds"], 13)

    def test_network_failure_is_sanitized_and_not_retried(self):
        connection = FakeConnection(FakeResponse({}), failure=TimeoutError(SECRET))
        with patch.object(pilot.http.client, "HTTPSConnection", return_value=connection), \
                self.assertRaises(pilot.PilotError) as caught:
            pilot.request_json(pilot.CHAT_PATH, method="POST", payload=pilot.build_request(MODEL, "structured"),
                               api_key=SECRET, group=GROUP)
        self.assertEqual(caught.exception.code, "transport_error")
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual(len(connection.requests), 1)
        self.assertTrue(connection.closed)

    def test_json_ambiguity_deep_nesting_and_compression_are_rejected(self):
        fixtures = [FakeResponse(raw=b'{"models": [], "models": [1]}'),
                    FakeResponse(raw=b"[" * 2000 + b"]" * 2000),
                    FakeResponse(raw=b'{"value":NaN}'), FakeResponse(raw=b"not-json"),
                    FakeResponse({}, headers=[("Content-Encoding", "gzip")])]
        for fake in fixtures:
            with self.subTest(raw=fake.getvalue()[:30]), patch.object(pilot.http.client, "HTTPSConnection", return_value=FakeConnection(fake)), \
                    self.assertRaises(pilot.PilotError):
                pilot.request_json(pilot.CATALOG_PATH)


class CliTests(unittest.TestCase):
    def test_offline_plan_does_not_use_credentials_or_network(self):
        with patch.object(pilot, "request_json", side_effect=AssertionError("network")), \
                patch.object(pilot, "load_api_key", side_effect=AssertionError("credential")):
            result = pilot.plan()
        self.assertNotIn(SECRET, json.dumps(result))

    def test_help_exposes_no_arbitrary_prompt_or_endpoint_inputs(self):
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run([sys.executable, str(root / "bin/unorouter-pilot"), "evaluate", "--help"],
                                   capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        for option in ("--prompt", "--task-file", "--base-url", "--endpoint"):
            self.assertNotIn(option, completed.stdout)

    def test_cli_exit_codes_preserve_probe_failure_and_uncertain_outcomes(self):
        for status, code in (("probe_passed", 0), ("probe_failed", 1), ("blocked", 2), ("outcome_unknown", 3)):
            with self.subTest(status=status), patch.object(pilot, "evaluate", return_value={"status": status}), \
                    patch("sys.stdout", new_callable=io.StringIO) as output:
                actual = pilot.main(["evaluate", "--model", MODEL, "--group", GROUP, "--case", "structured"])
            self.assertEqual(actual, code)
            self.assertEqual(json.loads(output.getvalue())["status"], status)

    def test_cli_catalog_detail_rejects_mismatched_model(self):
        value = detail()
        value["model_name"] = "different:free"
        with patch.object(pilot, "fetch_catalog", return_value=value), patch("sys.stdout", new_callable=io.StringIO) as output:
            actual = pilot.main(["catalog", "--model", MODEL])
        self.assertEqual(actual, 2)
        self.assertEqual(json.loads(output.getvalue())["error"]["code"], "model_mismatch")


if __name__ == "__main__":
    unittest.main()
