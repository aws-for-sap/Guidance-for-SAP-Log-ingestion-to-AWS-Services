# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Unit tests for the SAP LogServ forwarder. Run: python -m unittest discover tests"""

import gzip
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = (
    Path(__file__).resolve().parent.parent
    / "lambda"
    / "aws_sap_logserv_forwarder"
    / "lambda_function.py"
)

SOURCE_KEYS = [
    "logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz",
    "logserv/hana/trace/2026/01/09/a.json",
    "logserv/bobj_bi/webapp/2026/01/09/w.json.gz",
    "AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz",
    "AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz",
    "fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz",
]


def _install_stubs():
    """Provide boto3 and botocore stubs when the packages are not installed."""
    try:
        import boto3  # noqa: F401
        import botocore  # noqa: F401
        return
    except ImportError:
        pass
    boto3 = types.ModuleType("boto3")
    boto3.client = mock.MagicMock()
    botocore = types.ModuleType("botocore")
    config = types.ModuleType("botocore.config")
    config.Config = lambda **kwargs: kwargs
    exceptions = types.ModuleType("botocore.exceptions")

    class ClientError(Exception):
        def __init__(self, response=None, operation_name=""):
            super().__init__(operation_name)
            self.response = response or {}

    exceptions.ClientError = ClientError
    sys.modules.update(
        {
            "boto3": boto3,
            "botocore": botocore,
            "botocore.config": config,
            "botocore.exceptions": exceptions,
        }
    )


def load_module(**env):
    """Import a fresh copy of the Lambda module with the given environment."""
    _install_stubs()
    base = {"DEST_BUCKET_NAME": "dest", "DEST_PREFIX": "logserv/"}
    base.update(env)
    with mock.patch.dict(os.environ, base, clear=False):
        for name in ("MAX_FILE_SIZE_MB", "MAX_DECOMPRESSED_SIZE_MB", "DECOMPRESS",
                     "AWS_LAMBDA_FUNCTION_MEMORY_SIZE"):
            if name not in env:
                os.environ.pop(name, None)
        with mock.patch("boto3.client") as client:
            client.return_value = mock.MagicMock()
            spec = importlib.util.spec_from_file_location("lf_under_test", MODULE_PATH)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.s3 = client.return_value
            return module


class KeyParserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lf = load_module()

    def valid(self, key):
        return self.lf._validate_s3_key(key)

    def test_logserv_keys_are_valid(self):
        for key in SOURCE_KEYS:
            with self.subTest(key=key):
                self.assertTrue(self.valid(key))

    def test_hyphenated_and_uppercase_subcategories_are_valid(self):
        for key in (
            "logserv/bobj_bi/BI-IPS/2026/01/09/f.json.gz",
            "logserv/bobj_bods/BODS/2026/01/09/f.json.gz",
            "logserv/sap/my-sub.cat:1/2026/01/09/f.json.gz",
            "fwaas/fw-sub/hec1/2026/01/09/fwaas-1.json.gz",
        ):
            with self.subTest(key=key):
                self.assertTrue(self.valid(key))

    def test_invalid_keys_are_rejected(self):
        for key in (
            "",
            "logserv/abap/../x/f.json",
            "logserv/abap/./f/x.json",
            "logserv/abap/-bad/2026/f.json",
            "logserv/ab-ap/sub/2026/f.json",
            "logserv/abap/sub\\x/f.json",
            "logserv/abap/sub\n/f.json",
            "logserv/abap/sub",
            "AWSLogs/123/x.log",
            "other/abap/sub/f.json",
            "fwaas/../f.json",
        ):
            with self.subTest(key=key):
                self.assertFalse(self.valid(key))

    def test_filter_handles_hyphenated_subcategory(self):
        lf = load_module(EXCLUDE_SUBCATEGORIES="bi-ips", INCLUDE_CATEGORIES="bobj_bi")
        self.assertFalse(lf.passes_filter("logserv/bobj_bi/BI-IPS/2026/01/09/f.json.gz"))
        self.assertTrue(lf.passes_filter("logserv/bobj_bi/webapp/2026/01/09/f.json.gz"))


class DestKeyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lf = load_module()

    def test_default_and_empty_prefix_match_original_behavior(self):
        for (prefix, decompress, key), expected in LEGACY_DEST_KEYS.items():
            with self.subTest(prefix=prefix, decompress=decompress, key=key):
                self.assertEqual(self.lf.build_dest_key(key, decompress, prefix), expected)

    def test_custom_prefix_keeps_awslogs_and_fwaas_behavior(self):
        for (prefix, decompress, key), expected in CUSTOM_PREFIX_AWSLOGS_FWAAS_KEYS.items():
            with self.subTest(key=key):
                self.assertEqual(self.lf.build_dest_key(key, decompress, prefix), expected)

    def test_custom_prefix_applies_to_all_key_families(self):
        build = self.lf.build_dest_key
        self.assertEqual(
            build("logserv/abap/dispatcher/2026/01/09/f.json.gz", True, "sap/"),
            "sap/logserv/abap/dispatcher/2026/01/09/f.json",
        )
        self.assertEqual(
            build("AWSLogs/123456789012/elb/2026/01/09/f.log.gz", True, "sap/"),
            "sap/AWSLogs/123456789012/elb/2026/01/09/f.log",
        )
        self.assertEqual(
            build("fwaas/sub/hec/2026/01/09/fwaas-1.json.gz", True, "sap/"),
            "sap/fwaas/sub/hec/2026/01/09/fwaas-1.json",
        )

    def test_connector_rule_source_prefix_equals_dest_prefix(self):
        for key in SOURCE_KEYS:
            with self.subTest(key=key):
                self.assertTrue(self.lf.build_dest_key(key, True, "sap/").startswith("sap/"))

    def test_process_file_writes_the_built_key(self):
        lf = load_module()
        body = mock.MagicMock()
        body.read.return_value = gzip.compress(b'{"a":1}\n')
        lf.s3.get_object.return_value = {"Body": body, "ContentLength": 50}
        lf.process_file("src", "logserv/abap/dispatcher/2026/01/09/f.json.gz")
        kwargs = lf.s3.put_object.call_args.kwargs
        self.assertEqual(kwargs["Key"], "logserv/abap/dispatcher/2026/01/09/f.json")
        self.assertEqual(kwargs["Body"], b'{"a":1}\n')


class DecompressionLimitTest(unittest.TestCase):
    def test_default_limit_fits_lambda_memory(self):
        lf = load_module()
        self.assertEqual(lf.MAX_FILE_SIZE_MB, 50)
        self.assertEqual(lf.MAX_DECOMPRESSED_SIZE_MB, 150)
        self.assertLessEqual(lf.MAX_FILE_SIZE_MB + 2 * lf.MAX_DECOMPRESSED_SIZE_MB, 512 * 0.8)

    def test_default_limit_stays_ten_times_a_small_file_limit(self):
        self.assertEqual(load_module(MAX_FILE_SIZE_MB="5").MAX_DECOMPRESSED_SIZE_MB, 50)

    def test_explicit_limit_is_kept(self):
        self.assertEqual(load_module(MAX_DECOMPRESSED_SIZE_MB="500").MAX_DECOMPRESSED_SIZE_MB, 500)

    def test_memory_warning(self):
        lf = load_module()
        self.assertIsNone(lf._memory_warning(50, 150, 512))
        self.assertIsNone(lf._memory_warning(50, 500, 0))
        self.assertIn("500", lf._memory_warning(50, 500, 512))

    def test_guard_stops_oversized_output(self):
        lf = load_module()
        data = gzip.compress(b"a" * (3 * 1024 * 1024))
        with self.assertRaises(lf.DecompressionBombError):
            lf._safe_decompress(data, 2 * 1024 * 1024)

    def test_guard_allows_output_at_the_limit(self):
        lf = load_module()
        data = gzip.compress(b"a" * 1024)
        self.assertEqual(lf._safe_decompress(data, 1024), b"a" * 1024)

    def test_bomb_is_a_permanent_failure(self):
        lf = load_module(MAX_FILE_SIZE_MB="1", MAX_DECOMPRESSED_SIZE_MB="1")
        body = mock.MagicMock()
        body.read.return_value = gzip.compress(b"a" * (3 * 1024 * 1024))
        lf.s3.get_object.return_value = {"Body": body, "ContentLength": 4000}
        with self.assertRaises(lf.DecompressionFailedError):
            lf.process_file("src", "logserv/abap/x/2026/01/09/f.json.gz")
        lf.s3.put_object.assert_not_called()


