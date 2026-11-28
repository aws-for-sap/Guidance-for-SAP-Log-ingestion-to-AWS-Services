# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Standardized error responses: {tool, error, message}."""

RUN_NOT_FOUND = "run_not_found"
WORKLOAD_NOT_FOUND = "workload_not_found"
NO_ANALYSIS = "no_analysis"
NO_COMPRESSED_LOGS = "no_compressed_logs"
LOG_GROUP_NOT_FOUND = "log_group_not_found"
INVALID_INPUT = "invalid_input"
INVALID_OFFSET = "invalid_offset"
S3_ERROR = "s3_error"


def build_error(tool: str, code: str, message: str) -> dict:
    """Build a standardized error response dict."""
    return {"tool": tool, "error": code, "message": message}
