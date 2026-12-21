# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Log group routing — rules loading, matching, SID extraction."""

import logging
import re
import yaml

log = logging.getLogger("logserv-cw-connector")

SID_RE = re.compile(r"/usr/sap/([A-Z][A-Z0-9]{2})/")

# Root of every CloudWatch log group the connector writes:
#   {LOG_GROUP_PREFIX}/{sid}/{layer}/{log_name}
LOG_GROUP_PREFIX = "/sap-logserv"

# Tracks unmapped clz_dir/clz_subdir keys seen during a run.
# Call clear_unmapped_groups() at the start of each source to reset.
unmapped_groups = set()


def load_rules(path_or_uri, region=None):
    if path_or_uri.startswith("s3://"):
        from connector.config import _read_s3_uri
        raw_bytes = _read_s3_uri(path_or_uri, region=region)
        return yaml.safe_load(raw_bytes.decode("utf-8"))
    with open(path_or_uri, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def match_rule(rule, clzfilename, source):
    if "match" in rule and clzfilename != rule["match"]:
        return False
    if "prefix" in rule and not clzfilename.startswith(rule["prefix"]):
        return False
    if "contains" in rule and rule["contains"] not in clzfilename:
        return False
    if "source_contains" in rule and rule["source_contains"] not in source:
        return False
    return True


def resolve_sid(group_cfg, source):
    if group_cfg and "sid" in group_cfg:
        return group_cfg["sid"]
    m = SID_RE.search(source)
    return m.group(1).lower() if m else "no-sid"


def resolve_log_group(rules, clz_dir, clz_subdir, clzfilename, source):
    group_key = f"{clz_dir}/{clz_subdir.replace(':', '')}"
    groups = rules.get("groups", {})
    group_cfg = groups.get(group_key)

    if group_cfg and "alias_of" in group_cfg:
        group_cfg = groups.get(group_cfg["alias_of"], group_cfg)

    if group_cfg is None:
        if group_key not in unmapped_groups:
            unmapped_groups.add(group_key)
            log.warning("Unmapped group: %s — routing to default", group_key)
        default = rules.get("default", {})
        layer = default.get("layer", "other")
        log_name = default.get("log_name", "unknown")
        sid = resolve_sid(None, source)
        return f"{LOG_GROUP_PREFIX}/{sid}/{layer}/{log_name}"

    layer = group_cfg["layer"]
    sid = resolve_sid(group_cfg, source)

    if "log_name" in group_cfg:
        return f"{LOG_GROUP_PREFIX}/{sid}/{layer}/{group_cfg['log_name']}"

    for rule in group_cfg.get("rules", []):
        if match_rule(rule, clzfilename, source):
            return f"{LOG_GROUP_PREFIX}/{sid}/{layer}/{rule['log_name']}"

    fallback = group_cfg.get("fallback", "other")
    return f"{LOG_GROUP_PREFIX}/{sid}/{layer}/{fallback}"


def clear_unmapped_groups():
    """Reset the unmapped groups tracker (call at the start of each source)."""
    unmapped_groups.clear()
