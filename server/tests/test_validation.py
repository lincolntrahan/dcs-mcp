# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import pytest

from dcs_mcp.client import DcsError
from dcs_mcp.validation import validate_steps

OK = {"device": 17, "command": 3003, "value": 1}


def test_valid_passthrough():
    s = {**OK, "press_ms": 0, "release_ms": 10000, "release_value": None}
    assert validate_steps([s]) == [s]
    assert validate_steps([{**OK, "value": 0.5, "release_value": 0.25}])[0]["release_value"] == 0.25
    assert "release_value" not in validate_steps([OK])[0]


@pytest.mark.parametrize(
    "steps,msg",
    [
        ([], "non-empty"),
        ("x", "non-empty"),
        ([OK] * 2001, "too many"),
        (["x"], "must be an object"),
        ([{**OK, "device": 0}], "device"),
        ([{**OK, "device": 1.5}], "device"),
        ([{**OK, "device": True}], "device"),
        ([{**OK, "command": -1}], "command"),
        ([{"device": 1, "command": 1}], "value"),
        ([{**OK, "value": "1"}], "value"),
        ([{**OK, "press_ms": -1}], "press_ms"),
        ([{**OK, "release_ms": 10001}], "release_ms"),
        ([{**OK, "press_ms": 1.5}], "press_ms"),
        ([{**OK, "release_value": "0"}], "release_value"),
        ([{**OK, "bogus": 1}], "unknown"),
    ],
)
def test_invalid(steps, msg):
    with pytest.raises(DcsError, match=msg):
        validate_steps(steps)


def test_max_steps_ok():
    assert len(validate_steps([OK] * 2000)) == 2000
