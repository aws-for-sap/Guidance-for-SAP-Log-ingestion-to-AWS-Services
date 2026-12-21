# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""get_issues tool — the issues every analysis report in a window found, merged across runs.

Reports are the fast path (spec §6.1): each run's <detailed_issues> was written from that run's full
logs. This tool parses every overlapping report's detailed_issues into issues (title, severity,
confidence, timeframe, description) and merges the same issue across runs, so an agent gets a
complete, de-duplicated list in one call instead of searching report fragments.

- Parsing follows §4.2: one entry per issue with a severity word (CRITICAL, HIGH, MEDIUM, LOW, NOISE,
  "OUT OF SCOPE - CRITICAL"). Wording and layout vary between runs (§4.2, §7.9), so issues are found
  by their "ISSUE <n>" or numbered headers and the severity word, never by a fixed layout.
- Merging: report wording differs per run, so issues are merged when their key words overlap
  (title words plus distinctive identifiers such as error names and host names). merged_titles shows
  the variants that were merged.
- Current status (C2): severity_latest is from the most recent run (by run_start_utc) that reported
  the issue; severity_max is the highest any run gave it.
- Counts from reports are mentions by runs, not log events (§7.9).
"""

import logging
import re
from collections import Counter, defaultdict

from core.errors import build_error, INVALID_INPUT
from core.logblocks import compile_pattern, extract_section, is_no_data_report
from tools import catalog
from tools._window import WindowError, coverage, read_window

logger = logging.getLogger(__name__)
TOOL_NAME = "get_issues"

SEVERITIES = ("NOISE", "LOW", "MEDIUM", "HIGH", "CRITICAL")
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}
_SEV = re.compile(r"\b(OUT[ -]OF[ -]SCOPE\s*[-–—:]?\s*CRITICAL|CRITICAL|HIGH|MEDIUM|LOW|NOISE)\b")
_HEADER = re.compile(r"^\s*(?:[#*>\s]*)(?:ISSUE|Issue)\s*#?\s*(\d+)\b\s*[:.\-–—)]*\s*(.*)$")
_NUMBERED = re.compile(r"^\s*(?:[#*\s]*)(\d{1,2})[.)]\s+(?:\*\*)?(.{6,})$")
_RULE = re.compile(r"^\s*[-=_*]{5,}\s*$")
_FIELD = re.compile(r"^\s*[-*]?\s*(?:\*\*)?(Title|Severity|Confidence(?: that action is needed| action needed)?|"
                    r"(?:Recommended )?Timeframe|Date range|Frequency)(?:\*\*)?\s*:\s*(.*)$", re.IGNORECASE)
_LABEL_ONLY = re.compile(r"^(?:title|severity|issue|n/?a|none|cosmetic)\b\W*$", re.IGNORECASE)
_DESC = re.compile(r"^\s*(?:\*\*)?Description(?:\*\*)?\s*:?\s*(.*)$", re.IGNORECASE)
_STOP = {"the", "and", "for", "with", "from", "into", "onto", "over", "per", "via", "not", "all", "any", "issue",
         "issues", "error", "errors", "failure", "failures", "failed", "failing", "repeated", "recurring",
         "multiple", "persistent", "ongoing", "continued", "continuous", "frequent", "high", "low", "medium",
         "critical", "noise", "severity", "security", "sap", "hana", "min", "every", "minutes", "hour", "hours", "daily",
         "detected", "observed", "events", "event", "messages", "message", "log", "logs", "entries", "entry"}
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_./-]{2,}")
MERGE_MIN = 0.6
COMMON_ID_SHARE = 0.05        # identifiers in more than 5% of issue entries aren't distinctive
MAX_DESC = 3


_FAIL = re.compile(r"\b(?:fail\w*|unsuccessful\w*|denied|denial\w*|reject\w*|invalid)\b", re.IGNORECASE)
FAIL_MARK = "__failure"


def _title_tokens(text: str) -> set[str]:
    """Title words, with compounds split ('NON-SHA512' -> non, sha512; 'SSL/TLS' -> ssl, tls).

    Failure words are stop words (so "X failure" and "X errors" merge), but whether a title describes a
    failure is kept as a marker: a failed SYSTEM login and SYSTEM logins are different issues."""
    out = {FAIL_MARK} if _FAIL.search(text or "") else set()
    for w in _WORD.findall(text or ""):
        for part in re.split(r"[-/.]", w.lower()):
            if len(part) >= 3:
                out.add(part)
    return out - _STOP


def _identifiers(text: str) -> set[str]:
    """Distinctive tokens: names with '_' or digits (error names, programs, hosts)."""
    out = set()
    for w in _WORD.findall(text or ""):
        # Compounds are split like title words ('NON-SHA512' -> sha512); upper-case words alone don't count,
        # since whole titles are often written in capitals.
        for part in re.split(r"[-/.]", w.lower()):
            if len(part) >= 5 and ("_" in part or any(c.isdigit() for c in part)):
                out.add(part)
    return out


_SEV_ANY_CASE = re.compile(_SEV.pattern, re.IGNORECASE)
# A severity word that qualifies something else ("HIGH likelihood", "LOW confidence") is not the issue's severity.
_QUALIFIER = re.compile(r"^\s*(?:likelihood|likely|confidence|probability|impact|priority|risk|effort|chance)\b",
                        re.IGNORECASE)


def _severity(text: str, any_case: bool = False) -> str | None:
    """The severity word in text. any_case is for a Severity: field value ("High"); free text needs capitals,
    so a title such as "High CPU usage" is never read as a severity."""
    for m in (_SEV_ANY_CASE if any_case else _SEV).finditer(text or ""):
        if _QUALIFIER.match(text[m.end():]):
            continue
        s = m.group(1).upper()
        return "CRITICAL" if "SCOPE" in s else s
    return None


def parse_issues(section: str) -> list[dict]:
    """Split a detailed_issues section into issues. Tolerates the layouts seen across runs."""
    lines = section.splitlines()
    starts = [i for i, l in enumerate(lines) if _HEADER.match(l)]
    if not starts:                               # fall back to "1. Title" style when the report numbers issues
        starts = _numbered_starts(lines)
    issues = []
    for n, s in enumerate(starts):
        block = lines[s:(starts[n + 1] if n + 1 < len(starts) else len(lines))]
        m = _HEADER.match(block[0]) or _NUMBERED.match(block[0])
        head = (m.group(2) if m else block[0]).strip(" *#—–-:")
        rest = [l for l in block[1:] if not _RULE.match(l)]
        out_of_scope = bool(re.search(r"OUT[ -]OF[ -]SCOPE", "\n".join(block[:4]), re.IGNORECASE))
        sev_in_head = _severity(head)
        title = _SEV.sub("", head) if sev_in_head else head
        title = re.sub(r"^\s*[(\[][^)\]]*[)\]]\s*", "", title.strip(" *#—–-:|"))   # "(downgraded from HIGH ...)"
        title = title.strip(" *#—–-:|()")
        fields, desc, in_desc = {}, [], False
        for l in rest:
            f = _FIELD.match(l)
            if f:
                key = f.group(1).lower().split()[0]
                key = {"recommended": "timeframe"}.get(key, key)
                fields.setdefault(key, f.group(2).strip())
                in_desc = False
                continue
            d = _DESC.match(l)
            if d:
                in_desc = True
                if d.group(1).strip():
                    desc.append(d.group(1).strip())
                continue
            if in_desc and l.strip():
                if re.match(r"^\s*[A-Z][A-Za-z ]{2,30}:\s*$", l):      # next labeled part ("Actual impact:")
                    in_desc = False
                    continue
                desc.append(l.strip(" -*•"))
        # Severity: the field, then the header, then free text in the first lines (never a Confidence or
        # Timeframe field's value).
        free = [l for l in rest[:6] if not _FIELD.match(l)]
        severity = _severity(fields.get("severity", ""), any_case=True) or sev_in_head or _severity("\n".join(free))
        if fields.get("title"):
            title = fields["title"]
        if len(title) < 6 or _LABEL_ONLY.match(title):   # "ISSUE 1 — HIGH" with the title on the next line
            title = next((l.strip(" *#—–-:") for l in rest if l.strip() and not _FIELD.match(l)
                          and not _DESC.match(l)), "")
        title = re.sub(r"^\s*(?:Title|Component|Area|Category|Issue)\s*:\s*", "", title, flags=re.IGNORECASE).strip()
        if len(title) < 6 or _LABEL_ONLY.match(title) or severity is None:
            continue
        issues.append({"title": title[:200], "severity": severity, "out_of_scope": out_of_scope,
                       "confidence": (_severity(fields.get("confidence", "")) or
                                      (fields.get("confidence", "").split() or [None])[0]),
                       "timeframe": fields.get("timeframe", "")[:80] or None,
                       "date_range": fields.get("date", "")[:120] or None,
                       "description": [d[:200] for d in desc[:MAX_DESC]],
                       "match_text": "\n".join([title, *desc]), "text": "\n".join(block)})
    return issues


def _numbered_starts(lines: list[str]) -> list[int]:
    """Start lines of "1. Title" issues: top-level numbered lines whose own lines (up to the next numbered
    line) carry a Severity field, or whose header carries a severity word. Numbered sub-lists inside an issue
    ("Likely root causes: 1. ...") are part of that issue, not issues of their own."""
    numbered = [i for i, l in enumerate(lines) if _NUMBERED.match(l)]
    if not numbered:
        return []
    indent = min(len(lines[i]) - len(lines[i].lstrip()) for i in numbered)
    out = []
    for n, i in enumerate(numbered):
        if len(lines[i]) - len(lines[i].lstrip()) != indent:
            continue                                     # indented deeper: a sub-list
        prev = next((lines[j] for j in range(i - 1, -1, -1) if lines[j].strip()), "")
        if prev.rstrip().endswith(":") and out:
            continue                                     # "Likely root causes:" followed by a list
        end = numbered[n + 1] if n + 1 < len(numbered) else min(len(lines), i + 12)
        own = lines[i + 1:min(end, i + 12)]
        has_field = any((f := _FIELD.match(l)) and f.group(1).lower().startswith("severity") for l in own)
        if has_field or _severity(_NUMBERED.match(lines[i]).group(2)):
            out.append(i)
    return out


def _merge_key(issue: dict) -> tuple[set, set]:
    head = issue["title"] + " " + " ".join(issue["description"][:1])
    return _title_tokens(issue["title"]), _identifiers(head)


def _similar(a, b, common: set) -> float:
    """Title-word overlap (share of the shorter title); a shared distinctive identifier lowers the bar.

    Identifiers that occur in many different issues (host names, SIDs) are in `common` and don't count.
    """
    (ta, ia), (tb, ib) = a, b
    if (FAIL_MARK in ta) != (FAIL_MARK in tb):
        return 0.0                 # one describes a failure, the other doesn't
    ta, tb = ta - {FAIL_MARK}, tb - {FAIL_MARK}
    if not ta or not tb:
        return 0.0
    overlap = len(ta & tb) / min(len(ta), len(tb))
    if (ia & ib) - common and overlap >= 0.3:
        return max(overlap, MERGE_MIN)
    return overlap


async def get_issues(
    workloads: list[str] | str,
    window_start: str,
    window_end: str,
    pattern: str | None = None,
    min_severity: str = "LOW",
    max_issues: int = 40,
    full_coverage: bool = False,
) -> dict:
    """Issues found by every overlapping report, merged across runs, ranked, per workload.

    pattern (regex) is matched against each issue's title and description, not its root causes or impact.
    """
    names = [workloads] if isinstance(workloads, str) else list(workloads or [])
    if not names:
        return build_error(TOOL_NAME, INVALID_INPUT, "workloads is required (one name or a list)")
    if len(names) > 10:
        return build_error(TOOL_NAME, INVALID_INPUT, "at most 10 workloads per call")
    if (min_severity or "").upper() not in SEV_RANK:
        return build_error(TOOL_NAME, INVALID_INPUT, f"min_severity must be one of {', '.join(SEVERITIES)}")
    if not 1 <= max_issues <= 200:
        return build_error(TOOL_NAME, INVALID_INPUT, "max_issues must be 1-200")
    try:
        regex = compile_pattern(pattern)
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    min_rank = SEV_RANK[min_severity.upper()]
    out = {"window_start": window_start, "window_end": window_end, "pattern": pattern,
           "min_severity": min_severity.upper(), "workloads": {}}
    keys: dict = {}
    for given in names:
        try:
            w = catalog.resolve_name(given)
        except (catalog.WorkloadNotFound, ValueError) as e:
            out["workloads"][given] = {"error": "workload_not_found", "message": str(e)}
            continue
        try:
            wr = read_window(w, window_start, window_end, ("analysis",))
        except WindowError as e:
            out["workloads"][w] = {"error": e.code, "message": str(e)}
            continue
        res, keys[w] = _rollup(wr, regex, min_rank, max_issues, full_coverage)
        if w != given:
            res = {"resolved_from": given, **res}
        out["workloads"][w] = res
    if len(keys) > 1:
        # Summaries first: agents read the start of a result most reliably, and clients may truncate the end.
        workloads_out = out.pop("workloads")
        out["cross_system"] = _cross_system(keys)
        out["workloads"] = workloads_out
    out["criteria"] = {
        "source": "the <detailed_issues> section of every analysis report overlapping the window (LLM-written; each "
                  "report saw its run's full logs)",
        "merging": f"issues from different runs are merged when their title words overlap >= {MERGE_MIN} (share of the "
                   "shorter title) or they share distinctive identifiers (error names, programs, hosts); "
                   "merged_titles lists the wording variants",
        "severity": "severity_latest is from the most recent run (by run_start_utc) that reported the issue; "
                    "severity_max is the highest any run gave it; ranking uses the corroborated severity (the highest "
                    "rating at least two reports gave; ranked_as when it differs from severity_max), then runs",
        "counts": "runs = number of reports that listed the issue (mentions, not log events)",
        "cross_system": "issues whose titles match (same rule as merging) in the reports of two or more of the "
                        "requested systems; list them once in a cross-system section",
        "ranking_guidance": "rank issues the reports themselves describe as likely authorized or routine (vulnerability "
                            "scans, automated credential rotation by a technical user) below unexplained findings, and "
                            "mark them 'verify authorization' instead of CRITICAL. An issue with "
                            "severity_max_from_one_report was rated that high by a single report (see "
                            "severity_max_reports and runs): don't rank it first; give the more common rating and "
                            "note that one report rated it higher",
        "next_step": "for summaries across several systems or more than ~2 days, answer from these issues without "
                     "checking each in the logs; offer a log deep dive (search with source='logs' on the issue's "
                     "identifiers and dates) for items the user picks",
    }
    return out


def _merge_clusters(clusters: list[dict], common: set) -> list[dict]:
    """Second pass: greedy first-pass matching can split one issue across clusters. Clusters are taken
    largest first and join a group when their most common title matches the group's representative (the
    largest member's most common title). Representatives are fixed, so merges can't chain A~B~C into one
    cluster of unrelated issues."""
    def rep(c):
        return Counter((frozenset(k[0]), frozenset(k[1])) for _r, _i, k in c["items"]).most_common(1)[0][0]

    groups: list[tuple] = []          # (representative key, cluster)
    for c in sorted(clusters, key=lambda c: -len(c["items"])):
        k = rep(c)
        key = (set(k[0]), set(k[1]))
        target = next((g for g in groups if _similar(key, g[0], common) >= MERGE_MIN), None)
        if target is None:
            groups.append((key, {"items": list(c["items"])}))
        else:
            target[1]["items"].extend(c["items"])
    return [g[1] for g in groups]


NOT_ANALYZED_SHARE = 0.10     # log groups with data in fewer than 10% of the runs that list them


def _not_analyzed(wr) -> dict | None:
    """Log groups that had log lines in few or none of the runs listing them: those areas were (mostly) not
    analyzed, so an answer must not report them as clean."""
    listed, with_data = Counter(), Counter()
    for r in wr.runs:
        for g, v in r["groups"].items():
            listed[g] += 1
            if v["lines"] > 0 or v.get("unknown"):
                with_data[g] += 1
    rows = [{"log_group": g, "runs_with_data": with_data[g], "runs_listing_it": n}
            for g, n in sorted(listed.items()) if with_data[g] < NOT_ANALYZED_SHARE * n]
    if not rows:
        return None
    return {"log_groups": rows,
            "meaning": f"log lines in fewer than {int(NOT_ANALYZED_SHARE * 100)}% of the runs that list the group (no "
                       "logs, or no access): the reports could barely see these areas, so name them and don't report "
                       "them as clean"}


def _system_neutral(ids: set) -> set:
    """Identifiers that can name the same thing on different systems: drop host names, counters and IDs
    (five or more digits), which differ per system anyway."""
    return {i for i in ids if sum(c.isdigit() for c in i) < 5}


def _same_issue_across_systems(a, b) -> bool:
    """Stricter than merging within a system: a distinctive identifier in either title (e.g. RSUSR003) must be
    in the other too, so a check that only one system failed is never attributed to another."""
    ia, ib = _system_neutral(a[1]), _system_neutral(b[1])
    if (ia or ib) and not (ia & ib):
        return False
    return _similar(a, b, set()) >= MERGE_MIN


def _compact_coverage(cov: dict) -> dict:
    """Coverage without the per-group time ranges (not_analyzed names the empty groups). Keeps every verdict:
    complete, partial, runs not read, guidance and run footnotes. full_coverage=True returns the full block."""
    keep = {k: v for k, v in cov.items() if k not in ("gaps", "gap_reasons", "gaps_omitted", "time_with_data")}
    if cov.get("gaps"):
        by_reason = Counter()
        for g in cov["gaps"]:
            by_reason[g["reason"]] += g["log_group_count"]
        keep["gap_log_groups_by_reason"] = dict(by_reason)
        keep["gap_detail"] = "pass full_coverage=true for the time ranges of each gap"
    return keep


def _cross_system(keys: dict) -> list[dict] | None:
    """Issues whose representative titles match across two or more workloads."""
    groups: list[dict] = []
    for w, keyed in keys.items():
        for ks, o in keyed:
            # Any title variant of this issue against any variant of the issues already in the group (one per
            # system, so a group can't absorb several issues of the same system).
            g = next((g for g in groups if w not in g["systems"] and
                      any(_same_issue_across_systems(a, b) for a in ks for b in g["keys"])), None)
            if g is None:
                g = {"keys": [], "title": o["title"], "systems": {}}
                groups.append(g)
            g["keys"].extend(ks)
            g["systems"].setdefault(w, {"severity_max": o["severity_max"], "severity_latest": o["severity_latest"],
                                        "runs": o["runs"]})
    out = [g for g in groups if len(g["systems"]) > 1]
    out.sort(key=lambda g: (-len(g["systems"]),
                            -max(SEV_RANK[v["severity_max"]] for v in g["systems"].values())))
    return [{"title": g["title"], "systems": g["systems"]} for g in out[:80]] or None


def _rollup(wr, regex, min_rank, max_issues, full_coverage=False):
    order = {r["run_id"]: i for i, r in enumerate(wr.runs)}
    clusters: list[dict] = []
    reports, parsed_zero, no_data = 0, [], 0
    found = []
    for r in wr.runs:
        data = wr.get("analysis", r)
        text = (data or {}).get("analysis_text", "") or ""
        if not text:
            continue
        if is_no_data_report(text):
            no_data += 1
            continue
        reports += 1
        section = extract_section(text, "detailed_issues")
        if not section:
            parsed_zero.append(r["run_timestamp"])
            continue
        issues = parse_issues(section)
        if not issues and len(section) > 200:
            parsed_zero.append(r["run_timestamp"])
        for iss in issues:
            if SEV_RANK.get(iss["severity"], 0) < min_rank:
                continue
            if regex is not None and not regex.search(iss["match_text"]):
                continue
            found.append((r, iss, _merge_key(iss)))
    df = Counter(i for _r, _iss, (_t, ids) in found for i in ids)
    common = {i for i, n in df.items() if n > max(3, COMMON_ID_SHARE * len(found))}
    for r, iss, key in found:
        # Compare with each cluster's own members (seed and most recent), never a growing union of words,
        # so one broad cluster can't absorb unrelated issues.
        best, score = None, MERGE_MIN
        for c in clusters:
            s = max(_similar(key, c["seed"], common), _similar(key, c["last"], common))
            if s >= score:
                best, score = c, s
        if best is None:
            best = {"seed": key, "last": key, "items": []}
            clusters.append(best)
        best["last"] = key
        best["items"].append((r, iss, key))
    clusters = _merge_clusters(clusters, common)
    issues_out = []
    for c in clusters:
        items = sorted(((r, i) for r, i, _k in c["items"]), key=lambda t: order[t[0]["run_id"]])
        latest_run, latest = items[-1]
        sev_max = max((i["severity"] for _, i in items), key=lambda s: SEV_RANK[s])
        at_max = len({r["run_id"] for r, i in items if i["severity"] == sev_max})     # distinct reports
        # Ranking uses corroborated severity: the highest rating at least two reports gave. When one report
        # alone gave the top rating, rank by the next rating any report gave (or one level lower if it is the
        # only report). Displayed severities are unchanged; ranked_as shows the difference.
        rank_sev = sev_max
        if at_max == 1:
            others = [i["severity"] for _, i in items if i["severity"] != sev_max]
            rank_sev = (max(others, key=lambda x: SEV_RANK[x]) if others
                        else SEVERITIES[max(SEV_RANK[sev_max] - 1, min(SEV_RANK["LOW"], SEV_RANK[sev_max]))])
        runs = {r["run_id"] for r, _ in items}
        titles = Counter(i["title"] for _, i in items)
        first_iv, last_iv = catalog.interval(items[0][0]), catalog.interval(latest_run)
        o = {
            "title": titles.most_common(1)[0][0],
            "severity_max": sev_max,
            "severity_latest": latest["severity"],
            "severity_max_reports": at_max,
            "ranked_as": rank_sev if rank_sev != sev_max else None,
            "severity_max_from_one_report": True if at_max == 1 and SEV_RANK[sev_max] >= SEV_RANK["HIGH"] else None,
            "out_of_scope_critical": True if any(i["out_of_scope"] for _, i in items) else None,
            "runs": len(runs),
            "severity_counts": dict(Counter(i["severity"] for _, i in items)),
            "first_seen_run": {"run_timestamp": items[0][0]["run_timestamp"],
                               "log_time_range_start": items[0][0]["log_time_range_start"]},
            "last_seen_run": {"run_timestamp": latest_run["run_timestamp"],
                              "log_time_range_end": latest_run["log_time_range_end"]},
            "confidence_latest": latest["confidence"],
            "timeframe_latest": latest["timeframe"],
            "description_latest": latest["description"] or None,
            "merged_titles": [t for t, _ in titles.most_common(3)][1:] or None,
            "title_variants": len(titles) if len(titles) > 3 else None,
            "_keys": [(set(a), set(b)) for a, b in
                      list({(frozenset(k[0]), frozenset(k[1])) for _r, _i, k in c["items"]})[:8]],
            "_rank": (-SEV_RANK[rank_sev], -len(runs), first_iv[0] if first_iv else None),
        }
        issues_out.append({k: v for k, v in o.items() if v is not None})
    issues_out.sort(key=lambda o: o["_rank"][:2])
    keyed = [(o.pop("_keys"), o) for o in issues_out]
    for o in issues_out:
        o.pop("_rank")
    by_sev = Counter(o["severity_max"] for o in issues_out)
    cov = coverage(wr, "analysis")
    res = {
        "not_analyzed": _not_analyzed(wr),
        "reports_read": reports,
        "no_data_reports": no_data,
        "reports_without_parsable_issues": len(parsed_zero) or None,
        "distinct_issues": len(issues_out),
        "issues_by_severity_max": {s: by_sev[s] for s in reversed(SEVERITIES) if by_sev[s]},
        "issues_returned": min(len(issues_out), max_issues),
        "truncated": len(issues_out) > max_issues,
        "issues": issues_out[:max_issues],
        "coverage": cov if full_coverage else _compact_coverage(cov),
    }
    return {k: v for k, v in res.items() if v is not None}, keyed
