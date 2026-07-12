import os
import socket
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import officecli  # noqa: E402


class FakeSocket:
    def __init__(self, mode):
        self.mode = mode
        self.writes = 0
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)

    def connect(self, _path):
        if self.mode == "connect-error":
            raise FileNotFoundError("missing pipe")

    def sendall(self, _line):
        self.writes += 1
        if self.mode == "write-error":
            raise BrokenPipeError("broken during write")

    def recv(self, _size):
        if self.mode == "success":
            self.mode = "done"
            return b'{"ExitCode":0,"Stdout":"ok","Stderr":""}\n'
        if self.mode == "malformed":
            self.mode = "done"
            return b"not-json\n"
        if self.mode == "timeout":
            raise socket.timeout("timed out")
        if self.mode == "read-error":
            raise ConnectionResetError("reset after write")
        return b""

    def close(self):
        pass


class TransportTests(unittest.TestCase):
    def rpc_with(self, mode, **kwargs):
        fake = FakeSocket(mode)
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            result = officecli._rpc("fake-pipe", {"Command": "test"}, **kwargs)
        return result, fake

    def test_success(self):
        result, fake = self.rpc_with("success", response_timeout=0.5)
        self.assertEqual(result["Stdout"], "ok")
        self.assertEqual(fake.writes, 1)
        self.assertEqual(fake.timeouts, [30.0, 0.5])

    def test_empty_response_is_uncertain_and_not_retried(self):
        fake = FakeSocket("empty")
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "add"}, response_timeout=0.5)
        self.assertTrue(raised.exception.request_sent)
        self.assertEqual(fake.writes, 1)

    def test_write_failure_is_uncertain_and_not_retried(self):
        fake = FakeSocket("write-error")
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "move"}, response_timeout=0.5)
        self.assertTrue(raised.exception.request_sent)
        self.assertEqual(fake.writes, 1)

    def test_read_failure_is_uncertain_and_not_retried(self):
        fake = FakeSocket("read-error")
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "remove"}, response_timeout=0.5)
        self.assertTrue(raised.exception.request_sent)
        self.assertEqual(fake.writes, 1)

    def test_response_timeout_is_uncertain(self):
        fake = FakeSocket("timeout")
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "set"}, response_timeout=0.05)
        self.assertTrue(raised.exception.request_sent)
        self.assertIn("response timed out", str(raised.exception))
        self.assertEqual(fake.writes, 1)

    def test_malformed_response_is_uncertain(self):
        fake = FakeSocket("malformed")
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "remove"}, response_timeout=0.5)
        self.assertTrue(raised.exception.request_sent)
        self.assertIn("malformed JSON", str(raised.exception))

    def test_connect_failure_is_safe_to_retry(self):
        fake = FakeSocket("connect-error")
        with mock.patch.object(officecli.socket, "socket", return_value=fake):
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "get"}, max_retries=0,
                               response_timeout=0.05)
        self.assertFalse(raised.exception.request_sent)
        self.assertEqual(fake.writes, 0)

    def test_invalid_timeout_fails_before_socket_creation(self):
        with mock.patch.object(officecli.socket, "socket") as socket_factory:
            with self.assertRaises(officecli.OfficeCliError) as raised:
                officecli._rpc("fake-pipe", {"Command": "get"}, response_timeout=0)
        self.assertFalse(raised.exception.request_sent)
        socket_factory.assert_not_called()


class PublicErrorTests(unittest.TestCase):
    def test_request_sent_defaults_false(self):
        self.assertFalse(officecli.OfficeCliError(-1, "test").request_sent)


if __name__ == "__main__":
    unittest.main()
