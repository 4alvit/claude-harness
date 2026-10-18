"""Authenticated transport fixtures use local byte streams, never service accounts."""
import http.client
import io
from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integrations import common


class ServiceTransportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(common.socket, 'getaddrinfo', return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]))
        self.connection = mock.Mock()
        self.enterContext(mock.patch.object(common, 'PinnedHTTPSConnection', return_value=self.connection))
        self.cfg = {'base_url': 'https://fixture.example', 'auth_type': 'none'}

    def response(self, headers, body):
        peer = mock.Mock()
        peer.makefile.return_value = io.BytesIO(b'HTTP/1.1 200 OK\r\n' + headers + b'\r\n' + body)
        response = http.client.HTTPResponse(peer)
        response.begin()
        self.addCleanup(response.close)
        self.connection.getresponse.return_value = response
        return response

    def test_declared_body_must_be_complete_even_if_prefix_is_valid_json(self):
        for method in ('GET', 'POST', 'PUT'):
            with self.subTest(method=method):
                self.response(b'Content-Length: 99\r\n', b'{"ok":true}')
                self.connection.reset_mock()
                with self.assertRaises(common.IntegrationError) as caught:
                    common.request_json(self.cfg, method=method, path='/status')
                self.assertEqual(caught.exception.code, 'INVALID_RESPONSE')
                self.assertEqual(caught.exception.details['retrySafe'], method == 'GET')
                self.connection.request.assert_called_once()
                self.connection.close.assert_called_once()

    def test_complete_length_chunked_and_eof_delimited_responses_are_accepted(self):
        body = b'{"ok":true}'
        for headers, wire_body in (
            (b'Content-Length: 11\r\n', body),
            (b'Transfer-Encoding: chunked\r\n', b'b\r\n' + body + b'\r\n0\r\n\r\n'),
            (b'Connection: close\r\n', body),
        ):
            with self.subTest(headers=headers):
                self.response(headers, wire_body)
                self.assertEqual(common.request_json(self.cfg, path='/status'), {'ok': True})

    def test_chunked_body_without_terminator_is_not_a_successful_write(self):
        self.response(b'Transfer-Encoding: chunked\r\n', b'b\r\n{"ok":true}\r\n')
        with self.assertRaises(common.IntegrationError) as caught:
            common.request_json(self.cfg, method='POST', path='/status')
        self.assertEqual(caught.exception.code, 'NETWORK_ERROR')
        self.assertFalse(caught.exception.details['retrySafe'])
        self.connection.request.assert_called_once()
        self.connection.close.assert_called_once()

    def test_declared_oversized_body_is_rejected_before_reading(self):
        response = self.response(b'Content-Length: 2097153\r\n', b'')
        with mock.patch.object(response, 'read1', side_effect=AssertionError('Oversized body was read')):
            with self.assertRaises(common.IntegrationError) as caught:
                common.request_json(self.cfg, path='/status')
        self.assertEqual(caught.exception.code, 'RESPONSE_TOO_LARGE')
        self.connection.close.assert_called_once()
        self.assertTrue(response.isclosed())

    def test_connection_close_response_keeps_its_budget_and_is_closed(self):
        response = self.response(b'Connection: close\r\nContent-Length: 11\r\n', b'{"ok":true}')
        active_socket = self.connection.sock

        def detached_response():
            self.connection.sock = None
            return response

        self.connection.getresponse.side_effect = detached_response
        self.assertEqual(common.request_json(self.cfg, path='/status'), {'ok': True})
        active_socket.settimeout.assert_called()
        self.assertTrue(response.isclosed())

    def test_socket_timeouts_preserve_timeout_classification_and_retry_safety(self):
        for method in ('GET', 'POST', 'PUT'):
            for phase in ('request', 'getresponse', 'read1'):
                with self.subTest(method=method, phase=phase):
                    self.connection.reset_mock(side_effect=True)
                    response = self.response(b'Content-Length: 11\r\n', b'{"ok":true}')
                    target = response if phase == 'read1' else self.connection
                    with mock.patch.object(target, phase, side_effect=TimeoutError('private peer detail')):
                        with self.assertRaises(common.IntegrationError) as caught:
                            common.request_json(self.cfg, method=method, path='/status')
                    self.assertEqual(caught.exception.code, 'NETWORK_TIMEOUT')
                    self.assertEqual(caught.exception.details['retrySafe'], method == 'GET')
                    self.assertNotIn('private peer detail', str(caught.exception))
                    self.connection.close.assert_called_once()
                    if phase == 'read1':
                        self.assertTrue(response.isclosed())

    def test_dribbling_body_cannot_hold_one_bulk_read_past_the_body_deadline(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        body = b'{"ok":' + b' ' * 200 + b'true}'
        writer.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n')
        response = http.client.HTTPResponse(reader)
        response.begin()
        self.addCleanup(response.close)
        self.connection.sock = reader
        self.connection.getresponse.return_value = response
        stopped = threading.Event()

        def drip():
            try:
                for byte in body:
                    if stopped.wait(.01):
                        break
                    writer.sendall(bytes((byte,)))
            except OSError:
                pass
            finally:
                writer.shutdown(socket.SHUT_WR)

        thread = threading.Thread(target=drip, daemon=True)
        thread.start()
        original_clock = time.monotonic
        started = original_clock()
        try:
            # Speed up only the 30-second body budget. Real sockets retain their
            # ordinary per-read timeout; continuous bytes must not restart it.
            with mock.patch.object(common.time, 'monotonic', side_effect=lambda: original_clock() * 100):
                with self.assertRaises(common.IntegrationError) as caught:
                    common.request_json(self.cfg, path='/status')
            self.assertEqual(caught.exception.code, 'NETWORK_TIMEOUT')
            self.assertLess(original_clock() - started, 1.25)
            self.connection.close.assert_called_once()
        finally:
            stopped.set()
            thread.join(2)
            self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main()
