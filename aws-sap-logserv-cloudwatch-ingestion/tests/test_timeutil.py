# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Datetime parsing for --start-datetime and --end-datetime."""

import unittest
from datetime import datetime, timezone

from tests import _helpers  # noqa: F401  (sets sys.path)
from connector.timeutil import parse_utc_datetime


class ParseUtcDatetimeTests(unittest.TestCase):
    def test_naive_value_is_read_as_utc(self):
        self.assertEqual(parse_utc_datetime("2026-12-21T10:00"),
                         datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc))

    def test_positive_offset_is_converted(self):
        self.assertEqual(parse_utc_datetime("2026-12-21T10:00+02:00"),
                         datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc))

    def test_negative_offset_is_converted_across_midnight(self):
        self.assertEqual(parse_utc_datetime("2026-12-21T22:30-05:00"),
                         datetime(2026, 12, 22, 3, 30, tzinfo=timezone.utc))

    def test_z_suffix_and_utc_offset(self):
        expected = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(parse_utc_datetime("2026-12-21T10:00+00:00"), expected)
        self.assertEqual(parse_utc_datetime("2026-12-21T10:00Z"), expected)

    def test_result_is_always_utc(self):
        dt = parse_utc_datetime("2026-12-21T10:00+05:30")
        self.assertEqual(dt.utcoffset().total_seconds(), 0)

    def test_invalid_text_raises_value_error(self):
        with self.assertRaises(ValueError):
            parse_utc_datetime("yesterday")


if __name__ == "__main__":
    unittest.main()
