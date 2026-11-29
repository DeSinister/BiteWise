"""Persistent usage counters for portfolio / ops visibility."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any

_lock = threading.Lock()

_VISITOR_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

_DEFAULT: dict[str, Any] = {
    "unique_users": 0,
    "total_analyses": 0,
    "visitor_ids": [],
    "first_recorded_at": None,
    "updated_at": None,
}


def stats_file_path(base_dir: str) -> str:
    override = os.environ.get("USAGE_STATS_PATH", "").strip()
    if override:
        return override
    return os.path.join(base_dir, "data", "usage_stats.json")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _load_unlocked(path: str) -> dict[str, Any]:
    if not os.path.isfile(path):
        return dict(_DEFAULT)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return dict(_DEFAULT)
    if not isinstance(data, dict):
        return dict(_DEFAULT)
    merged = dict(_DEFAULT)
    merged.update(data)
    if not isinstance(merged.get("visitor_ids"), list):
        merged["visitor_ids"] = []
    return merged


def _save_unlocked(path: str, data: dict[str, Any]) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp_path, path)


def read_stats(path: str) -> dict[str, Any]:
    with _lock:
        return _load_unlocked(path)


def apply_baseline(data: dict[str, Any]) -> dict[str, Any]:
    """Optional floor for deployed counters (e.g. resume-friendly baseline)."""
    try:
        base_users = int(os.environ.get("STATS_BASELINE_USERS", "0") or 0)
    except ValueError:
        base_users = 0
    try:
        base_analyses = int(os.environ.get("STATS_BASELINE_ANALYSES", "0") or 0)
    except ValueError:
        base_analyses = 0
    out = dict(data)
    out["unique_users"] = max(int(out.get("unique_users") or 0), base_users)
    out["total_analyses"] = max(int(out.get("total_analyses") or 0), base_analyses)
    return out


def public_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Fields safe to expose on a public stats route."""
    boosted = apply_baseline(data)
    return {
        "product": "BiteWise",
        "unique_users": int(boosted.get("unique_users") or 0),
        "total_analyses": int(boosted.get("total_analyses") or 0),
        "tracking_since": boosted.get("first_recorded_at"),
        "last_updated": boosted.get("updated_at"),
    }


def record_visitor(path: str, visitor_id: str) -> tuple[dict[str, Any], bool]:
    """
    Register a visitor id if new. Returns (updated stats, was_new_user).
    """
    visitor_id = (visitor_id or "").strip().lower()
    if not _VISITOR_ID_RE.match(visitor_id):
        return _load_unlocked(path), False

    with _lock:
        data = _load_unlocked(path)
        known = data.get("visitor_ids") or []
        if not isinstance(known, list):
            known = []
        was_new = visitor_id not in known
        if was_new:
            known.append(visitor_id)
            data["visitor_ids"] = known
            data["unique_users"] = int(data.get("unique_users") or 0) + 1
            now = _utc_now_iso()
            if not data.get("first_recorded_at"):
                data["first_recorded_at"] = now
            data["updated_at"] = now
            _save_unlocked(path, data)
        return data, was_new


def record_analysis(path: str) -> dict[str, Any]:
    with _lock:
        data = _load_unlocked(path)
        data["total_analyses"] = int(data.get("total_analyses") or 0) + 1
        now = _utc_now_iso()
        if not data.get("first_recorded_at"):
            data["first_recorded_at"] = now
        data["updated_at"] = now
        _save_unlocked(path, data)
        return data


def is_valid_visitor_id(visitor_id: str | None) -> bool:
    if not visitor_id:
        return False
    return bool(_VISITOR_ID_RE.match(visitor_id.strip()))