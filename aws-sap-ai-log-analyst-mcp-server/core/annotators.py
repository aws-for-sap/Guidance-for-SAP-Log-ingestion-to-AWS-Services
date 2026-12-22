# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Optional, content-specific annotators.

The core tools rely only on the data lake format. Annotators add a human-readable `context` note
to results that match content-specific rules (e.g. SAP HANA dump files). They never change
counts, ranking, selection or filtering.

Enabled set: env ANNOTATORS, a comma-separated list (default "sap_hana"); "none" disables all.
"""

import os
import re

# --- sap_hana: HANA runtime/crash dump files ---
# Section headers such as "[SYSTEMINFO]  System information: (2026-11-04 01:08:42 123 Local)",
# "(unknown crash location)", short-info sections, and dump-catalog rows such as
# "M_LOG_BUFFERS_[0] - (id= 137, type= private:..., flags= Crashdump RTEdump)".
_HANA_DUMP_CATALOG = re.compile(r"^(?:\w+\[\d+\]|<\*>) - \(id= ?(?:-?\d+,|<\*>) type=")
_HANA_DUMP_SECTION = re.compile(
    r"^\[[A-Z][A-Z_]{3,}\]\s+.+: \(\d{4}-\d{2}-\d{2} [\d:. ]+Local\)"
    r"|^\[CRASH_[A-Z_]*\]?"
    r"|\(unknown crash location\)|CRASH_SHORTINFO|STACK_SHORTINFO|Exception short info")
HANA_RUNTIME_DUMP_REQUEST = re.compile(
    r"runtimedump dump|DelayedRTEDumpCollector|HanaPeriodicRuntimeDump|Runtime dump protocol")
_DUMP_REQUESTED = ("SAP HANA dump-file section; a runtime dump was requested in the same run "
                   "(DelayedRTEDumpCollector / runtimedump / HanaPeriodicRuntimeDump), so it is most likely a "
                   "diagnostic snapshot, not a process crash")
_DUMP_UNREQUESTED = ("SAP HANA dump-file section; no runtime-dump request found in the same run, so check for "
                     "a process exit or crash before calling it either")


def is_hana_dump_line(line: str) -> bool:
    return bool(_HANA_DUMP_SECTION.search(line)) or bool(_HANA_DUMP_CATALOG.match(line))


def _enabled() -> set[str]:
    raw = os.environ.get("ANNOTATORS", "sap_hana")
    return set() if raw.strip().lower() == "none" else {s.strip() for s in raw.split(",") if s.strip()}


class RunAnnotator:
    """Per-run annotation state. Build one per run (from all its group texts), then call note(line)."""

    def __init__(self, group_texts: list[str]):
        self.active = _enabled()
        self.dump_requested = ("sap_hana" in self.active
                               and any(HANA_RUNTIME_DUMP_REQUEST.search(t) for t in group_texts))

    def note(self, line: str) -> str | None:
        if "sap_hana" in self.active and is_hana_dump_line(line):
            return _DUMP_REQUESTED if self.dump_requested else _DUMP_UNREQUESTED
        return None


def enabled_names() -> list[str]:
    return sorted(_enabled())


def summarize(items: list[dict], text_key: str, limit: int = 5) -> list[dict] | None:
    """Top-level digest of the context notes on items, so a reader sees them without opening every item."""
    by_note: dict = {}
    for it in items:
        note = it.get("context")
        if not note:
            continue
        d = by_note.setdefault(note, {"note": note, "items": 0, "examples": []})
        d["items"] += 1
        if len(d["examples"]) < 3:
            d["examples"].append(str(it.get(text_key, ""))[:160])
    return sorted(by_note.values(), key=lambda d: -d["items"])[:limit] or None
