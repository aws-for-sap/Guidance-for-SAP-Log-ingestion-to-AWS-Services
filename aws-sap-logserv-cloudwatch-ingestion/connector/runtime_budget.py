# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Runtime budget — monotonic deadline with safety fraction."""

import time


class RuntimeBudget:
    """Track a time budget and signal when to stop.

    If max_runtime_seconds is 0 or None, the budget is unlimited (should_stop
    always returns False).
    """

    def __init__(self, t0_monotonic, max_runtime_seconds, safety_fraction=0.90):
        self._t0 = t0_monotonic
        if max_runtime_seconds:
            self._deadline = t0_monotonic + max_runtime_seconds * safety_fraction
        else:
            self._deadline = None

    def should_stop(self):
        if self._deadline is None:
            return False
        return time.monotonic() >= self._deadline

    def remaining_seconds(self):
        if self._deadline is None:
            return None
        return max(0.0, self._deadline - time.monotonic())
