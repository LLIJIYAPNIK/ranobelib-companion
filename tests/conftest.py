"""Shared, autouse test fixtures.

app.auth.rate_limit._attempts (PR 188) is a process-wide dict, same as
app.jobs.store._jobs - every test module in this suite shares one pytest process, and
several of them log in/register the same "alice@example.com" from the TestClient's fixed
"testclient" host. Without a reset between tests, attempts recorded by one test's
POST /login or /register would count against the next test's, eventually tripping the
rate limit in a completely unrelated test.
"""

import asyncio
import sys
from collections.abc import Iterator

import bcrypt
import pytest

from app.auth.rate_limit import _attempts
from tests.auth_helpers import record_email, sent_emails

_ORIG_BCRYPT_GENSALT = bcrypt.gensalt

if sys.platform == "win32":
    # Same requirement as app/main.py's own WindowsSelectorEventLoopPolicy (psycopg's
    # async mode refuses to run on Windows' default ProactorEventLoop) - set here too,
    # for pytest-asyncio's own event loop, rather than relying on every test module
    # happening to import app.main first (some deliberately don't - see
    # tests/test_production_startup.py's own module docstring). conftest.py is always
    # collected before any test module, so this reliably runs first regardless.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture(autouse=True)
def _fast_bcrypt_in_tests(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Use minimum bcrypt cost (4 rounds, ~1 ms vs ~250 ms at 12 rounds) during tests.

    Production code in app/auth/passwords.py stays untouched (default 12 rounds), and
    tests/test_auth_passwords.py is excluded so default-cost hashing remains covered.
    """
    if request.node.path.name == "test_auth_passwords.py":
        return

    def _fast_gensalt(rounds: int = 4, prefix: bytes = b"2b") -> bytes:
        return _ORIG_BCRYPT_GENSALT(rounds=min(rounds, 4), prefix=prefix)

    monkeypatch.setattr(bcrypt, "gensalt", _fast_gensalt)


@pytest.fixture(autouse=True)
def _reset_rate_limits() -> Iterator[None]:
    _attempts.clear()
    yield
    _attempts.clear()


@pytest.fixture(autouse=True)
def _reset_admin_stats() -> Iterator[None]:
    """PR 345: the admin overview's 60-second stats cache and the SDK outcome log are
    process-wide too - one test's numbers mustn't show up on the next test's /admin.
    Imported here rather than at the top, like the email patch below, so conftest.py
    loading doesn't pull in the app."""
    from app.api.images import clear_view_cache
    from app.db.admin_stats import clear_cache
    from app.jobs.manga_export import reset_manga_export_state
    from app.services.anime import clear_references_cache
    from app.services.catalog import clear_catalog_cache
    from app.services.manga import clear_manga_catalog_cache
    from app.services.sdk_outcomes import clear
    from app.services.titles import clear_title_caches

    clear_cache()
    clear()
    clear_view_cache()
    clear_references_cache()
    clear_catalog_cache()
    clear_manga_catalog_cache()
    clear_title_caches()
    reset_manga_export_state()
    yield
    clear_cache()
    clear()
    clear_view_cache()
    clear_references_cache()
    clear_catalog_cache()
    clear_manga_catalog_cache()
    clear_title_caches()
    reset_manga_export_state()


@pytest.fixture(autouse=True)
def _capture_emails(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """PR 246: records outgoing email instead of sending it, so tests can confirm a new
    account with the emailed code (see tests/auth_helpers.py). Patched by string, so
    app.api.auth is only imported when a test runs, not while conftest.py loads."""
    sent_emails.clear()
    monkeypatch.setattr("app.api.auth.send_email", record_email)
    yield
    sent_emails.clear()


@pytest.fixture(autouse=True)
def _no_live_popular_titles(monkeypatch: pytest.MonkeyPatch) -> None:
    """The home page's «Популярное» shelf lists the catalog through the SDK
    (app/services/catalog.popular_titles) - empty here, so no test reaches ranobelib.me
    just by opening "/". Tests about the shelf patch it themselves."""

    async def no_popular(limit: int = 12) -> list[object]:
        return []

    monkeypatch.setattr("app.api.home.popular_titles", no_popular)


@pytest.fixture(autouse=True)
def _no_live_unified_extras(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent unrelated Ranobe catalog/suggest tests from hitting mangalib.me or
    aniliberty.top over the network; unified catalog tests patch these explicitly."""

    async def no_extra_cards(**_kwargs: object) -> tuple[list[object], bool]:
        return [], False

    async def no_extra_suggest(_query: str, _limit: int = 3) -> list[object]:
        return []

    monkeypatch.setattr("app.api.library.fetch_manga_unified_items", no_extra_cards)
    monkeypatch.setattr("app.api.library.fetch_anime_unified_items", no_extra_cards)
    monkeypatch.setattr("app.api.library.suggest_manga_items", no_extra_suggest)
    monkeypatch.setattr("app.api.library.suggest_anime_items", no_extra_suggest)
