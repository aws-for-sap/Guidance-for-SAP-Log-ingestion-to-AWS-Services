# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Parser for compressed-log text and analysis report sections.

The format is defined in ai-log-analyst-data-lake-structure-reference.md §5.2. Each value of
compressed_logs_by_group looks like:

    === COMPRESSED LOG TEMPLATES FOR LOG GROUP: <name> ===
    --- CRITICAL / RARE EVENTS (full lines preserved) ---
    [<SEVERITY> | <category>] <explanation>                      kind "rare"
      <raw log line>
      (+ N more occurrences)
    --- ERRORS (aggregated) ---
    [<SEVERITY> | <category>] <explanation>                      kind "aggregated"
      Template: <template>
      Occurrences: <count> | Period: <first seen> to <last seen>
      Param<n>: ...
      Sample Log Lines:
        <raw log line>
    [MULTI-LINE EVENT GROUP] <explanation -> explanation>         kind "multiline"
      Co-occurrences: <count>
      Template sequence:
        -> T<id>: <template>
      Range: <first seen> -> <last seen>
      Sample (one complete event):
        <raw log line>
    --- INFORMATIONAL / OBSERVATIONS ---
    [INFO] <template> - <count> occurrences (<first> to <last>)   kind "oneliner" (any severity label)
    --- FILTERED NOISE (<count> lines) ---
      - <count>x <template>                                       kind "noise"
    === END COMPRESSED LOG TEMPLATES FOR THE LOG GROUP ===

Severity labels are an early classification and any upper-case label is accepted; unknown labels
rank like INFO. Categories are free text up to "]" (e.g. "application/configuration"). Lines that
match no form are counted in ParseStats.unrecognized and never attached to a neighboring entry.
"""

import bisect
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import regex as _regex

SEVERITY_RANK = {"NOISE": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}


def _section_severity(section: str) -> str:
    """Severity implied by the section an unlabeled entry sits in (multi-line groups carry no label)."""
    s = (section or "").upper()
    for word, sev in (("CRITICAL", "CRITICAL"), ("ERROR", "ERROR"), ("WARNING", "WARNING"), ("INFO", "INFO")):
        if word in s:
            return sev
    return "UNCLASSIFIED"


def _split_period(text: str | None) -> tuple[str, str]:
    """'<first> to <last>' -> (first, last); empty, 'N/A' or one-sided text gives empty parts."""
    t = (text or "").strip()
    if " to " in t:
        a, b = t.split(" to ", 1)
        return a.strip(), b.strip()
    return "", ""


def _parse_oneliner(line: str):
    """(label, template, count, first, last) for '[LABEL] <template> - N occurrences (<a> to <b>)', else None."""
    m = _ONELINER_LABEL.match(line)
    if not m:
        return None
    rest = line[m.end():]
    cut = max(0, len(rest) - _TAIL_SCAN)
    t = _ONELINER_TAIL.search(rest, cut)
    if not t:
        return None
    first, last = _split_period(t.group(2))
    return m.group(1), rest[:t.start()].strip(), int(t.group(1).replace(",", "")), first, last

_GROUP_HDR = re.compile(r"^=== COMPRESSED LOG TEMPLATES FOR LOG GROUP: (.+?) ===\s*$")
_BLOCK_HDR = re.compile(r"^\[([A-Z][A-Z0-9_-]*) \| ([^\]]*)\] ?(.*)$")
_MULTI_HDR = re.compile(r"^\[MULTI-LINE EVENT GROUP\] ?(.*)$")
# One-liner tail: " - <count> occurrences (<first> to <last>)", parsed from the end of the line without
# backtracking over the template (a ".*" form backtracks badly on long lines). The period is optional.
_ONELINER_LABEL = re.compile(r"^\[([A-Z][A-Z0-9_-]*)\] ")
_ONELINER_TAIL = re.compile(r" - (\d[\d,]*) occurrences?(?: \(([^()]*)\))?\s*$")
_TAIL_SCAN = 400               # the tail sits in the last few hundred characters of the line
_BARE_HDR = re.compile(r"^\[([A-Z][A-Z0-9_-]*)\] ?(.*)$")
_SECTION_HDR = re.compile(r"^--- (.+?) ---\s*$")
_NOISE_SECTION = re.compile(r"^FILTERED NOISE(?: \((\d+) lines?\))?", re.IGNORECASE)
_NOISE_ENTRY = re.compile(r"^\s*- (\d+)x (.*)$")
_MORE = re.compile(r"^\(\+ ?(\d+) more occurrences?\)$")
_OCCURRENCES = re.compile(r"^Occurrences:\s*(\d[\d,]*)(?:\s*\|\s*Period:(.*))?$")
_CO_OCC = re.compile(r"^Co-occurrences:\s*(\d+)")
_SEQ_ITEM = re.compile(r"^->\s*T\d+:\s*(.*)$")
_META_PARAM = re.compile(r"^(Param\d+|T\d+/P\d+):")
_SAMPLE_HDR = ("Sample Log Lines:", "Sample (one complete event):", "Sample:")

# Raw-line timestamp formats, most specific first.
# ISO and near-ISO times; also "2026-11-03-23:59:31,824" (SAP enqueue server logs use a dash before the time).
_TS_ISO = re.compile(r"(\d{4}-\d{2}-\d{2})[T \-](\d{2}:\d{2}:\d{2})(?:[.,]\d+)?(Z|[+-]\d{2}:?\d{2})?")
_TS_SLASH = re.compile(r"(\d{4})/(\d{2})/(\d{2})_(\d{2}:\d{2}:\d{2})")
_TS_SYSLOG = re.compile(r"^([A-Z][a-z]{2}) +(\d{1,2}) (\d{2}:\d{2}:\d{2})(?:\.\d+)?")
_MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                         "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}
_HOSTNAME = re.compile(r"^[A-Za-z][\w.-]*$")

KINDS = ("rare", "aggregated", "multiline", "oneliner", "noise")


@dataclass
class Block:
    log_group: str
    section: str
    severity: str
    category: str
    description: str
    occurrences: int
    template: str | None = None
    raw_lines: list[str] = field(default_factory=list)
    kind: str = "rare"
    period_start: datetime | None = None     # Period / Range / one-liner span, when the file gives one
    period_end: datetime | None = None
    more_occurrences: int = 0                # "(+ N more occurrences)" on rare events
    templates: list[str] = field(default_factory=list)   # multi-line groups: the template sequence

    @property
    def severity_rank(self) -> int:
        return SEVERITY_RANK.get(self.severity, 1)

    @property
    def is_templated(self) -> bool:
        """True when the block's count belongs to a template, not to its preserved lines."""
        return self.kind != "rare"


