"""Per-pass metrics archive for the ARS survey.

The hash-chained journal (ars_journal.jsonl) records only flag strings
per pass -- "usgs_seismic flag=False" -- which is enough for the
reporting channel but destroys the numbers. The Heimdall Phase II
correlation engine needs the numbers themselves: a time series per
channel, pass after pass.

This module is that archive: one JSON record per channel reading,
grouped by a per-pass id, appended by the survey command. It is
deliberately separate from the journal: the journal stays exactly as
it is (hash chain, flag strings, reporting channel untouched), and
the archive carries the full metrics for analysis. Simulated readings
never enter the archive -- same rule as the transient registry.

Archive record: {"pass_id", "timestamp_utc", "channel", "metrics",
"anomaly_flag", "offline"}. Records are appended in survey order, so
pass order is file order. A pass is the set of records sharing a
pass_id.
"""

from __future__ import annotations

import json
import os
from typing import Any, Sequence

from .channels import ChannelReading

DEFAULT_PATH = os.path.join(os.path.dirname(__file__),
                            "metrics_archive.jsonl")
DEFAULT_PATH = os.path.abspath(DEFAULT_PATH)


def append_readings(readings: Sequence[ChannelReading], pass_id: str,
                    path: str = DEFAULT_PATH) -> int:
    """Append one record per reading. Returns the number written."""
    n = 0
    with open(path, "a", encoding="utf-8") as fh:
        for r in readings:
            fh.write(json.dumps({
                "pass_id": pass_id,
                "timestamp_utc": r.timestamp_utc,
                "channel": r.channel,
                "metrics": r.metrics,
                "anomaly_flag": bool(r.anomaly_flag),
                "offline": bool(r.offline),
            }, sort_keys=True) + "\n")
            n += 1
    return n


def read_records(path: str = DEFAULT_PATH) -> list[dict[str, Any]]:
    """All archive records in file order. Missing file -> empty list."""
    if not os.path.exists(path):
        return []
    out: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn line never kills the whole archive
    return out


def read_passes(path: str = DEFAULT_PATH) -> list[dict[str, Any]]:
    """Records grouped into passes, in first-seen order.

    Each pass: {"pass_id", "timestamp_utc" (first record's),
    "readings": {channel: record}}.
    """
    passes: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for rec in read_records(path):
        pid = rec.get("pass_id", "?")
        if pid not in by_id:
            by_id[pid] = {"pass_id": pid,
                          "timestamp_utc": rec.get("timestamp_utc"),
                          "readings": {}}
            passes.append(by_id[pid])
        by_id[pid]["readings"][rec["channel"]] = rec
    return passes
