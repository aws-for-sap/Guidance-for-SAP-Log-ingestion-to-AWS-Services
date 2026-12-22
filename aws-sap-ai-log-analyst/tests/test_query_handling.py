# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Unit tests for the Logs Insights query handling of the analyst.

Run from the repository root:  python -m unittest discover -s tests -v

The analyst script runs its whole program at import time and its file name has dashes. These tests
therefore do not import it. They read the script, pick out named top-level functions with the ast
module and run only those in a small namespace with mocks. No AWS call is made.
"""
import ast
import concurrent.futures
import datetime
import pathlib
import time as real_time
import unittest
from unittest import mock

import botocore
import botocore.exceptions

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "ai-log-analyst-v5-8-5.py"


def load_functions(names, extra_globals):
    """Return a namespace that holds the named top-level functions of the analyst script."""
    source = SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    wanted = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    missing = set(names) - {n.name for n in wanted}
    if missing:
        raise AssertionError(f"functions not found in script: {sorted(missing)}")
    module = ast.Module(body=wanted, type_ignores=[])
    namespace = {"botocore": botocore, "datetime": datetime}
    namespace.update(extra_globals)
    exec(compile(module, str(SCRIPT), "exec"), namespace)
    return namespace


class FakeTime:
    """Replaces the time module in the namespace so that polling does not wait."""

    def __init__(self):
        self.sleeps = 0

    def sleep(self, seconds):
        self.sleeps += 1


class PollAndStopTests(unittest.TestCase):
    def setUp(self):
        self.ns = load_functions(
            ["_stop_query_quietly", "_poll_insights_query"], {"time": FakeTime()})

    def test_timeout_stops_the_query(self):
        client = mock.Mock()
        client.get_query_results.return_value = {"status": "Running"}
        result, reason = self.ns["_poll_insights_query"](
            client, "q-1", "block-a", max_wait=3, sleep_func=lambda s: None)
        self.assertIsNone(result)
        self.assertIn("timed out after 3 seconds", reason)
        client.stop_query.assert_called_once_with(queryId="q-1")

    def test_exception_while_polling_stops_the_query_and_reraises(self):
        client = mock.Mock()
        client.get_query_results.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self.ns["_poll_insights_query"](client, "q-2", "block-a", sleep_func=lambda s: None)
        client.stop_query.assert_called_once_with(queryId="q-2")

    def test_complete_query_is_not_stopped(self):
        client = mock.Mock()
        client.get_query_results.side_effect = [{"status": "Running"}, {"status": "Complete", "results": []}]
        result, reason = self.ns["_poll_insights_query"](
            client, "q-3", "block-a", sleep_func=lambda s: None)
        self.assertEqual(result["status"], "Complete")
        self.assertIsNone(reason)
        client.stop_query.assert_not_called()

    def test_failed_status_is_returned_without_stop(self):
        client = mock.Mock()
        client.get_query_results.return_value = {"status": "Failed"}
        result, reason = self.ns["_poll_insights_query"](
            client, "q-4", "block-a", sleep_func=lambda s: None)
        self.assertEqual(result["status"], "Failed")
        client.stop_query.assert_not_called()

    def test_stop_query_error_is_ignored(self):
        client = mock.Mock()
        client.get_query_results.return_value = {"status": "Running"}
        client.stop_query.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "StopQuery")
        result, reason = self.ns["_poll_insights_query"](
            client, "q-5", "block-a", max_wait=2, sleep_func=lambda s: None)
        self.assertIsNone(result)
        client.stop_query.assert_called_once()


class ReportBlocksTests(unittest.TestCase):
    def setUp(self):
        self.footnotes = []
        self.ns = load_functions(
            ["_report_truncated_blocks"], {"append_footnotes_text": self.footnotes.append})

    def test_nothing_to_report_adds_no_footnote(self):
        self.ns["_report_truncated_blocks"]("/sap/x", [], [])
        self.assertEqual(self.footnotes, [])

    def test_old_call_with_two_arguments_still_works(self):
        self.ns["_report_truncated_blocks"]("/sap/x", ["2026-12-20 10:00 - 12:00"])
        self.assertEqual(len(self.footnotes), 1)
        self.assertIn("reached the", self.footnotes[0])

    def test_failed_blocks_are_in_the_footnote(self):
        failed = [("2026-12-20 12:00 - 14:00", "timed out after 120 seconds"),
                  ("2026-12-20 10:00 - 12:00", "AccessDeniedException")]
        self.ns["_report_truncated_blocks"]("/sap/x", [], failed)
        self.assertEqual(len(self.footnotes), 1)
        text = self.footnotes[0]
        self.assertIn("'/sap/x'", text)
        self.assertIn("2026-12-20 10:00 - 12:00 UTC (AccessDeniedException)", text)
        self.assertIn("2026-12-20 12:00 - 14:00 UTC (timed out after 120 seconds)", text)
        self.assertIn("2 query block(s)", text)

    def test_failed_and_truncated_blocks_both_reported(self):
        self.ns["_report_truncated_blocks"](
            "/sap/x", ["2026-12-20 08:00 - 10:00"], [("2026-12-20 10:00 - 12:00", "ThrottlingException after 3 attempts")])
        self.assertEqual(len(self.footnotes), 2)


class QueryCloudWatchLogsTests(unittest.TestCase):
    """Runs the real query_cloudwatch_logs function with a mocked Logs client."""

    def build(self, client):
        self.footnotes = []

        def collect(client_, query_id, first_result, label, max_page_retries=5):
            return list(first_result.get("results", [])), True

        helper_ns = load_functions(
            ["_stop_query_quietly", "_poll_insights_query", "_report_truncated_blocks"],
            {"time": FakeTime(), "append_footnotes_text": self.footnotes.append})
        extra = {
            "time": FakeTime(),
            "append_footnotes_text": self.footnotes.append,
            "default_aws_services_region": "us-east-1",
            "get_logs_client": lambda region, role_arn=None: client,
            "_insights_max_results": lambda c: 100000,
            "_collect_insights_rows": collect,
            "_utc_epoch": lambda dt: int(dt.replace(tzinfo=datetime.timezone.utc).timestamp()),
            "get_log_group_creation_time": lambda *a, **k: None,
            "ThreadPoolExecutor": concurrent.futures.ThreadPoolExecutor,
            "as_completed": concurrent.futures.as_completed,
            "cw_parallel_queries": 2,
            "_stop_query_quietly": helper_ns["_stop_query_quietly"],
            "_poll_insights_query": helper_ns["_poll_insights_query"],
            "_report_truncated_blocks": helper_ns["_report_truncated_blocks"],
        }
        return load_functions(["query_cloudwatch_logs"], extra)["query_cloudwatch_logs"]

    def test_timed_out_block_is_stopped_and_listed_in_footnote(self):
        client = mock.Mock()
        client.start_query.return_value = {"queryId": "q-timeout"}
        client.get_query_results.return_value = {"status": "Running"}
        fn = self.build(client)
        # 120 polls with a no-wait sleep: fast
        results, count, chars = fn(
            "/sap/x", 1, override_starttime="2026-12-20T10:00:00", override_endtime="2026-12-20T12:00:00")
        self.assertEqual(count, 0)
        client.stop_query.assert_called_once_with(queryId="q-timeout")
        joined = "".join(self.footnotes)
        self.assertIn("failed or timed out", joined)
        self.assertIn("2026-12-20 10:00 - 12:00 UTC", joined)
        self.assertIn("timed out after 120 seconds", joined)

    def test_failed_status_is_listed_in_footnote(self):
        client = mock.Mock()
        client.start_query.return_value = {"queryId": "q-failed"}
        client.get_query_results.return_value = {"status": "Failed"}
        fn = self.build(client)
        fn("/sap/x", 1, override_starttime="2026-12-20T10:00:00", override_endtime="2026-12-20T12:00:00")
        self.assertIn("query status Failed", "".join(self.footnotes))

    def test_client_error_is_listed_in_footnote(self):
        client = mock.Mock()
        client.start_query.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "StartQuery")
        fn = self.build(client)
        fn("/sap/x", 1, override_starttime="2026-12-20T10:00:00", override_endtime="2026-12-20T12:00:00")
        self.assertIn("AccessDeniedException", "".join(self.footnotes))

    def test_successful_block_adds_no_failure_footnote(self):
        client = mock.Mock()
        client.start_query.return_value = {"queryId": "q-ok"}
        client.get_query_results.return_value = {
            "status": "Complete",
            "results": [[{"field": "@timestamp", "value": "2026-12-20 10:00:01.000"},
                         {"field": "@message", "value": "hello"}]]}
        fn = self.build(client)
        results, count, chars = fn(
            "/sap/x", 1, override_starttime="2026-12-20T10:00:00", override_endtime="2026-12-20T12:00:00")
        self.assertEqual(count, 1)
        self.assertEqual("".join(self.footnotes), "")
        client.stop_query.assert_not_called()


class MultiPatternTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        groups = {
            "/sap/": ["/sap/prd/os", "/sap/prd/hana"],
            "/sap-logserv/": ["/sap-logserv/prd/os", "/sap/prd/os"],  # one duplicate on purpose
        }

        class Client:
            def describe_log_groups(inner, **kwargs):
                self.calls.append(kwargs["logGroupNamePrefix"])
                return {"logGroups": [{"logGroupName": g} for g in groups.get(kwargs["logGroupNamePrefix"], [])]}

        self.ns = load_functions(
            ["resolve_log_group_wildcards"],
            {"get_logs_client": lambda region, role_arn=None: Client(),
             "default_aws_services_region": "us-east-1", "time": real_time})
        self.resolve = self.ns["resolve_log_group_wildcards"]

    def test_single_name_without_wildcard_is_unchanged(self):
        self.assertEqual(self.resolve("/sap/prd/os"), ["/sap/prd/os"])
        self.assertEqual(self.calls, [])

    def test_single_wildcard_behaves_as_before(self):
        self.assertEqual(self.resolve("/sap/*"), ["/sap/prd/hana", "/sap/prd/os"])
        self.assertEqual(self.calls, ["/sap/"])

    def test_two_patterns_are_resolved_separately_and_merged(self):
        result = self.resolve("/sap/*,/sap-logserv/*")
        self.assertEqual(self.calls, ["/sap/", "/sap-logserv/"])
        self.assertEqual(result, ["/sap/prd/hana", "/sap/prd/os", "/sap-logserv/prd/os"])

    def test_spaces_and_empty_parts_are_ignored(self):
        result = self.resolve("/sap/* , ,/sap-logserv/*,")
        self.assertEqual(self.calls, ["/sap/", "/sap-logserv/"])
        self.assertEqual(len(result), 3)

    def test_name_and_pattern_can_be_mixed(self):
        result = self.resolve("/other/fixed,/sap/*")
        self.assertEqual(result, ["/other/fixed", "/sap/prd/hana", "/sap/prd/os"])

    def test_unsupported_wildcard_part_is_skipped_not_fatal(self):
        result = self.resolve("/a/*/b,/sap/*")
        self.assertEqual(result, ["/sap/prd/hana", "/sap/prd/os"])


if __name__ == "__main__":
    unittest.main()
