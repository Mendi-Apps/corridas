"""Loading screen rules (web/loading.js → window.LoadingScene).

The loader shows only the visitor's current season and one fixed shoe-wear
level that follows the day of the year (new on 1 Jan, worn on 31 Dec). These
are pure functions, so they're evaluated in Node with a stub DOM: loading.js
exposes them before it looks for the overlay, then returns.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

LOADING_JS = Path(__file__).resolve().parent.parent / "web" / "loading.js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _run(expr: str):
    script = (
        "global.window = {}; global.document = { getElementById: () => null };\n"
        f"require({json.dumps(str(LOADING_JS))});\n"
        "const L = window.LoadingScene;\n"
        f"process.stdout.write(JSON.stringify({expr}));\n"
    )
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _d(y, m, d):
    return f"new Date({y}, {m - 1}, {d}, 12)"


@pytest.mark.parametrize("date,southern,expected", [
    ((2026, 12, 16), True, "summer"),    # Brazil in December
    ((2026, 12, 16), False, "winter"),   # Europe in December
    ((2026, 3, 1), True, "autumn"),
    ((2026, 3, 1), False, "spring"),
    ((2026, 7, 15), True, "winter"),
    ((2026, 7, 15), False, "summer"),
    ((2026, 10, 1), True, "spring"),
    ((2026, 10, 1), False, "autumn"),
])
def test_season_follows_month_and_hemisphere(date, southern, expected):
    assert _run(f"L.seasonFor({_d(*date)}, {json.dumps(southern)})") == expected


@pytest.mark.parametrize("opts,expected", [
    ({"geo": "BR:DF"}, True),
    ({"geo": "US:"}, False),
    ({"geo": "AU:"}, True),
    ({"geo": "PT:", "tz": "America/Sao_Paulo"}, False),   # detected location wins
    ({"janOffset": -60, "julOffset": -120}, False),       # DST in July → north
    ({"janOffset": -660, "julOffset": -600}, True),       # DST in January → south
    ({"tz": "America/Sao_Paulo", "janOffset": 180, "julOffset": 180}, True),
    ({"tz": "Asia/Tokyo", "janOffset": -540, "julOffset": -540}, False),
    ({"tz": "UTC"}, True),                                # unknown → Brazil's
    ({}, True),
])
def test_hemisphere(opts, expected):
    assert _run(f"L.isSouthern({json.dumps(opts)})") is expected


def test_wear_is_new_at_start_and_worn_at_end_of_year():
    vals = _run(
        "[" + ",".join([
            f"L.wearFor({_d(2026, 1, 1)})",
            f"L.wearFor({_d(2026, 7, 2)})",
            f"L.wearFor({_d(2026, 12, 31)})",
            f"L.wearFor({_d(2028, 12, 31)})",   # leap year
        ]) + "]"
    )
    assert vals[0] == 0
    assert 0.49 < vals[1] < 0.51
    assert vals[2] == 1
    assert vals[3] == 1


def test_wear_only_grows_through_the_year():
    vals = _run(
        "Array.from({length: 365}, (_, i) => L.wearFor(new Date(2026, 0, 1 + i, 12)))"
    )
    assert vals == sorted(vals)
    assert all(0 <= v <= 1 for v in vals)


def test_loader_never_animates_the_wear():
    """setProgress is called once, with the day's value — no per-frame aging."""
    src = LOADING_JS.read_text(encoding="utf-8")
    assert src.count("setProgress(") == 1
    assert "ctl.setProgress(wearFor(today))" in src