@dataclass
class ParseStats:
    blocks: int = 0
    unrecognized: int = 0
    noise_unlisted: int = 0     # FILTERED NOISE (<n> lines) minus the listed "- Nx" entries
    groups: list[str] = field(default_factory=list)


def parse_time(s: str | None) -> datetime | None:
    """ISO-8601 time from a Period/Range field; None when empty or not a time."""
    s = (s or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, OverflowError):     # OverflowError: e.g. 0001-01-01T00:00:00+01:00 is before datetime.min
        return None


def parse_blocks(text: str, default_group: str = "", stats: ParseStats | None = None) -> list[Block]:
    """Split compressed-log text into entries (Block), one per §5.2 entry form.

    Counts: rare = preserved lines + "(+ N more)"; aggregated = Occurrences; multiline =
    Co-occurrences; one-liner and noise = their inline count. Numbers in descriptions such as
    error codes "(300013)" are never read as counts.
    """
    stats = stats if stats is not None else ParseStats()
    blocks: list[Block] = []
    group, section, cur = default_group, "", None
    explicit_occ = None
    mode = ""                      # "", "seq" (template sequence), "sample"
    noise_declared, noise_listed = None, 0

    def close():
        nonlocal cur, explicit_occ, mode
        if cur is not None:
            if cur.kind == "rare":
                # A header with no preserved lines still records one event.
                cur.occurrences = max(len(cur.raw_lines) + cur.more_occurrences, 1)
            elif explicit_occ is not None:
                cur.occurrences = explicit_occ
            else:
                cur.occurrences = max(len(cur.raw_lines), 1)
            if cur.kind == "multiline" and cur.templates and not cur.template:
                cur.template = " -> ".join(cur.templates)
            blocks.append(cur)
            stats.blocks += 1
        cur, explicit_occ, mode = None, None, ""

    def close_noise():
        nonlocal noise_declared, noise_listed
        if noise_declared is not None and noise_declared > noise_listed:
            rest = noise_declared - noise_listed
            stats.noise_unlisted += rest
            blocks.append(Block(group, "FILTERED NOISE", "NOISE", "noise", "Filtered noise not listed by template",
                                rest, template=None, kind="noise"))
            stats.blocks += 1
        noise_declared, noise_listed = None, 0

    # Split on "\n" only. str.splitlines() also splits on \x0b, \x0c, \x1c-\x1e, \x85, U+2028 and U+2029, which
    # log text can hold, and the next piece could then be read as a block header or metadata line.
    for line in text.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]
        m = _GROUP_HDR.match(line)
        if m:
            close(); close_noise()
            group, section = m.group(1).strip(), ""
            stats.groups.append(group)
            continue
        if line.startswith("==="):          # banners, footer, or "=== /group ===" joiners
            close(); close_noise()
            name = line.strip("= ").strip()
            if name.startswith("/"):
                group, section = name, ""
            continue
        if not line.strip():
            continue
        m = _SECTION_HDR.match(line)
        if m:
            close(); close_noise()
            section = m.group(1).strip()
            nm = _NOISE_SECTION.match(section)
            if nm:
                section = "FILTERED NOISE"
                noise_declared = int(nm.group(1)) if nm.group(1) else None
            continue
        if section == "FILTERED NOISE":
            m = _NOISE_ENTRY.match(line)
            if m:
                close()
                n = int(m.group(1))
                noise_listed += n
                blocks.append(Block(group, section, "NOISE", "noise", "", n, template=m.group(2).strip(),
                                    kind="noise"))
                stats.blocks += 1
                continue
        if not line[0].isspace():
            one = _parse_oneliner(line)
            if one:
                close()
                label, template, count, first, last = one
                b = Block(group, section, label, "", "", count, template=template,
                          kind="oneliner", period_start=parse_time(first), period_end=parse_time(last))
                blocks.append(b)
                stats.blocks += 1
                continue
            m = _MULTI_HDR.match(line)
            if m:
                close()
                # Multi-line groups have no label; they sit in the ERRORS or WARNINGS section (spec §5.2).
                cur = Block(group, section, _section_severity(section), "multi_line_group", m.group(1).strip(), 0,
                            kind="multiline")
                continue
            m = _BLOCK_HDR.match(line)
            if m:
                close()
                kind = "aggregated" if section and "aggregated" in section.lower() else "rare"
                cur = Block(group, section, m.group(1), m.group(2).strip(), m.group(3).strip(), 0, kind=kind)
                continue
            m = _BARE_HDR.match(line)
            if m:
                close()
                cur = Block(group, section, m.group(1), "", m.group(2).strip(), 0, kind="rare")
                continue
            # Unindented and unknown: never attach it to the entry above.
            close()
            stats.unrecognized += 1
            continue
        if cur is None:
            stats.unrecognized += 1
            continue
        s = line.strip()
        if s.startswith("Template sequence:"):
            mode = "seq"
            continue
        if mode == "seq":
            m = _SEQ_ITEM.match(s)
            if m:
                cur.templates.append(m.group(1).strip())
                continue
            mode = ""
        m = _MORE.match(s)
        if m:
            cur.more_occurrences += int(m.group(1))
            continue
        m = _OCCURRENCES.match(s)
        if m:
            explicit_occ = int(m.group(1).replace(",", ""))
            cur.kind = "aggregated" if cur.kind == "rare" else cur.kind
            first, last = _split_period(m.group(2))
            cur.period_start, cur.period_end = parse_time(first), parse_time(last)
            continue
        m = _CO_OCC.match(s)
        if m:
            explicit_occ = int(m.group(1))
            continue
        if s.startswith("Range:") and "->" in s:
            first, last = s[len("Range:"):].split("->", 1)
            cur.period_start, cur.period_end = parse_time(first.strip()), parse_time(last.strip())
            continue
        if s.startswith("Template:"):
            cur.template = s[len("Template:"):].strip()
            if cur.kind == "rare":
                cur.kind = "aggregated"
            continue
        if s.startswith(_SAMPLE_HDR):
            mode = "sample"
            continue
        if _META_PARAM.match(s):
            continue
        cur.raw_lines.append(s)
    close(); close_noise()
    return blocks


