# SPDX-License-Identifier: GPL-3.0-or-later
"""Client-side validation of enter_keypresses input (mirrors docs/protocol.md click_sequence)."""

from __future__ import annotations

from typing import Any

from .client import DcsError

MAX_STEPS = 2000
MAX_MS = 10000
_MS_FIELDS = ("press_ms", "release_ms")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def validate_steps(steps: Any) -> list[dict[str, Any]]:
    if not isinstance(steps, list) or not steps:
        raise DcsError("steps must be a non-empty list")
    if len(steps) > MAX_STEPS:
        raise DcsError(f"too many steps: {len(steps)} (max {MAX_STEPS}); split into several jobs")
    out: list[dict[str, Any]] = []
    for i, s in enumerate(steps):
        where = f"steps[{i}]"
        if not isinstance(s, dict):
            raise DcsError(f"{where} must be an object")
        for key in ("device", "command"):
            if not _is_int(s.get(key)) or s[key] <= 0:
                raise DcsError(f"{where}.{key} must be a positive integer, got {s.get(key)!r}")
        if not _is_num(s.get("value")):
            raise DcsError(f"{where}.value must be a number, got {s.get('value')!r}")
        step: dict[str, Any] = {"device": s["device"], "command": s["command"], "value": s["value"]}
        for key in _MS_FIELDS:
            if s.get(key) is not None:
                v = s[key]
                if not _is_int(v) or not 0 <= v <= MAX_MS:
                    raise DcsError(f"{where}.{key} must be an integer 0-{MAX_MS}, got {v!r}")
                step[key] = v
        if "release_value" in s:
            rv = s["release_value"]
            if rv is not None and not _is_num(rv):
                raise DcsError(f"{where}.release_value must be a number or null, got {rv!r}")
            step["release_value"] = rv  # explicit null means "do not release"
        unknown = set(s) - {"device", "command", "value", "press_ms", "release_ms", "release_value"}
        if unknown:
            raise DcsError(f"{where} has unknown fields: {sorted(unknown)}")
        out.append(step)
    return out
