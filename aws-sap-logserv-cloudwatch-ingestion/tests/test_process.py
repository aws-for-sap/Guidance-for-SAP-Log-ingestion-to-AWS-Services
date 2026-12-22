# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""process_file: odd JSON lines, gzip keys and AWS service logs."""

import gzip
import json
import time
import unittest
from collections import defaultdict

from tests._helpers import fake_s3_with_object, RULES_FILE
from connector import process
from connector.routing import load_rules, clear_unmapped_groups

NOW_MS = int(time.time() * 1000)
NOW_S = NOW_MS / 1000
NDJSON_KEY = "logserv/hana/tracelogs/2026/12/21/example.json"


def _record(**overrides):
    rec = {"_time": NOW_S, "_raw": "line one", "host": "vhost1",
           "source": "/usr/sap/S4H/HDB00/vhost1/trace/example.trc",
           "clz_dir": "hana", "clz_subdir": "tracelogs", "clzfilename": "example.trc"}
    rec.update(overrides)
    return rec


def _ndjson(*lines):
    return ("\n".join(lines) + "\n").encode("utf-8")


def _counters():
    return defaultdict(int)


def _process(key, data):
    clear_unmapped_groups()
    rules = load_rules(RULES_FILE)
    counters, samples = _counters(), defaultdict(list)
    s3 = fake_s3_with_object(data)
    events, consumed = process.process_file(
        s3, "example-bucket", key, None, NOW_MS, rules, counters, samples)
    return events, consumed, counters


class OddJsonTests(unittest.TestCase):
    def test_valid_line_is_accepted(self):
        events, consumed, c = _process(NDJSON_KEY, _ndjson(json.dumps(_record())))
        self.assertEqual((consumed, c["accepted"], c["malformed"]), (1, 1, 0))
        self.assertEqual(len(events), 1)
        (log_group, log_stream), = events.keys()
        self.assertTrue(log_group.startswith("/sap-logserv/s4h/hana/"), log_group)
        self.assertEqual(log_stream, "vhost1")

    def test_non_object_json_lines_are_malformed(self):
        data = _ndjson("[1, 2]", "42", '"text"', "null", "true",
                       json.dumps(_record()))
        _events, consumed, c = _process(NDJSON_KEY, data)
        self.assertEqual(consumed, 6)
        self.assertEqual(c["malformed"], 5)
        self.assertEqual(c["accepted"], 1)

    def test_raw_that_is_not_a_string_is_malformed(self):
        data = _ndjson(json.dumps(_record(_raw=123)),
                       json.dumps(_record(_raw=None)),
                       json.dumps(_record(_raw=["a"])),
                       json.dumps(_record(_raw={"a": 1})),
                       json.dumps(_record()))
        _events, _consumed, c = _process(NDJSON_KEY, data)
        self.assertEqual(c["malformed"], 4)
        self.assertEqual(c["accepted"], 1)

    def test_broken_and_incomplete_lines_are_still_malformed(self):
        rec = _record()
        del rec["host"]
        data = _ndjson("{not json", json.dumps(rec), json.dumps(_record()))
        _events, _consumed, c = _process(NDJSON_KEY, data)
        self.assertEqual(c["malformed"], 2)
        self.assertEqual(c["accepted"], 1)

    def test_invalid_time_is_malformed(self):
        _events, _consumed, c = _process(NDJSON_KEY, _ndjson(json.dumps(_record(_time="abc"))))
        self.assertEqual(c["malformed"], 1)


class GzipTests(unittest.TestCase):
    def test_json_gz_key_is_read_like_json(self):
        data = gzip.compress(_ndjson(json.dumps(_record()), json.dumps(_record(_raw="two"))))
        events, consumed, c = _process(NDJSON_KEY + ".gz", data)
        self.assertEqual((consumed, c["accepted"], c["malformed"]), (2, 2, 0))
        self.assertEqual(sum(len(v) for v in events.values()), 2)

    def test_gz_and_plain_give_the_same_events(self):
        plain = _ndjson(json.dumps(_record()), json.dumps(_record(_raw="two")))
        plain_events, _c1, _ = _process(NDJSON_KEY, plain)
        gz_events, _c2, _ = _process(NDJSON_KEY + ".gz", gzip.compress(plain))
        self.assertEqual(plain_events, gz_events)

    def test_odd_lines_inside_gzip_are_malformed_not_fatal(self):
        data = gzip.compress(_ndjson("[1]", json.dumps(_record(_raw=5)), json.dumps(_record())))
        _events, _consumed, c = _process(NDJSON_KEY + ".gz", data)
        self.assertEqual((c["malformed"], c["accepted"]), (2, 1))

    def test_awslog_gz_uses_the_awslog_parser(self):
        key = ("logserv/AWSLogs/111122223333/vpcflowlogs/us-east-1/2026/12/21/"
               "111122223333_vpcflowlogs_us-east-1_fl-0abc_20261221T1000Z_abcd.log.gz")
        text = "version start action\n2 %d ACCEPT\n" % int(NOW_S)
        events, _consumed, c = _process(key, gzip.compress(text.encode()))
        self.assertEqual(c["accepted"], 1)
        self.assertEqual([lg for (lg, _ls) in events], ["/sap-logserv/multi-sid/aws/vpc-flow-log"])

    def test_csv_gz_uses_the_csv_parser(self):
        key = "logserv/hana/tracelogs/2026/12/21/data.csv.gz"
        data = gzip.compress(b"col1,col2\na,b\nc,d\n")
        _events, consumed, c = _process(key, data)
        self.assertEqual((consumed, c["accepted"]), (2, 2))

    def test_corrupt_gzip_raises_so_the_file_is_retried(self):
        with self.assertRaises((OSError, EOFError)):
            _process(NDJSON_KEY + ".gz", b"this is not gzip data")


class AwsLogMetadataTests(unittest.TestCase):
    def test_vpc_flow_key(self):
        key = ("logserv/AWSLogs/111122223333/vpcflowlogs/us-east-1/2026/12/21/"
               "111122223333_vpcflowlogs_us-east-1_fl-0abc_20261221T1000Z_abcd.log")
        self.assertEqual(
            process.extract_awslogs_path_metadata(key),
            ("AWSLogs", "vpcflowlogs", key.rsplit("/", 1)[1], "fl-0abc"))

    def test_waf_key(self):
        key = ("logserv/AWSLogs/111122223333/WAFLogs/us-east-1/example-acl/2026/12/21/10/"
               "111122223333_waflogs_us-east-1_example-acl_20261221T1000Z_abcd.log")
        clz_dir, clz_subdir, _name, host = process.extract_awslogs_path_metadata(key)
        self.assertEqual((clz_dir, clz_subdir, host), ("AWSLogs", "WAFLogs", "example-acl"))

    def test_key_without_awslogs(self):
        self.assertEqual(process.extract_awslogs_path_metadata("a/b/c.log"),
                         ("unknown", "unknown", "c.log", None))

    def test_csv_path_metadata(self):
        self.assertEqual(
            process.extract_path_metadata("logserv/hana/tracelogs/2026/12/21/f.csv"),
            ("hana", "tracelogs", "f.csv"))

    def test_csv_path_with_wrong_depth_routes_to_unknown(self):
        self.assertEqual(process.extract_path_metadata("f.csv"), ("unknown", "unknown", "f.csv"))
        self.assertEqual(process.extract_path_metadata("a/b/c/d/e/f.csv"),
                         ("unknown", "unknown", "f.csv"))


if __name__ == "__main__":
    unittest.main()
