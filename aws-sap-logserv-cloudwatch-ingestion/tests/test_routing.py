# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Routing rules, batching and client configuration."""

import unittest
from unittest import mock

from tests._helpers import RULES_FILE
from connector import routing
from connector.batching import build_batches, MAX_BATCH_EVENTS
from connector.clients import client_config, make_client

TENANT_SOURCE = "/usr/sap/S4H/HDB00/vhost1/trace/DB_S4H/backup.log"
SYSTEM_SOURCE = "/usr/sap/S4H/HDB00/vhost1/trace/backup.log"


class ResolveLogGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = routing.load_rules(RULES_FILE)

    def setUp(self):
        routing.clear_unmapped_groups()

    def _resolve(self, clz_dir, clz_subdir, filename, source=""):
        return routing.resolve_log_group(self.rules, clz_dir, clz_subdir, filename, source)

    def test_logserv_hana_backup_tenant_and_systemdb(self):
        self.assertEqual(self._resolve("hana", "tracelogs", "backup.log", TENANT_SOURCE),
                         "/sap-logserv/s4h/hana/backup-log-tenant")
        self.assertEqual(self._resolve("hana", "tracelogs", "backup.log", SYSTEM_SOURCE),
                         "/sap-logserv/s4h/hana/backup-log-systemdb")

    def test_logserv_hana_alert_trace_by_contains(self):
        self.assertEqual(
            self._resolve("hana", "tracelogs", "nameserver_alert_vhost1.trc", SYSTEM_SOURCE),
            "/sap-logserv/s4h/hana/alert-trace")

    def test_logserv_alias_routes_like_its_target(self):
        for alias in ("trace", "traces"):
            self.assertEqual(
                self._resolve("hana", alias, "backup.log", SYSTEM_SOURCE),
                self._resolve("hana", "tracelogs", "backup.log", SYSTEM_SOURCE))

    def test_subdirectory_colon_is_removed(self):
        self.assertEqual(
            self._resolve("hana", "tracelogs:", "backup.log", SYSTEM_SOURCE),
            self._resolve("hana", "tracelogs", "backup.log", SYSTEM_SOURCE))

    def test_bobj_bi_ips_key_with_hyphen(self):
        self.assertEqual(self._resolve("bobj_bi", "BI-IPS", "bi.log", "/opt/bobj/bi.log"),
                         "/sap-logserv/no-sid/bobj/bi-logs")

    def test_awslogs_families_use_multi_sid(self):
        self.assertEqual(self._resolve("AWSLogs", "vpcflowlogs", "f.log"),
                         "/sap-logserv/multi-sid/aws/vpc-flow-log")
        self.assertEqual(self._resolve("AWSLogs", "WAFLogs", "f.log"),
                         "/sap-logserv/multi-sid/aws/waf-log")
        self.assertEqual(self._resolve("AWSLogs", "elasticloadbalancing", "f.log"),
                         "/sap-logserv/multi-sid/aws/elb-access-log")

    def test_unmapped_group_goes_to_default(self):
        self.assertEqual(self._resolve("nosuch", "dir", "f.log", "/tmp/f.log"),
                         "/sap-logserv/no-sid/other/unknown")
        self.assertIn("nosuch/dir", routing.unmapped_groups)

    def test_sid_is_read_from_the_source_path(self):
        self.assertEqual(routing.resolve_sid(None, "/usr/sap/EC6/D00/log/x"), "ec6")
        self.assertEqual(routing.resolve_sid(None, "/var/log/x"), "no-sid")
        self.assertEqual(routing.resolve_sid({"sid": "multi-sid"}, "/usr/sap/EC6/x"), "multi-sid")

    def test_match_rule_conditions(self):
        self.assertTrue(routing.match_rule({"prefix": "ab"}, "abc.log", ""))
        self.assertFalse(routing.match_rule({"prefix": "ab"}, "xabc.log", ""))
        self.assertTrue(routing.match_rule({"contains": "_alert_"}, "x_alert_y", ""))
        self.assertFalse(routing.match_rule({"match": "a.log", "source_contains": "/DB_"},
                                            "a.log", "/other"))


class BatchingTests(unittest.TestCase):
    def test_events_are_split_by_utc_day(self):
        day = 24 * 3600 * 1000
        events = {("/sap-logserv/s4h/hana/x", "vhost1"): [
            (day + 5, "b", 1), (5, "a", 1), (day + 9, "c", 1)]}
        batches = build_batches(events)
        self.assertEqual(len(batches), 2)
        self.assertEqual([e["message"] for e in batches[0][2]], ["a"])
        self.assertEqual([e["message"] for e in batches[1][2]], ["b", "c"])

    def test_batch_is_limited_by_event_count(self):
        events = {("g", "s"): [(1000 + i, "m", 1) for i in range(MAX_BATCH_EVENTS + 1)]}
        batches = build_batches(events)
        self.assertEqual([len(b[2]) for b in batches], [MAX_BATCH_EVENTS, 1])


class ClientConfigTests(unittest.TestCase):
    def test_config_values(self):
        cfg = client_config()
        self.assertEqual(cfg.retries, {"mode": "standard", "max_attempts": 5})
        self.assertEqual(cfg.connect_timeout, 60)
        self.assertEqual(cfg.read_timeout, 60)

    def test_make_client_passes_the_config(self):
        with mock.patch("connector.clients.boto3.client") as boto_client:
            make_client("logs", "us-east-1")
        kwargs = boto_client.call_args.kwargs
        self.assertEqual(kwargs["region_name"], "us-east-1")
        self.assertEqual(kwargs["config"].retries["mode"], "standard")
        self.assertEqual(kwargs["config"].read_timeout, 60)

    def test_real_client_gets_the_settings_without_network_calls(self):
        import boto3
        client = boto3.client("s3", region_name="us-east-1", config=client_config(),
                              aws_access_key_id="x", aws_secret_access_key="x")
        self.assertEqual(client.meta.config.retries["mode"], "standard")
        self.assertEqual(client.meta.config.connect_timeout, 60)


if __name__ == "__main__":
    unittest.main()
