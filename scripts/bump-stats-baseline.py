#!/usr/bin/env python3
"""Refresh data/usage_stats.baseline.json from live stats (commit after production milestones)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BASELINE = os.path.join(ROOT, "data", "usage_stats.baseline.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="Bump committed stats baseline from /api/stat")
    parser.add_argument(
        "--url",
        default=os.environ.get("BITEWISE_STATS_URL", "https://bitewise-min.onrender.com/api/stat"),
    )
    args = parser.parse_args()
    with urllib.request.urlopen(args.url, timeout=30) as resp:
        snap = json.load(resp)
    floor = {
        "unique_users": snap.get("unique_users", snap.get("unique_visitors", 0)),
        "total_analyses": snap.get("total_analyses", snap.get("completed_analyses", 0)),
        "profile_product_finds": snap.get("profile_product_finds", 0),
        "off_searches": snap.get("off_searches", 0),
        "first_recorded_at": snap.get("tracking_since"),
    }
    existing = {}
    if os.path.isfile(BASELINE):
        with open(BASELINE, encoding="utf-8") as fh:
            existing = json.load(fh)
    for key in ("unique_users", "total_analyses", "profile_product_finds", "off_searches"):
        floor[key] = max(int(floor.get(key) or 0), int(existing.get(key) or 0))
    os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
    with open(BASELINE, "w", encoding="utf-8") as fh:
        json.dump(floor, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(f"Wrote {BASELINE}")
    print(json.dumps(floor, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())