class DecompressFalseTest(unittest.TestCase):
    def test_warning_is_logged_at_startup(self):
        with self.assertLogs("lf_under_test", level="WARNING") as logs:
            load_module(DECOMPRESS="false")
        self.assertTrue(any("DECOMPRESS is false" in m for m in logs.output))

    def test_no_warning_by_default(self):
        with self.assertNoLogs("lf_under_test", level="WARNING"):
            load_module(SOURCE_BUCKET_NAME="src")

    def test_gz_extension_is_kept(self):
        lf = load_module(DECOMPRESS="false")
        key = "logserv/abap/dispatcher/2026/01/09/f.json.gz"
        self.assertEqual(lf.build_dest_key(key, lf.DECOMPRESS, lf.DEST_PREFIX), key)


# Expected destination keys computed by running the original code (origin/main a630405)
# with DEST_PREFIX "logserv/" and "", and with "sap/" for the AWSLogs/ and fwaas/ keys.
# Key: (prefix, decompress, source key).
LEGACY_DEST_KEYS = {('logserv/', True, 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz'): 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json',
 ('logserv/', True, 'logserv/hana/trace/2026/01/09/a.json'): 'logserv/hana/trace/2026/01/09/a.json',
 ('logserv/', True, 'logserv/bobj_bi/webapp/2026/01/09/w.json.gz'): 'logserv/bobj_bi/webapp/2026/01/09/w.json',
 ('logserv/', True, 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz'): 'logserv/AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log',
 ('logserv/', True, 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz'): 'logserv/AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log',
 ('logserv/', True, 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'): 'logserv/fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json',
 ('logserv/', False, 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz'): 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz',
 ('logserv/', False, 'logserv/hana/trace/2026/01/09/a.json'): 'logserv/hana/trace/2026/01/09/a.json',
 ('logserv/', False, 'logserv/bobj_bi/webapp/2026/01/09/w.json.gz'): 'logserv/bobj_bi/webapp/2026/01/09/w.json.gz',
 ('logserv/', False, 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz'): 'logserv/AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz',
 ('logserv/', False, 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz'): 'logserv/AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz',
 ('logserv/', False, 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'): 'logserv/fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz',
 ('', True, 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz'): 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json',
 ('', True, 'logserv/hana/trace/2026/01/09/a.json'): 'logserv/hana/trace/2026/01/09/a.json',
 ('', True, 'logserv/bobj_bi/webapp/2026/01/09/w.json.gz'): 'logserv/bobj_bi/webapp/2026/01/09/w.json',
 ('', True, 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz'): 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log',
 ('', True, 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz'): 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log',
 ('', True, 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'): 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json',
 ('', False, 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz'): 'logserv/abap/dispatcher/2026/01/09/dev_disp-35FyFY.json.gz',
 ('', False, 'logserv/hana/trace/2026/01/09/a.json'): 'logserv/hana/trace/2026/01/09/a.json',
 ('', False, 'logserv/bobj_bi/webapp/2026/01/09/w.json.gz'): 'logserv/bobj_bi/webapp/2026/01/09/w.json.gz',
 ('', False, 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz'): 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz',
 ('', False, 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz'): 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz',
 ('', False, 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'): 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'}

CUSTOM_PREFIX_AWSLOGS_FWAAS_KEYS = {('sap/', True, 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz'): 'sap/AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log',
 ('sap/', True, 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz'): 'sap/AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log',
 ('sap/', True, 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'): 'sap/fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json',
 ('sap/', False, 'AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz'): 'sap/AWSLogs/123456789012/vpcflowlogs/us-east-1/2026/01/09/f.log.gz',
 ('sap/', False, 'AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz'): 'sap/AWSLogs/123456789012/WAFLogs/us-east-1/acl/2026/01/09/00/00/w.log.gz',
 ('sap/', False, 'fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'): 'sap/fwaas/fw_sub/hec1/2026/01/09/fwaas-1.json.gz'}



if __name__ == "__main__":
    unittest.main()
