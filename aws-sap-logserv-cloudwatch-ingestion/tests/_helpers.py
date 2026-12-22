# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Shared helpers for the unit tests. No AWS calls are made."""

import io
import os
import sys
from unittest import mock

from botocore.exceptions import ClientError

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

RULES_FILE = os.path.join(REPO_ROOT, "logserv_cw_connector_log_group_naming_rules.yaml")


def client_error(code, operation="HeadObject"):
    """Build a botocore ClientError with the given error code."""
    return ClientError({"Error": {"Code": code, "Message": code}}, operation)


class FakeBody(io.BytesIO):
    """Stand-in for the botocore StreamingBody of an S3 object."""

    def iter_lines(self):
        return iter(self.getvalue().splitlines())


def fake_s3_with_object(data):
    """Return a mock S3 client whose get_object returns the given bytes."""
    s3 = mock.MagicMock()
    s3.get_object.return_value = {"Body": FakeBody(data)}
    return s3


def empty_listing_s3():
    """Return a mock S3 client whose listings are empty."""
    s3 = mock.MagicMock()
    paginator = mock.MagicMock()
    paginator.paginate.return_value = [{}]
    s3.get_paginator.return_value = paginator
    return s3
