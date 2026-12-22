# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Environment configuration and S3 client bootstrap."""

import os
import logging
import threading
import boto3
from botocore.config import Config as BotoConfig
from dotenv import dotenv_values

logger = logging.getLogger(__name__)

DATALAKE_BUCKET: str = ""
DATALAKE_PREFIX: str = ""
DATALAKE_REGION: str | None = None

_s3_client = None
_client_lock = threading.Lock()

# .env is read from the server's own folder (the folder that holds server.py, the parent of core/), never from the
# working folder: an MCP client starts the server in the client's working folder, which another person may control.
_SERVER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Settings that a .env file may not set: they change where the server listens, which credentials it uses, or which
# endpoint or proxy it reads through. Set them in the process environment only (the client's env block, systemd
# EnvironmentFile, container env). Names are compared in upper case, because on Windows os.environ upper-cases keys.
_PROCESS_ENV_ONLY = ("MCP_TRANSPORT", "MCP_HOST", "MCP_CONTAINER_MODE", "MCP_ALLOWED_HOSTS",
                     "AWS_PROFILE", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "AWS_CA_BUNDLE",
                     "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
# Any name that starts with one of these is also refused, for example AWS_ENDPOINT_URL_S3.
_PROCESS_ENV_ONLY_PREFIXES = ("AWS_ENDPOINT_URL",)


def _process_env_only(name: str) -> bool:
    """True if a .env file may not set this name."""
    upper = name.upper()
    return upper in _PROCESS_ENV_ONLY or upper.startswith(_PROCESS_ENV_ONLY_PREFIXES)


def load_config():
    """Load and validate environment variables. Call once at startup.

    Loads .env from the server's folder if present (via python-dotenv). Variables already set in the process
    environment win over .env values, and .env cannot set the settings in _PROCESS_ENV_ONLY.
    """
    global DATALAKE_BUCKET, DATALAKE_PREFIX, DATALAKE_REGION

    env_file = os.path.join(_SERVER_DIR, ".env")
    if os.path.isfile(env_file):
        for name, value in dotenv_values(env_file).items():
            if value is None or name in os.environ:
                continue
            if _process_env_only(name):
                logger.warning("Ignoring %s in %s: set it in the process environment instead.", name, env_file)
                continue
            os.environ[name] = value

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
