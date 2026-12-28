"""Unit tests for AI manga panel layout payload validation."""

from __future__ import annotations

import pytest

from app.db.manga_panels import validate_panel_layout_payload


def test_validate_panel_layout_payload_accepts_valid_schema() -> None:
    raw = {
        "version": 1,
        "slug_url": "3595--kimetsu-no-yaiba",
        "direction": "rtl",
        "model": "ragavsachdeva/magi",
        "chapters": {
            "1:1": {
                "1": [[0.51234, 0.02, 0.46, 0.45], [0.02, 0.02, 0.46, 0.45]],
                "2": [[0.0, 0.0, 1.0, 1.0]],
            },
            "23:205.6": {
                "1": [[0.1, 0.1, 0.8, 0.8]],
            },
        },
    }
    parsed = validate_panel_layout_payload(raw)
    assert parsed.slug_url == "3595--kimetsu-no-yaiba"
    assert parsed.direction == "rtl"
    assert parsed.model_name == "ragavsachdeva/magi"
    assert len(parsed.chapters) == 2
    vol, num, pages, page_cnt, panel_cnt = parsed.chapters[0]
    assert (vol, num, page_cnt, panel_cnt) == ("1", "1", 2, 3)
    assert pages["1"][0] == [0.5123, 0.02, 0.46, 0.45]


def test_validate_panel_layout_payload_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError, match="версия"):
        validate_panel_layout_payload({"version": 99, "slug_url": "1--a", "chapters": {"1:1": {}}})

    with pytest.raises(ValueError, match="direction"):
        validate_panel_layout_payload(
            {"version": 1, "slug_url": "1--a", "direction": "up", "chapters": {"1:1": {"1": []}}}
        )

    with pytest.raises(ValueError, match="ключ главы"):
        validate_panel_layout_payload(
            {"version": 1, "slug_url": "1--a", "chapters": {"badkey": {"1": [[0, 0, 1, 1]]}}}
        )

    with pytest.raises(ValueError, match="вне диапазона"):
        validate_panel_layout_payload(
            {"version": 1, "slug_url": "1--a", "chapters": {"1:1": {"1": [[-0.1, 0, 0.5, 0.5]]}}}
        )