def line_weights(block: Block) -> list[float]:
    """How many real occurrences each preserved line stands for, aligned with block.raw_lines.

    Rare events: each preserved line is one event, and "(+ N more occurrences)" is spread over
    them. Aggregated templates keep a few samples for many occurrences, so each sample stands
    for occurrences / samples. A multi-line sample is one complete event, so each distinct line
    in it stands for every co-occurrence (repeated lines in the sample get 0). Totals stay exact.
    """
    n = len(block.raw_lines)
    if n == 0:
        return []
    if block.kind == "multiline":
        seen, out = set(), []
        for l in block.raw_lines:
            shape = line_shape(l)
            out.append(0 if shape in seen else block.occurrences)
            seen.add(shape)
        return out
    occ = max(block.occurrences, n)
    base, extra = divmod(occ, n)
    return [base + (1 if i < extra else 0) for i in range(n)]


def block_text(block: Block) -> str:
    return "\n".join(filter(None, [block.description, block.template, *block.templates, *block.raw_lines]))


def block_matches(block: Block, categories: set[str] | None, min_rank: int,
                  pattern: "TimedPattern | None") -> bool:
    if block.severity_rank < min_rank:
        return False
    if categories and block.category not in categories:
        return False
    if pattern is not None and not pattern.search(block_text(block)):
        return False
    return True


