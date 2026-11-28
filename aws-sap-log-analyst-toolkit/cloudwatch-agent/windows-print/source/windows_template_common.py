# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Shared helpers for the Windows SSM document build.
Imported by build-windows-template.py.
Size report for one template (default: the deployable):
  python source/windows_template_common.py [TEMPLATE]
"""
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "source" / "ai-log-analyst-cw-agent-ssm-windows.src.yaml"
DEPLOYABLE = ROOT / "ai-log-analyst-cw-agent-ssm-windows.yaml"
RESOURCE = "DeployCWAgentLogConfigWindows"

# SSM rejects a larger document with "Invalid request provided: 64 KiB".
LIMIT = 65536
# The build fails below this much headroom, so the next feature cannot
# silently push the document back over the limit.
WARN_HEADROOM = 2048

GENERATED_MARK = "# GENERATED FILE - DO NOT EDIT."


class CfnLoader(yaml.SafeLoader):
    """SafeLoader that tolerates CloudFormation short-form tags (!Ref etc.)."""


CfnLoader.add_multi_constructor(
    "!", lambda loader, suffix, node: "<cfn:%s>" % suffix
)


def load(path):
    """Return (raw_bytes, text, parsed_document) for a template file."""
    raw = Path(path).read_bytes()
    text = raw.decode("utf-8")
    # CfnLoader subclasses yaml.SafeLoader, so this is a safe load.
    return raw, text, yaml.load(text, Loader=CfnLoader)  # nosec B506


def load_text(text):
    # CfnLoader subclasses yaml.SafeLoader, so this is a safe load.
    return yaml.load(text, Loader=CfnLoader)  # nosec B506


def props(doc):
    return doc["Resources"][RESOURCE]["Properties"]


def content(doc):
    return props(doc)["Content"]


def step_script(doc):
    return content(doc)["mainSteps"][0]["inputs"]["runCommand"][0]


def locate_block(text, doc=None):
    """Find the literal block scalar that carries the step script.

    Returns (start, end, indent): 0-based line indices of the first content
    line and one past the last content line (trailing empty lines excluded),
    and the indentation string of the content. Asserts that the de-indented
    text equals the YAML value exactly, so a caller can splice it safely.
    """
    lines = text.split("\n")
    hits = [i for i, l in enumerate(lines) if re.match(r"^(\s*)runCommand:\s*$", l)]
    assert len(hits) == 1, "expected exactly one runCommand: line, found %d" % len(hits)
    key = hits[0]
    key_indent = re.match(r"^(\s*)", lines[key]).group(1)
    assert lines[key + 1] == key_indent + "  - |", \
        "runCommand is not followed by a '- |' literal block: %r" % lines[key + 1]
    start = key + 2
    indent = re.match(r"^(\s*)", lines[start]).group(1)
    assert len(indent) > len(key_indent) + 2, "block content is not indented"
    end = start
    i = start
    while i < len(lines):
        l = lines[i]
        if l.strip() == "":
            i += 1
            continue
        if not l.startswith(indent):
            break
        i += 1
        end = i
    if doc is None:
        doc = load_text(text)
    value = "\n".join(l[len(indent):] if l.startswith(indent) else ""
                      for l in lines[start:end]) + "\n"
    assert value == step_script(doc), \
        "the textual block does not reproduce the YAML value of runCommand[0]"
    return start, end, indent


# --- size measurement ---------------------------------------------------------
#
# The AWS::SSM::Document resource handler (open source,
# github.com/aws-cloudformation/aws-cloudformation-resource-providers-ssm,
# aws-ssm-document/.../DocumentModelTranslator.java) receives Content as a map
# and serialises it with Jackson before calling CreateDocument: a YAML
# ObjectMapper for DocumentFormat YAML, an indenting JSON ObjectMapper for JSON.
# Jackson's YAML defaults double-quote string values, leave keys plain, write a
# "---" start marker and fold long lines at 80 columns. jackson_yaml() below is
# an EMULATION of that output built on PyYAML; byte equality with the Java
# output is unverified (no JVM here), which is what WARN_HEADROOM is for.


class _JacksonLikeDumper(yaml.SafeDumper):
    pass


_JacksonLikeDumper.add_representer(
    str, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style='"'))


def _rep_map(dumper, mapping):
    value = []
    node = yaml.MappingNode("tag:yaml.org,2002:map", value, flow_style=False)
    for k, v in mapping.items():
        value.append((yaml.ScalarNode("tag:yaml.org,2002:str", k, style=None),
                      dumper.represent_data(v)))
    return node


_JacksonLikeDumper.add_representer(dict, _rep_map)


def json_compact(c):
    return len(json.dumps(c, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def jackson_yaml_text(c):
    return yaml.dump(c, Dumper=_JacksonLikeDumper, sort_keys=False, width=80,
                     explicit_start=True, allow_unicode=True)


def jackson_yaml(c):
    return len(jackson_yaml_text(c).encode("utf-8"))


def content_sizes(c):
    """Every measure of the document Content, in UTF-8 bytes."""
    sizes = {
        "json_compact": json_compact(c),
        "yaml_jackson": jackson_yaml(c),
        "pyyaml_width_inf": len(yaml.safe_dump(
            c, sort_keys=False, allow_unicode=True,
            width=float("inf")).encode("utf-8")),
        "pyyaml_default": len(yaml.safe_dump(
            c, sort_keys=False, allow_unicode=True).encode("utf-8")),
        "jackson_pretty_json": len(json.dumps(
            c, indent=2, separators=(",", " : "),
            ensure_ascii=False).encode("utf-8")),
    }
    sizes["governing"] = max(sizes["json_compact"], sizes["yaml_jackson"])
    sizes["headroom"] = LIMIT - sizes["governing"]
    return sizes


def size_table(sizes):
    rows = [
        ("Content as compact JSON", sizes["json_compact"]),
        ("Content as Jackson-style YAML (emulated; what CFN sends)", sizes["yaml_jackson"]),
        ("GOVERNING = max(compact JSON, Jackson YAML)", sizes["governing"]),
        ("  headroom vs 65,536", sizes["headroom"]),
        ("  headroom vs 64,000 (if '64 KB' were decimal)", 64000 - sizes["governing"]),
        ("info: PyYAML dump, width=inf", sizes["pyyaml_width_inf"]),
        ("info: PyYAML dump, default width", sizes["pyyaml_default"]),
        ("info: Jackson-style indented JSON", sizes["jackson_pretty_json"]),
    ]
    return "\n".join("  %-58s %8d" % r for r in rows)


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEPLOYABLE
    raw, text, doc = load(path)
    s, e, ind = locate_block(text, doc)
    print("template: %s (%d bytes)" % (path, len(raw)))
    print("block content lines %d-%d (1-based), indent %d" % (s + 1, e, len(ind)))
    print("step script chars: %d" % len(step_script(doc)))
    print(size_table(content_sizes(content(doc))))
