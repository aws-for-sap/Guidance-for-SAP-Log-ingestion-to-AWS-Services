# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Lock acquisition, including corrupt lock files."""

import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests._helpers import client_error
from connector import lock


def _iso(delta_seconds):
    dt = datetime.now(timezone.utc) - timedelta(seconds=delta_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _s3_with_existing_lock(body_bytes):
    """Mock S3: the first conditional put fails, the lock holds body_bytes."""
    s3 = mock.MagicMock()
    s3.put_object.side_effect = [client_error("PreconditionFailed", "PutObject"),
                                 {"ETag": '"new-etag"'}]
    s3.get_object.return_value = {"Body": io.BytesIO(body_bytes), "ETag": '"old-etag"'}
    return s3


def _acquire(s3):
    return lock.acquire(s3, "example-ws", "ws-prefix", "src1", "owner-1", "cli",
                        stale_ttl_seconds=1200)


class CorruptLockTests(unittest.TestCase):
    def _assert_taken_over(self, body_bytes):
        s3 = _s3_with_existing_lock(body_bytes)
        handle = _acquire(s3)
        self.assertIsNotNone(handle)
        self.assertEqual(handle.etag, '"new-etag"')
        s3.delete_object.assert_called_once()
        self.assertEqual(s3.delete_object.call_args.kwargs["IfMatch"], '"old-etag"')

    def test_not_json(self):
        self._assert_taken_over(b"this is not json")

    def test_empty_body(self):
        self._assert_taken_over(b"")

    def test_not_utf8(self):
        self._assert_taken_over(b"\xff\xfe\x00bad")

    def test_json_but_not_an_object(self):
        self._assert_taken_over(b"[1, 2, 3]")

    def test_invalid_timestamp(self):
        self._assert_taken_over(json.dumps({"owner_id": "x", "heartbeat_at": "not-a-date"}).encode())

    def test_timestamp_not_a_string(self):
        self._assert_taken_over(json.dumps({"owner_id": "x", "heartbeat_at": 12345}).encode())

    def test_no_timestamp(self):
        self._assert_taken_over(json.dumps({"owner_id": "x"}).encode())


class NormalLockTests(unittest.TestCase):
    def test_fresh_lock_is_respected(self):
        body = json.dumps({"owner_id": "other", "heartbeat_at": _iso(10)}).encode()
        s3 = _s3_with_existing_lock(body)
        self.assertIsNone(_acquire(s3))
        s3.delete_object.assert_not_called()

    def test_stale_lock_is_taken_over(self):
        body = json.dumps({"owner_id": "other", "heartbeat_at": _iso(5000)}).encode()
        s3 = _s3_with_existing_lock(body)
        self.assertIsNotNone(_acquire(s3))
        s3.delete_object.assert_called_once()

    def test_free_lock_is_acquired(self):
        s3 = mock.MagicMock()
        s3.put_object.return_value = {"ETag": '"e1"'}
        handle = _acquire(s3)
        self.assertEqual(handle.etag, '"e1"')
        s3.get_object.assert_not_called()

    def test_unreadable_lock_is_still_treated_as_held(self):
        s3 = mock.MagicMock()
        s3.put_object.side_effect = client_error("PreconditionFailed", "PutObject")
        s3.get_object.side_effect = client_error("AccessDenied", "GetObject")
        self.assertIsNone(_acquire(s3))


if __name__ == "__main__":
    unittest.main()