def _fmt_time(dt: datetime | None) -> str:
    return dt.isoformat() if dt else ""


def render_block(block: Block, pattern: "TimedPattern | None" = None, max_raw_lines: int | None = None) -> str:
    """Render a block back to text in its own entry form. With a pattern, keep only matching lines."""
    if block.kind == "oneliner":
        return (f"[{block.severity}] {block.template} - {block.occurrences} occurrences "
                f"({_fmt_time(block.period_start)} to {_fmt_time(block.period_end)})")
    if block.kind == "noise":
        return f"[NOISE] - {block.occurrences}x {block.template or block.description}"
    head = (f"[MULTI-LINE EVENT GROUP] {block.description}" if block.kind == "multiline"
            else f"[{block.severity} | {block.category}] {block.description}")
    out = [head]
    if block.kind == "multiline":
        out.append(f"  Co-occurrences: {block.occurrences}")
        out.extend(f"    -> {t}" for t in block.templates)
        if block.period_start or block.period_end:
            out.append(f"  Range: {_fmt_time(block.period_start)} -> {_fmt_time(block.period_end)}")
    else:
        if block.template:
            out.append(f"  Template: {block.template}")
        period = (f" | Period: {_fmt_time(block.period_start)} to {_fmt_time(block.period_end)}"
                  if block.period_start or block.period_end else "")
        out.append(f"  Occurrences: {block.occurrences}{period}")
    lines = block.raw_lines
    if pattern is not None:
        hits = [l for l in lines if pattern.search(l)]
        lines = hits or lines[:1]
    if max_raw_lines is not None and len(lines) > max_raw_lines:
        extra = len(lines) - max_raw_lines
        lines = lines[:max_raw_lines] + [f"... {extra} more line(s)"]
    out.extend(f"    {l}" for l in lines)
    if block.more_occurrences:
        out.append(f"  (+ {block.more_occurrences} more occurrences)")
    return "\n".join(out)


