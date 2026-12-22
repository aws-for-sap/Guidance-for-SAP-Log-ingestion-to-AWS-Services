# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Run log handler — buffers log records and flushes to workspace S3."""

import logging
import sys
import time


class S3LogHandler(logging.Handler):
    FLUSH_INTERVAL = 1800
    FLUSH_RECORDS = 50000

    def __init__(self, ws_s3, bucket, prefix, run_date, run_timestamp, mode):
        super().__init__()
        self.ws_s3 = ws_s3
        self.bucket = bucket
        self.prefix = prefix
        self.run_date = run_date
        self.run_timestamp = run_timestamp
        self.mode = mode
        self.buffer = []
        self.part_number = 0
        self.last_flush = time.time()

    @property
    def pending_parts(self):
        """Parts written + 1 if the buffer is non-empty (the part about to be written)."""
        return self.part_number + (1 if self.buffer else 0)

    def emit(self, record):
        try:
            if getattr(record, "raw", False):
                self.buffer.append(record.getMessage())
            else:
                self.buffer.append(self.format(record))
            if (len(self.buffer) >= self.FLUSH_RECORDS or
                    time.time() - self.last_flush > self.FLUSH_INTERVAL):
                self._flush_part()
        except Exception:
            self.handleError(record)

    def _flush_part(self):
        if not self.buffer:
            return
        next_part = self.part_number + 1
        key = (f"{self.prefix}/run-logs/{self.run_date}/"
               f"{self.run_timestamp}_{self.mode}_part{next_part:04d}.log")
        body = "\n".join(self.buffer)
        try:
            self.ws_s3.put_object(Bucket=self.bucket, Key=key, Body=body.encode("utf-8"))
            # Only advance on success
            self.part_number = next_part
            self.buffer.clear()
            self.last_flush = time.time()
        except Exception as e:
            # Warn on stderr directly (not through logging — avoids re-entering this handler)
            print(f"WARNING: Failed to flush run log part {key}: {e}", file=sys.stderr)
            # Keep buffer for retry on next flush/finalize.
            # Cap at 2x FLUSH_RECORDS to stay bounded.
            overflow = len(self.buffer) - 2 * self.FLUSH_RECORDS
            if overflow > 0:
                del self.buffer[:overflow]
                print(f"WARNING: Run log buffer overflow — dropped {overflow} oldest lines",
                      file=sys.stderr)

    def finalize(self):
        self._flush_part()
