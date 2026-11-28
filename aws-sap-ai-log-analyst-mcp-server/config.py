# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Environment configuration and S3 client bootstrap."""

import os
import logging
import threading
import boto3
from botocore.config import Config as BotoConfig
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

DATALAKE_BUCKET: str = ""
DATALAKE_PREFIX: str = ""
DATALAKE_REGION: str | None = None

_s3_client = None
_client_lock = threading.Lock()


def load_config():
    """Load and validate environment variables. Call once at startup.

    Loads .env from the working directory if present (via python-dotenv).
    Shell/system env vars take precedence over .env values.
    """
    global DATALAKE_BUCKET, DATALAKE_PREFIX, DATALAKE_REGION

    # Load .env file if it exists (does not override already-set env vars)
    # Only the .env in the working folder (the documented location). A bare load_dotenv() also searches the
    # parent folders, which could pick up an unrelated .env (for example one that sets MCP_CONTAINER_MODE).
    load_dotenv(os.path.join(os.getcwd(), ".env"))

    DATALAKE_BUCKET = os.environ.get("DATALAKE_BUCKET", "").strip()
    if not DATALAKE_BUCKET:
        raise ValueError("DATALAKE_BUCKET environment variable is required")

    # The data lake may sit at the bucket root (empty prefix, structure reference §2.1); otherwise the prefix ends with '/'.
    DATALAKE_PREFIX = os.environ.get("DATALAKE_PREFIX", "").strip()
    if DATALAKE_PREFIX and not DATALAKE_PREFIX.endswith("/"):
        raise ValueError(f"DATALAKE_PREFIX must end with '/'. Got: '{DATALAKE_PREFIX}'")

    DATALAKE_REGION = os.environ.get("DATALAKE_REGION", "").strip() or None
    logger.info("Config loaded: bucket=%s prefix=%s region=%s", DATALAKE_BUCKET, DATALAKE_PREFIX, DATALAKE_REGION)


def get_s3_client():
    """Return the singleton boto3 S3 client, creating it on first call.

    Each client is built from a fresh boto3 Session (not boto3's module-level
    default session) so that after reset_s3_client() the credential chain is
    re-resolved and picks up refreshed credentials (e.g. rewritten ~/.aws/credentials or a new SSO token).
    """
    global _s3_client
    with _client_lock:
        if _s3_client is None:
            boto_config = BotoConfig(max_pool_connections=50, retries={"max_attempts": 3, "mode": "adaptive"})
            kwargs = {"config": boto_config}
            if DATALAKE_REGION:
                kwargs["region_name"] = DATALAKE_REGION
            _s3_client = boto3.session.Session().client("s3", **kwargs)
            logger.info("S3 client created (max_pool_connections=50)")
        return _s3_client


def reset_s3_client(stale_client=None):
    """Drop the S3 client singleton so the next call rebuilds it with fresh credentials.

    If stale_client is given, only reset when it is still the current client. This
    stops parallel workers that all hit the same expired credentials from discarding
    a client another worker has already rebuilt.
    """
    global _s3_client
    with _client_lock:
        if stale_client is None or _s3_client is stale_client:
            _s3_client = None
