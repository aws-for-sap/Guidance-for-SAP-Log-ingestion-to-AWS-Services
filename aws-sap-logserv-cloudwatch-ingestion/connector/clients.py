# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Client factory with optional cross-account STS role assumption and auto-refresh."""

import logging

import boto3
from botocore.config import Config
from botocore.credentials import RefreshableCredentials
from botocore.session import get_session

log = logging.getLogger("logserv-cw-connector")

SESSION_NAME = "logserv-cw-connector"

# Explicit client settings: standard retry mode and fixed timeouts.
DEFAULT_MAX_ATTEMPTS = 5
CONNECT_TIMEOUT_SECONDS = 60
READ_TIMEOUT_SECONDS = 60


def client_config():
    """Return the botocore Config used by every S3 and CloudWatch Logs client."""
    return Config(
        retries={"mode": "standard", "max_attempts": DEFAULT_MAX_ATTEMPTS},
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        read_timeout=READ_TIMEOUT_SECONDS,
    )


def make_client(service, region, role_arn=None, sts_region=None):
    """Create a boto3 client with optional cross-account role assumption.

    region      -- region of the destination service client (unchanged).
    role_arn    -- optional role to assume; when set, the client is backed by
                   RefreshableCredentials that re-assume the role on expiry.
    sts_region  -- region for the STS AssumeRole calls. Pass the region the
                   connector runs in (config["workspace"]["region"]). When None,
                   boto3's default region resolution applies (previous behaviour).
    """
    if not role_arn:
        return boto3.client(service, region_name=region, config=client_config())

    log.info("Creating %s client with role assumption: %s (STS region: %s)",
             service, role_arn, sts_region or "default")

    def _refresh():
        if sts_region:
            sts = boto3.client("sts", region_name=sts_region)
        else:
            sts = boto3.client("sts")
        resp = sts.assume_role(RoleArn=role_arn, RoleSessionName=SESSION_NAME)
        creds = resp["Credentials"]
        return {
            "access_key": creds["AccessKeyId"],
            "secret_key": creds["SecretAccessKey"],
            "token": creds["SessionToken"],
            "expiry_time": creds["Expiration"].isoformat(),
        }

    refreshable = RefreshableCredentials.create_from_metadata(
        metadata=_refresh(),
        refresh_using=_refresh,
        method="sts-assume-role",
    )

    session = get_session()
    session._credentials = refreshable
    boto_session = boto3.Session(botocore_session=session)
    return boto_session.client(service, region_name=region, config=client_config())
