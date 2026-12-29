"""Behavioral Node.js tests for manga-reader.js loading recovery & resilience.

Verifies stalled-image watchdogs, silent auto-retries, broken-cache recovery, stale
preload cancellation, and seamless webtoon fetch timeout/retry under a fake DOM/clock.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _ROOT / "app" / "static" / "js" / "manga-reader.js"
_HARNESS = _ROOT / "tests" / "js" / "manga_reader_loading_harness.mjs"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")


@cache
def _results() -> dict[str, Any]:
    completed = subprocess.run(
        ["node", str(_HARNESS), str(_SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    return json.loads(completed.stdout)


def test_stalled_page_auto_retries_and_clears_spinner() -> None:
    res = _results()["stalled"]
    assert res["loadingBeforeTimeout"] is True
    assert len(res["stalledSrcs"]) == 2
    assert res["stalledSrcs"][1].endswith("?retry=1")
    assert res["loadingAfterRetry"] is False
    assert res["errorAfterRetry"] is False


def test_failing_page_shows_error_after_auto_retries_and_recovers_on_manual_click() -> None:
    res = _results()["failAndManualRetry"]
    assert res["errorShownAfterAutoRetries"] is True
    assert res["recoveredOnManualRetry"] is True
    assert res["failSrcs"][-1].endswith("?retry=3")


def test_broken_cached_image_recovers_instead_of_infinite_loading() -> None:
    res = _results()["brokenCache"]
    assert len(res["brokenSrcs"]) == 2
    assert res["brokenSrcs"][1].endswith("?retry=1")
    assert res["brokenRecovered"] is True


def test_rapid_page_jump_aborts_stale_in_flight_preloads() -> None:
    res = _results()["preloadAbort"]
    assert res["initialPreloads"] == 2
    assert res["abortedStalePreloads"] == 2


def test_stalled_seamless_chapter_fetch_times_out_retries_and_appends() -> None:
    res = _results()["seamlessRecovery"]
    assert res["seamlessSpinnerShown"] is True
    assert res["fetchCalls"] == 2
    assert res["seamlessSpinnerCleared"] is True
    # Initial 2 pages + 1 chapter divider + 1 page from next chapter = 4 elements
    assert res["webtoonChildrenAfterSeamless"] == 4
