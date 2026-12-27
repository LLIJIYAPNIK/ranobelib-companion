from pathlib import Path

import pytest

from app.config import get_settings


def test_get_settings_defaults(monkeypatch) -> None:
    monkeypatch.delenv("CACHE_DIR", raising=False)
    monkeypatch.delenv("CACHE_TTL_SECONDS", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
    monkeypatch.delenv("SESSION_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("SESSION_REMEMBER_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("AVATAR_DIR", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.cache_ttl == 6 * 60 * 60
    assert str(settings.cache_dir) == ".ranobelib_cache"
    assert (
        settings.database_url
        == "postgresql://postgres:postgres@localhost:5432/ranobelib_companion"
    )
    assert settings.session_secret_key  # generated when unset, but never empty
    assert settings.session_max_age == 14 * 24 * 60 * 60
    assert settings.session_remember_max_age == 90 * 24 * 60 * 60
    assert str(settings.avatar_dir) == ".ranobelib_avatars"
    assert settings.is_production is False


def test_get_settings_generates_a_different_key_per_uncached_call(monkeypatch) -> None:
    monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
    get_settings.cache_clear()
    first = get_settings().session_secret_key
    get_settings.cache_clear()
    second = get_settings().session_secret_key

    assert first != second

    get_settings.cache_clear()


def test_get_settings_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("CACHE_DIR", "/data/ranobelib-cache")
    monkeypatch.setenv("CACHE_TTL_SECONDS", "60")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db-host:5432/ranobelib")
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    monkeypatch.setenv("SESSION_MAX_AGE_SECONDS", "3600")
    monkeypatch.setenv("SESSION_REMEMBER_MAX_AGE_SECONDS", "172800")
    monkeypatch.setenv("AVATAR_DIR", "/data/ranobelib-avatars")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.cache_dir == Path("/data/ranobelib-cache")
    assert settings.cache_ttl == 60.0
    assert settings.database_url == "postgresql://user:pw@db-host:5432/ranobelib"
    assert settings.session_secret_key == "test-secret"
    assert settings.session_max_age == 3600
    assert settings.session_remember_max_age == 172800
    assert settings.avatar_dir == Path("/data/ranobelib-avatars")

    get_settings.cache_clear()


# --- PR 187: ENVIRONMENT/is_production, required SESSION_SECRET_KEY in production ------


def test_is_production_false_when_environment_unset(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    get_settings.cache_clear()

    assert get_settings().is_production is False

    get_settings.cache_clear()


def test_is_production_false_for_any_non_production_value(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    get_settings.cache_clear()

    assert get_settings().is_production is False

    get_settings.cache_clear()


def test_is_production_true_when_environment_is_production(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    get_settings.cache_clear()

    assert get_settings().is_production is True

    get_settings.cache_clear()


def test_missing_session_secret_key_only_warns_outside_production(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
    get_settings.cache_clear()

    settings = get_settings()  # must not raise

    assert settings.session_secret_key

    get_settings.cache_clear()


def test_missing_session_secret_key_raises_in_production(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
    get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="SESSION_SECRET_KEY"):
        get_settings()

    get_settings.cache_clear()


# --- Wave 42, PR 371: AniLiberty settings ---------------------------------------------


def test_aniliberty_settings_defaults(monkeypatch) -> None:
    monkeypatch.delenv("ANILIBERTY_BASE_URL", raising=False)
    monkeypatch.delenv("ANILIBERTY_CACHE_TTL_SECONDS", raising=False)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.aniliberty_base_url is None
    assert settings.aniliberty_cache_ttl == 30 * 60

    get_settings.cache_clear()


def test_aniliberty_settings_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("ANILIBERTY_BASE_URL", "https://anilibria.top/api/v1")
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", "120")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.aniliberty_base_url == "https://anilibria.top/api/v1"
    assert settings.aniliberty_cache_ttl == 120.0

    get_settings.cache_clear()


@pytest.mark.parametrize("raw", ["not-a-number", "-5"])
def test_aniliberty_cache_ttl_invalid_falls_back_to_default(monkeypatch, raw: str) -> None:
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", raw)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.aniliberty_cache_ttl == 30 * 60

    get_settings.cache_clear()


# --- Wave 43, PR 381: MangaLib settings -----------------------------------------------


def test_mangalib_settings_defaults(monkeypatch) -> None:
    monkeypatch.delenv("MANGALIB_CACHE_DIR", raising=False)
    monkeypatch.delenv("MANGALIB_CACHE_TTL_SECONDS", raising=False)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.manga_cache_dir == Path(".mangalib_cache")
    assert settings.manga_cache_ttl == 6 * 60 * 60

    get_settings.cache_clear()


def test_mangalib_settings_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("MANGALIB_CACHE_DIR", "/data/mangalib-cache")
    monkeypatch.setenv("MANGALIB_CACHE_TTL_SECONDS", "300")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.manga_cache_dir == Path("/data/mangalib-cache")
    assert settings.manga_cache_ttl == 300.0

    get_settings.cache_clear()


@pytest.mark.parametrize("raw", ["invalid", "-10"])
def test_mangalib_cache_ttl_invalid_falls_back_to_default(monkeypatch, raw: str) -> None:
    monkeypatch.setenv("MANGALIB_CACHE_TTL_SECONDS", raw)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.manga_cache_ttl == 6 * 60 * 60

    get_settings.cache_clear()
