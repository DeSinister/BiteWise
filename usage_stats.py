"""Persistent usage counters for portfolio / ops visibility."""

from __future__ import annotations

import fcntl
import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

_lock = threading.Lock()
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__)))

_VISITOR_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

_COUNTER_KEYS = (
    "unique_users",
    "total_analyses",
    "profile_product_finds",
    "off_searches",
)

_DEFAULT: dict[str, Any] = {
    "unique_users": 0,
    "total_analyses": 0,
    "profile_product_finds": 0,
    "off_searches": 0,
    "visitor_ids": [],
    "first_recorded_at": None,
    "updated_at": None,
}


def configure(*, repo_root: str | None = None) -> None:
    """Set app root so baseline.json is found when stats live on a Render disk."""
    global _REPO_ROOT
    if repo_root:
        _REPO_ROOT = os.path.abspath(repo_root)


def stats_file_path(base_dir: str) -> str:
    override = os.environ.get("USAGE_STATS_PATH", "").strip()
    if override:
        return override
    if os.environ.get("RENDER") == "true" and os.path.isdir("/var/data"):
        return "/var/data/usage_stats.json"
    return os.path.join(base_dir, "data", "usage_stats.json")


def baseline_file_path() -> str:
    override = os.environ.get("STATS_BASELINE_PATH", "").strip()
    if override:
        return override
    return os.path.join(_REPO_ROOT, "data", "usage_stats.baseline.json")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def _file_lock(path: str):
    lock_path = f"{path}.lock"
    directory = os.path.dirname(lock_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(lock_path, "a", encoding="utf-8") as lock_fd:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)


def _load_json_file(path: str) -> dict[str, Any] | None:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _apply_floor(data: dict[str, Any], floor: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    for key in _COUNTER_KEYS:
        out[key] = max(int(out.get(key) or 0), int(floor.get(key) or 0))
    a = out.get("first_recorded_at")
    b = floor.get("first_recorded_at")
    if b and (not a or str(b) < str(a)):
        out["first_recorded_at"] = b
    if int(out.get("unique_users") or 0) < len(out.get("visitor_ids") or []):
        out["unique_users"] = len(out["visitor_ids"])
    return out


def _load_unlocked(path: str) -> dict[str, Any]:
    merged = dict(_DEFAULT)
    live = _load_json_file(path)
    if live:
        merged.update(live)
    if not isinstance(merged.get("visitor_ids"), list):
        merged["visitor_ids"] = []

    baseline = _load_json_file(baseline_file_path())
    if baseline:
        merged = _apply_floor(merged, baseline)

    try:
        base_users = int(os.environ.get("STATS_BASELINE_USERS", "0") or 0)
    except ValueError:
        base_users = 0
    try:
        base_analyses = int(os.environ.get("STATS_BASELINE_ANALYSES", "0") or 0)
    except ValueError:
        base_analyses = 0
    env_floor = {
        "unique_users": base_users,
        "total_analyses": base_analyses,
    }
    merged = _apply_floor(merged, env_floor)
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
        with _file_lock(path):
            return _load_unlocked(path)


def apply_baseline(data: dict[str, Any]) -> dict[str, Any]:
    """Apply env + committed baseline floors (same as load merge)."""
    out = dict(_DEFAULT)
    out.update(data or {})
    baseline = _load_json_file(baseline_file_path()) or {}
    out = _apply_floor(out, baseline)
    try:
        env_floor = {
            "unique_users": int(os.environ.get("STATS_BASELINE_USERS", "0") or 0),
            "total_analyses": int(os.environ.get("STATS_BASELINE_ANALYSES", "0") or 0),
        }
    except ValueError:
        env_floor = {"unique_users": 0, "total_analyses": 0}
    return _apply_floor(out, env_floor)


def public_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Fields safe to expose on a public stats route."""
    boosted = apply_baseline(data)
    return {
        "product": "BiteWise",
        "unique_users": int(boosted.get("unique_users") or 0),
        "unique_visitors": int(boosted.get("unique_users") or 0),
        "total_analyses": int(boosted.get("total_analyses") or 0),
        "completed_analyses": int(boosted.get("total_analyses") or 0),
        "profile_product_finds": int(boosted.get("profile_product_finds") or 0),
        "off_searches": int(boosted.get("off_searches") or 0),
        "tracking_since": boosted.get("first_recorded_at"),
        "last_updated": boosted.get("updated_at"),
        "notes": {
            "unique_visitors": "Distinct browsers (cookie), floored across deploys.",
            "completed_analyses": "Successful POST /upload reports with scores.",
            "profile_product_finds": "Find-food-products flows that returned verified Open Food Facts hits.",
            "off_searches": "Open Food Facts name searches (including rewrites).",
        },
    }


def _mutate(path: str, mutator) -> dict[str, Any]:
    with _lock:
        with _file_lock(path):
            data = _load_unlocked(path)
            data = mutator(data)
            _save_unlocked(path, data)
            return data


def record_visitor(path: str, visitor_id: str) -> tuple[dict[str, Any], bool]:
    visitor_id = (visitor_id or "").strip().lower()
    if not _VISITOR_ID_RE.match(visitor_id):
        with _lock:
            with _file_lock(path):
                return _load_unlocked(path), False

    was_new = False

    def mut(data: dict[str, Any]) -> dict[str, Any]:
        nonlocal was_new
        known = data.get("visitor_ids") or []
        if not isinstance(known, list):
            known = []
        was_new = visitor_id not in known
        if was_new:
            known.append(visitor_id)
            data["visitor_ids"] = known
            data["unique_users"] = max(int(data.get("unique_users") or 0), len(known))
            now = _utc_now_iso()
            if not data.get("first_recorded_at"):
                data["first_recorded_at"] = now
            data["updated_at"] = now
        return data

    data = _mutate(path, mut)
    return data, was_new


def record_analysis(path: str) -> dict[str, Any]:
    def mut(data: dict[str, Any]) -> dict[str, Any]:
        data["total_analyses"] = int(data.get("total_analyses") or 0) + 1
        now = _utc_now_iso()
        if not data.get("first_recorded_at"):
            data["first_recorded_at"] = now
        data["updated_at"] = now
        return data

    return _mutate(path, mut)


def record_profile_product_finds(path: str, count: int = 1) -> dict[str, Any]:
    if count <= 0:
        return read_stats(path)

    def mut(data: dict[str, Any]) -> dict[str, Any]:
        data["profile_product_finds"] = int(data.get("profile_product_finds") or 0) + 1
        now = _utc_now_iso()
        if not data.get("first_recorded_at"):
            data["first_recorded_at"] = now
        data["updated_at"] = now
        return data

    return _mutate(path, mut)


def record_off_search(path: str) -> dict[str, Any]:
    def mut(data: dict[str, Any]) -> dict[str, Any]:
        data["off_searches"] = int(data.get("off_searches") or 0) + 1
        now = _utc_now_iso()
        if not data.get("first_recorded_at"):
            data["first_recorded_at"] = now
        data["updated_at"] = now
        return data

    return _mutate(path, mut)


def is_valid_visitor_id(visitor_id: str | None) -> bool:
    if not visitor_id:
        return False
    return bool(_VISITOR_ID_RE.match(visitor_id.strip()))