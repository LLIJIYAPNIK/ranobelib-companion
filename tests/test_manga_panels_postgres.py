"""Postgres integration tests for manga_panel_layouts storage."""

from __future__ import annotations

from app.db.manga_panels import (
    delete_manga_panel_layout,
    get_chapter_panels,
    has_manga_panels,
    list_manga_panel_summaries,
    list_panel_enabled_slugs,
    upsert_manga_panel_layout,
    validate_panel_layout_payload,
)
from app.db.migrate import run_migrations
from tests.db_reset import fresh_connection


async def test_db_manga_panel_layouts_upsert_query_and_delete() -> None:
    conn = await fresh_connection()
    try:
        await run_migrations(conn)

        upload = validate_panel_layout_payload(
            {
                "version": 1,
                "slug_url": "3595--kimetsu-no-yaiba",
                "direction": "rtl",
                "model": "ragavsachdeva/magi",
                "chapters": {
                    "1:1": {
                        "1": [[0.5, 0.0, 0.5, 0.5], [0.0, 0.0, 0.5, 0.5]],
                        "2": [[0.0, 0.0, 1.0, 1.0]],
                    },
                    "1:2": {
                        "1": [[0.1, 0.1, 0.8, 0.8]],
                    },
                },
            }
        )
        summary = await upsert_manga_panel_layout(conn, upload)
        assert summary.slug_url == "3595--kimetsu-no-yaiba"
        assert summary.chapter_count == 2
        assert summary.page_count == 3
        assert summary.panel_count == 4

        ch1 = await get_chapter_panels(conn, "3595--kimetsu-no-yaiba", "1", "1")
        assert ch1 is not None
        assert ch1.direction == "rtl"
        assert len(ch1.pages["1"]) == 2
        assert ch1.pages["2"] == [[0.0, 0.0, 1.0, 1.0]]

        assert await get_chapter_panels(conn, "3595--kimetsu-no-yaiba", "99", "99") is None
        assert await has_manga_panels(conn, "3595--kimetsu-no-yaiba") is True
        assert await has_manga_panels(conn, "9999--unknown") is False

        enabled = await list_panel_enabled_slugs(
            conn, ["3595--kimetsu-no-yaiba", "9999--unknown"]
        )
        assert enabled == {"3595--kimetsu-no-yaiba"}

        # Incremental upsert updates ch 1:2 and adds ch 1:3 without losing ch 1:1
        upload2 = validate_panel_layout_payload(
            {
                "version": 1,
                "slug_url": "3595--kimetsu-no-yaiba",
                "direction": "rtl",
                "model": "ragavsachdeva/magi",
                "chapters": {
                    "1:3": {"1": [[0.0, 0.0, 0.5, 1.0]]},
                },
            }
        )
        summary2 = await upsert_manga_panel_layout(conn, upload2)
        assert summary2.chapter_count == 3

        summaries = await list_manga_panel_summaries(conn)
        assert len(summaries) == 1 and summaries[0].slug_url == "3595--kimetsu-no-yaiba"

        deleted = await delete_manga_panel_layout(conn, "3595--kimetsu-no-yaiba")
        assert deleted == 3
        assert await has_manga_panels(conn, "3595--kimetsu-no-yaiba") is False
    finally:
        await conn.close()
