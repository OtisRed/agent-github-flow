import hashlib
import hmac
import json
import socket
from time import monotonic
import unittest
from unittest.mock import MagicMock, Mock, patch

from agf.controller.intake import receive
from agf.controller.postgres import PostgresState, _wait_for_queue_result


ENVIRONMENT = {
    "PGHOST": "mws03.mikr.us",
    "PGPORT": "5432",
    "PGDATABASE": "agf_queue_test_123",
    "PGUSER": "agf_fixture",
    "PGPASSWORD": "fixture",
    "PGSSLROOTCERT": "/fixture/ca.pem",
    "PGSSLMODE": "verify-full",
}


class DriverError(Exception):
    pass


class RuntimeQueueTests(unittest.TestCase):
    def setUp(self):
        self.driver = Mock(Error=DriverError)
        self.store = PostgresState(ENVIRONMENT)
        with patch("agf.controller.postgres._queue_driver", return_value=(self.driver.connect, DriverError)):
            self.store.enable_runtime_queue()
        self.addCleanup(self.store.close_runtime_queue)

    def connection(self, result):
        session = MagicMock(closed=False)
        cursor = session.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (result,)
        return session, cursor

    def test_reuses_separate_writer_and_reader_with_bound_parameters(self):
        writer, write_cursor = self.connection("")
        reader, read_cursor = self.connection('{"generation": 2}')
        self.driver.connect.side_effect = [writer, reader]

        self.store.enqueue(20, 7)
        self.assertEqual(self.store.get(20, 7), {"generation": 2})
        self.store.enqueue(20, 8)
        self.assertEqual(self.store.get(20, 8), {"generation": 2})

        self.assertEqual(self.driver.connect.call_count, 2)
        options = self.driver.connect.call_args.kwargs
        self.assertTrue(options["autocommit"])
        self.assertEqual(options["sslmode"], "verify-full")
        self.assertEqual(write_cursor.execute.call_args.args[1], {"repo": 20, "number": 8})
        self.assertIn("%(repo)s", read_cursor.execute.call_args.args[0])

    def test_lost_write_response_is_not_replayed_and_next_delivery_reconnects(self):
        lost, lost_cursor = self.connection("")
        healthy, healthy_cursor = self.connection("")
        self.driver.connect.side_effect = [lost, healthy]
        committed = []

        def lost_after_commit(sql, parameters):
            committed.append(parameters["number"])
            raise DriverError("synthetic lost response")

        lost_cursor.execute.side_effect = lost_after_commit
        secret = b"synthetic-webhook-test-key-00000"

        def deliver(number):
            body = json.dumps({"action": "opened", "installation": {"id": 100},
                               "repository": {"id": 20}, "issue": {"number": number}}).encode()
            signature = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
            return receive(self.store, secret, frozenset({(100, 20)}), "issues", signature, body)

        self.assertEqual(deliver(7), "storage_unavailable")
        self.assertEqual(committed, [7])
        self.assertEqual(self.driver.connect.call_count, 1)
        lost.close.assert_called_once()
        self.assertEqual(deliver(8), "accepted")
        self.assertEqual(self.driver.connect.call_count, 2)
        self.assertEqual(healthy_cursor.execute.call_args.args[1]["number"], 8)

    def test_expired_deadline_does_not_start_the_query(self):
        def query():
            self.fail("started an expired queue query")
            yield 1

        with self.assertRaises(TimeoutError):
            _wait_for_queue_result(query(), -1, monotonic() - 1)

    def test_silent_live_socket_hits_client_deadline(self):
        finalized = []

        def wait_for_readable():
            try:
                yield 1
            finally:
                finalized.append(True)

        left, right = socket.socketpair()
        with left, right:
            with self.assertRaises(TimeoutError):
                _wait_for_queue_result(wait_for_readable(), left, monotonic() + 0.02)

        self.assertEqual(finalized, [True])

    def test_lost_reader_reconnect_keeps_writer(self):
        writer, _ = self.connection("")
        lost, lost_cursor = self.connection("")
        recovered, _ = self.connection("[0, 0, 0]")
        self.driver.connect.side_effect = [writer, lost, recovered]
        lost_cursor.execute.side_effect = DriverError("synthetic disconnected reader")

        self.store.enqueue(20, 7)
        with self.assertRaisesRegex(OSError, "queue query failed"):
            self.store.queue_stats()
        self.assertEqual(self.store.queue_stats(), (0, 0, 0))
        self.store.enqueue(20, 8)
        self.assertEqual(self.driver.connect.call_count, 3)
        lost.close.assert_called_once()
        writer.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