def extract_timestamp(line: str, default_year: int) -> datetime | None:
    """Find the first timestamp in a raw log line (UTC assumed when no offset)."""
    m = _TS_SYSLOG.match(line)
    if m and m.group(1) in _MONTHS:
        try:
            return datetime(default_year, _MONTHS[m.group(1)], int(m.group(2)),
                            *map(int, m.group(3).split(":")), tzinfo=timezone.utc)
        except ValueError:
            return None
    m = _TS_ISO.search(line)
    if m:
        try:
            dt = datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}")
        except ValueError:
            return None
        tz = m.group(3)
        if tz and tz != "Z":
            tz = tz if ":" in tz else f"{tz[:3]}:{tz[3:]}"
            try:
                return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}{tz}").astimezone(timezone.utc)
            except OverflowError:   # e.g. 0001-01-01T00:00:00+01:00 is before datetime.min in UTC
                return None
            except ValueError:
                pass
        return dt.replace(tzinfo=timezone.utc)
    m = _TS_SLASH.search(line)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                            *map(int, m.group(4).split(":")), tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def extract_host(line: str) -> str | None:
    """Host token that follows a leading ISO or syslog timestamp, if any."""
    m = _TS_SYSLOG.match(line)
    if not m:
        m = _TS_ISO.match(line)
    if not m:
        return None
    rest = line[m.end():].split()
    return rest[0] if rest and _HOSTNAME.match(rest[0]) and not rest[0][0].isdigit() else None


# --- Analysis report sections (§4.2) ---

REPORT_SECTIONS = ("significant_observations", "detailed_issues", "follow_up_worklist",
                   "benign_entries", "footnotes")
NO_DATA_MARKER = "No log lines were found"


def extract_section(text: str, section: str) -> str | None:
    """Return the body of <section>...</section>, or None if the tag is absent.

    An unclosed section (truncated report) runs to the next known section tag or the end.
    """
    start = text.find(f"<{section}>")
    if start < 0:
        return None
    start += len(section) + 2
    end = text.find(f"</{section}>", start)
    if end < 0:
        nxt = [text.find(f"<{s}>", start) for s in REPORT_SECTIONS]
        nxt = [p for p in nxt if p >= 0]
        end = min(nxt) if nxt else len(text)
    return text[start:end].strip()


def sections_present(text: str) -> list[str]:
    return [s for s in REPORT_SECTIONS if f"<{s}>" in text]


def section_starts(text: str) -> list[tuple[int, str]]:
    """Sorted (position, section) of every section opening tag in a report, for section_at()."""
    out = []
    for s in REPORT_SECTIONS:
        tag, i = f"<{s}>", 0
        while (i := text.find(tag, i)) != -1:
            out.append((i, s))
            i += len(tag)
    return sorted(out)


def section_at(text: str, pos: int, starts: list[tuple[int, str]] | None = None) -> str | None:
    """Name of the report section containing character position pos (the last tag opened before pos).

    Pass starts=section_starts(text) when looking up many positions in the same text."""
    starts = section_starts(text) if starts is None else starts
    k = bisect.bisect_left(starts, (pos, "")) - 1
    return starts[k][1] if k >= 0 else None


def is_no_data_report(text: str) -> bool:
    """§4.3: a run with no log lines writes a short plain-text report instead of <analysis>."""
    return NO_DATA_MARKER in text and "<analysis>" not in text


_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_SHAPE_TS = re.compile(
    r"\d{4}[-/]\d{2}[-/]\d{2}[T _\-]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
    # Text dates anywhere in a line ("Thu Nov 05 01:08:03 2026", "Nov 5 01:08:03.123"): the weekday and month
    # words would otherwise make the same message on another day a different message.
    r"|\b(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),? +)?" + _MON + r" +\d{1,2},? +\d{2}:\d{2}:\d{2}(?:\.\d+)?(?: +\d{4})?\b"
    r"|\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),? +\d{1,2} +" + _MON + r" +\d{4}\b")
# UUIDs first: the generic hex rule would otherwise mask only their first 8 characters.
_SHAPE_HEX = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}\b|\b(?:0x)?[0-9a-fA-F]{8,}\b")
_SHAPE_NUM = re.compile(r"\d+")
_SHAPE_WS = re.compile(r"\s+")


def line_shape(line: str) -> str:
    """Line with timestamps, ids and numbers masked and whitespace collapsed, so repeats share a key."""
    s = _SHAPE_TS.sub("<T>", line)
    s = _SHAPE_HEX.sub("<H>", s)
    s = _SHAPE_NUM.sub("#", s)
    return _SHAPE_WS.sub(" ", s).strip()


def looks_like_table_row(line: str) -> bool:
    """True for delimiter-heavy rows (CSV/semicolon tables) that are rarely the event itself.

    Only used to order results; counts never depend on it.
    """
    return line.count('";"') >= 4 or line.count(";") >= 8


