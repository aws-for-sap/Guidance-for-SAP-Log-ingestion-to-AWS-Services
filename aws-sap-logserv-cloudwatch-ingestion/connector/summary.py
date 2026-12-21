# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Summary report printing."""

import logging
import sys
from datetime import datetime, timezone

summary_log = logging.getLogger("logserv-cw-connector.summary")
summary_log.propagate = False
summary_log.setLevel(logging.INFO)

# Guard: add the stdout handler only once (module reload / test re-import safety)
if not summary_log.handlers:
    _stdout_handler = logging.StreamHandler(sys.stdout)
    _stdout_handler.setFormatter(logging.Formatter("%(message)s"))
    summary_log.addHandler(_stdout_handler)


def _out(text=""):
    summary_log.info(text, extra={"raw": True})


def print_summary(args, keys, counters, all_events, samples, all_batches, live_stats,
                  created_groups, created_streams, file_counts=None,
                  created_this_run=None, created_streams_this_run=None):
    def ts_fmt(ms):
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")

    _out()
    _out("=== Processing Summary ===")
    _out(f"Mode:          {args.mode}")
    _out(f"Datetime range: {args.start_datetime} to {args.end_datetime} (UTC)")

    files_label = f"{len(keys)}"
    if file_counts:
        parts = []
        for ext, count in sorted(file_counts.items()):
            parts.append(f"{count} {ext.lstrip('.')}")
        files_label += f"  ({', '.join(parts)})"
    _out()
    _out(f"S3 files found:      {files_label}")
    files_note = f"  (--max-files {args.max_files})" if args.max_files else ""
    _out(f"S3 files processed:  {len(keys)}{files_note}")
    _out()
    _out(f"Records parsed:      {counters['parsed']}"
         + (f"  (--max-records {args.max_records})" if args.max_records else ""))
    _out(f"Records malformed:   {counters['malformed']}")
    _out(f"Records expired:     {counters['expired']}   (timestamp older than 14 days)")
    _out(f"Records future:      {counters['future']}   (timestamp more than 2h ahead)")
    _out(f"Records oversized:   {counters['oversized']}   (message exceeds 1 MB)")
    _out(f"Records accepted:    {counters['accepted']}")
    sk_pre = counters.get('skipped_pre_creation', 0)
    sk_new = counters.get('skipped_new_group', 0)
    _out(f"Records skipped:     {sk_pre}   (older than an existing log group)")
    if args.mode in ("dry-run", "preview"):
        _out(f"Records skipped:     {sk_new}   (would be older than a new log group)")
    else:
        _out(f"Records skipped:     {sk_new}   (older than a log group created this run)")
    if args.mode == "live":
        written = counters['accepted'] - sk_pre - sk_new
        _out(f"Records written:     {written}")
    if counters.get("sid_fallbacks"):
        _out(f"SID fallbacks:       {counters['sid_fallbacks']}   (used 'no-sid')")

    from connector.routing import unmapped_groups
    if unmapped_groups:
        _out(f"Unmapped groups:     {len(unmapped_groups)}   (routed to default)")
        for gk in sorted(unmapped_groups):
            _out(f"  - {gk}")

    if all_events:
        _out()
        _out(f"{'Log Group':<55} {'Stream':<20} {'Events':>7}  {'Oldest':<20} {'Newest':<20}")
        total = 0
        for (lg, ls), evts in sorted(all_events.items()):
            oldest = ts_fmt(min(e[0] for e in evts))
            newest = ts_fmt(max(e[0] for e in evts))
            count = len(evts)
            total += count
            _out(f"  {lg:<53} {ls:<20} {count:>7}  {oldest:<20} {newest:<20}")
        _out(f"{'':>76} {'---':>7}")
        _out(f"{'Total:':>76} {total:>7}")

    if args.mode in ("preview", "live"):
        total_bytes = sum(b[3] for b in all_batches)
        _out()
        _out(f"Estimated batches:   {len(all_batches)}")
        _out(f"Estimated payload:   {total_bytes / 1_048_576:.1f} MB")

    if args.mode == "preview" and samples:
        _out()
        _out("--- Sample Events ---")
        for (lg, ls), slist in sorted(samples.items()):
            _out()
            _out(f"  {lg}  →  {ls}")
            for s in slist:
                _out(f"    {ts_fmt(s['timestamp_ms'])}  {s['message']}")

    if args.mode == "live" and live_stats:
        _out()
        _out(f"Batches sent:        {live_stats['sent']}")
        _out(f"Batches failed:      {live_stats['failed']}")
        _out(f"Server rejections:   {live_stats['server_rejections']}   "
             "(too-old or too-new per API response)")
        newly = len(created_this_run) if created_this_run else 0
        _out(f"Log groups written:  {len(created_groups)}  ({newly} new, {len(created_groups) - newly} existing)")
        newly_streams = len(created_streams_this_run) if created_streams_this_run else 0
        _out(f"Log streams written: {len(created_streams)}  ({newly_streams} new, {len(created_streams) - newly_streams} existing)")

    _out()
