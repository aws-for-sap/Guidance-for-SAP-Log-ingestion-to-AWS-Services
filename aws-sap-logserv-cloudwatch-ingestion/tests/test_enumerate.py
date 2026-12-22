# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Retry-key handling in enumerate_s3_objects."""

import time
import unittest
from datetime import datetime, timezone

from botocore.exceptions import ConnectTimeoutError, ReadTimeoutError

from tests._helpers import client_error, empty_listing_s3
from connector.enumerate import enumerate_s3_objects

START = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
END = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
RETRY_KEY = "logserv/hana/tracelogs/2026/12/20/retry.json"


def _cursor():
    return {"failed_keys": [{"key": RETRY_KEY, "fail_count": 1,
                             "last_modified": "2026-12-20 10:00:00+00:00"}]}


def _run(s3):
    return enumerate_s3_objects(s3, "example-bucket", "logserv", START, END,
                                None, time.monotonic(), cursor=_cursor())


class RetryKeyTests(unittest.TestCase):
    def test_existing_retry_key_is_returned_for_processing(self):
        s3 = empty_listing_s3()
        s3.head_object.return_value = {"LastModified": START, "ContentLength": 10}
        results, total, missing = _run(s3)
        self.assertEqual([r[0] for r in results], [RETRY_KEY])
        self.assertEqual(total, 10)
        self.assertEqual(missing, [])

    def test_missing_object_is_dropped(self):
        for code in ("NoSuchKey", "404", "NotFound"):
            with self.subTest(code=code):
                s3 = empty_listing_s3()
                s3.head_object.side_effect = client_error(code)
                results, _total, missing = _run(s3)
                self.assertEqual(results, [])
                self.assertEqual(missing, [RETRY_KEY])

    def test_transient_errors_keep_the_key(self):
        for code in ("SlowDown", "Throttling", "ServiceUnavailable",
                     "InternalError", "503", "500", "RequestTimeout", "403"):
            with self.subTest(code=code):
                s3 = empty_listing_s3()
                s3.head_object.side_effect = client_error(code)
                results, _total, missing = _run(s3)
                self.assertEqual(results, [])
                self.assertEqual(missing, [], "key must stay in the cursor")

    def test_network_timeouts_keep_the_key(self):
        errors = (
            ReadTimeoutError(endpoint_url="https://s3.example.internal"),
            ConnectTimeoutError(endpoint_url="https://s3.example.internal"),
        )
        for err in errors:
            with self.subTest(error=type(err).__name__):
                s3 = empty_listing_s3()
                s3.head_object.side_effect = err
                _results, _total, missing = _run(s3)
                self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