def split_alternatives(pattern: str) -> list[str]:
    """Top-level alternatives of a regex: "a|b(c|d)|[x|y]" -> ["a", "b(c|d)", "[x|y]"]."""
    terms, depth, in_class, start, i = [], 0, False, 0, 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif ch == "|" and depth == 0:
            terms.append(pattern[start:i])
            start = i + 1
        i += 1
    terms.append(pattern[start:])
    return [t for t in terms if t.strip()]


try:                                   # Python 3.11+
    from re import _parser as _sre_parse, _constants as _sre_const
except ImportError:                    # Python 3.10
    import sre_parse as _sre_parse
    import sre_constants as _sre_const

_REPEATS = {_sre_const.MAX_REPEAT, _sre_const.MIN_REPEAT}


def _nested_repeat(items, inside: bool = False) -> bool:
    """True if an open-ended repeat contains another variable-length repeat, e.g. (a+)+ or (\\w+\\s?)*.

    Python's re backtracks, so such patterns can take exponential time on a non-matching line. This check is a
    heuristic: it does not catch every slow pattern (for example overlapping alternatives such as (a|a)*b or
    (a|aa)+, or atomic groups and possessive repeats, which it does not inspect). TimedPattern is the backstop:
    it stops any single match after _MATCH_TIMEOUT_S seconds."""
    for op, av in items:
        if op in _REPEATS:
            lo, hi, sub = av
            variable = hi != lo
            if inside and variable:
                return True
            open_ended = hi == _sre_const.MAXREPEAT or hi > 50
            if _nested_repeat(sub, inside or open_ended):
                return True
        elif op == _sre_const.SUBPATTERN:
            if _nested_repeat(av[-1], inside):
                return True
        elif op == _sre_const.BRANCH:
            if any(_nested_repeat(b, inside) for b in av[1]):
                return True
        elif op in (_sre_const.ASSERT, _sre_const.ASSERT_NOT):
            if _nested_repeat(av[1], inside):
                return True
    return False


# One search call may run this long. The regex module stops the match and raises TimeoutError, and with
# concurrent=True it releases the GIL while it matches, so a slow pattern doesn't stall the other sessions.
_MATCH_TIMEOUT_S = 2.0


class TimedPattern:
    """A compiled case-insensitive pattern whose search() gives up after _MATCH_TIMEOUT_S seconds.

    Only search() is used on user patterns. A timeout raises ValueError, which ends the tool call with a message."""

    __slots__ = ("pattern", "_compiled")

    def __init__(self, pattern: str):
        self.pattern = pattern
        self._compiled = _regex.compile(pattern, _regex.IGNORECASE)

    def search(self, text: str):
        try:
            return self._compiled.search(text, timeout=_MATCH_TIMEOUT_S, concurrent=True)
        except TimeoutError:
            raise ValueError(f"Pattern '{self.pattern}' took longer than {_MATCH_TIMEOUT_S:g} seconds to match a "
                             "line and was stopped. Rewrite it with fewer repeats or alternatives, for example "
                             "'restart|reboot'.") from None


def compile_pattern(pattern: str | None) -> TimedPattern | None:
    """Case-insensitive regex. Raises ValueError with a readable message when invalid or unsafe."""
    if not pattern:
        return None
    if len(pattern) > 500:
        raise ValueError("pattern is longer than 500 characters")
    try:
        compiled = TimedPattern(pattern)
    except _regex.error as e:
        raise ValueError(f"Invalid regex pattern '{pattern}': {e}") from e
    try:
        parsed = _sre_parse.parse(pattern, re.IGNORECASE)
    except (re.error, OverflowError, RecursionError):
        parsed = None          # syntax that only the regex module accepts: the match timeout is the only limit
    if parsed is not None and _nested_repeat(list(parsed)):
        raise ValueError(f"Pattern '{pattern}' repeats a group that itself contains an open-ended repeat (for "
                         "example (a+)+ or (\\w+\\s?)*), which can take exponential time on long lines. Rewrite it "
                         "without the nested repeat, for example as alternatives: 'restart|reboot'.")
    return compiled
