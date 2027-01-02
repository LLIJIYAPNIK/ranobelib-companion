"""Application configuration, read from environment variables.

``cache_dir`` backs the SDK's on-disk cache of raw API responses (title metadata,
chapter lists, chapter content), shared across all users since the underlying data is
public. In a container deployment, point it at a persistent volume — a path on the
container's writable layer is wiped on every restart/redeploy, which defeats the point
of caching between requests.

``cache_ttl`` controls how long a cached response is trusted before being re-fetched.
It's set in hours rather than days so a chapter newly published on ranobelib.me becomes
visible on this site within a reasonable window without anyone having to trigger a
manual ``refresh=True``.

``database_url`` is the connection string for the application's own Postgres database
(accounts, personal library, activity) - separate from ``cache_dir``, which only holds the
SDK's public response cache. Standard ``postgresql://user:password@host:port/dbname``
format (see ``DATABASE_URL`` in most hosting providers/PR 192's docker-compose).

``session_secret_key`` signs the session cookie (see ``SessionMiddleware`` in
``app/main.py``). Without an explicit value, a random key is generated per process
start, which invalidates every session on restart - fine for local dev, not for a real
deployment. When ``is_production`` is set this is upgraded from a logged warning to a
startup ``RuntimeError``, since a forgotten environment variable shouldn't silently
degrade into "everyone gets logged out on every deploy" in production.

``environment``/``is_production`` (``ENVIRONMENT`` env var, ``"production"`` or
otherwise) gates production-only behavior that would get in the way of local
development - currently: requiring ``SESSION_SECRET_KEY`` outright instead of just
warning, and setting the session cookie's ``Secure`` flag (``https_only`` on
``RememberMeSessionMiddleware`` in ``app/main.py``), which would break a plain
``http://localhost`` dev server if it applied unconditionally. Unset or any value other
than ``"production"`` keeps today's development behavior.

``session_max_age``/``session_remember_max_age`` are the two session-cookie lifetimes
(in seconds) used by ``RememberMeSessionMiddleware`` (``app/auth/session_middleware.py``,
PR 36): the former for an ordinary login, the latter when "Запомнить меня" was checked.
The default for ``session_max_age`` matches Starlette's own ``SessionMiddleware``
default (14 days) so unchecked behaves exactly as before PR 36.

``download_file_ttl`` is the fallback cleanup window (in seconds) for a whole-title
download's exported file (``app/jobs/store.py``'s ``sweep_expired_result_files()``, PR 50):
normally deleted the moment a visitor actually downloads it (job page or the global
"file ready" toast), this TTL only matters if nobody ever comes back to click it.

``avatar_dir`` holds uploaded profile avatar images (PR 96) - application user data, like
``db_path``, not part of the SDK's public response cache, so it's kept separate from
``cache_dir``. Needs the same persistent-volume treatment in a container deployment,
otherwise avatars vanish on every restart.

``comment_attachment_dir`` holds the converted (GIF -> silent looping mp4, PR 150)
attachments a comment can carry - same "user-generated data outside app/static, needs a
persistent volume" treatment as ``avatar_dir``, just its own directory since a comment
attachment isn't a profile avatar.

``password_reset_token_ttl`` (PR 225) is how long a "Забыли пароль?" link stays valid
(seconds) before ``app/db/password_reset.py``'s ``get_valid_token()`` starts rejecting it -
same "explicit config, not hardcoded" treatment as ``download_file_ttl``.

``email_verification_token_ttl`` (PR 246) is the same for the link and code in the
registration confirmation email (``app/db/email_verification.py``) - longer by default,
since a new user may not check their inbox straight away.

``email_host``/``email_port``/``email_user``/``email_password``/``email_from`` (PR 225)
configure the SMTP connection ``app/email.py`` sends through - not tied to any specific
transactional-email provider, any SMTP-compatible one works. Left unset in local dev/CI on
purpose (``email_host`` being empty is what tells ``app/email.py`` to log instead of
actually sending) - a real deploy needs all of these set, see DEPLOY.md.

``admin_password`` (PR 324) is the one password for the separate /admin panel - not a
user account, nothing in the database. Unset or empty means the panel doesn't exist:
every /admin* route answers 404 exactly like an unknown URL, in production too (a
forgotten variable turns the panel off, never on). ``admin_session_ttl`` is how long an
admin login lasts (seconds), independent of the site session's own lifetime.

``admin_timezone`` (PR 341) is the IANA zone the panel shows times and (wave 40) groups
its stats by - the server's clock, not any user's. UTC by default; an unknown name is
logged and falls back to UTC rather than stopping the app over a display setting.

``admin_audit_retention_days`` (PR 343) is how long the admin action log keeps an entry
(365 by default); older ones are removed at startup and then daily. Anything but a
positive whole number is logged and falls back to the default.

``user_titles_enabled`` (from ``USER_TITLES_ENABLED``) toggles the user-uploaded EPUB
sections ("Книги читателей" ``/community-titles`` and "Мои книги" ``/my-titles``) and
their links in navigation, library, and profile. Defaults to ``False`` so the sections
stay hidden until needed (e.g. for translators), while keeping the full implementation
intact.

``user_titles_dir`` (issue 432) holds user-uploaded EPUB files and extracted covers/chapter
images - private per-user data, kept outside ``app/static`` and never mounted publicly via
``StaticFiles``. Needs the same persistent-volume treatment in a container deployment as
``avatar_dir`` and ``comment_attachment_dir``.

``user_epub_max_size_bytes`` (issue 432) caps the size of an uploaded EPUB file (50 MB by
default, matching nginx's 60m ``client_max_body_size`` with multipart headroom). Anything
but a positive whole number is logged and falls back to the default.

``aniliberty_base_url`` (wave 42, PR 371) overrides the AniLiberty API base URL (e.g. a
mirror such as ``https://anilibria.top/api/v1``); unset uses ``py-aniliberty``'s own
default (``https://aniliberty.top/api/v1``). ``aniliberty_cache_dir`` and
``aniliberty_cache_ttl`` back ``py-aniliberty`` 1.1.0+'s on-disk response cache (and cap
the lightweight in-memory cache in ``app/services/anime.py``); ``0`` disables caching.

``manga_cache_dir`` and ``manga_cache_ttl`` (wave 43, PR 381) back ``mangalib-python-sdk``'s
on-disk response cache (title metadata, chapter lists, page lists, image servers) — shared
across all users just like ``cache_dir``, kept in its own directory/volume so manga and
ranobe caches stay cleanly separated.

``libsocial_proxies`` (from ``LIBSOCIAL_PROXIES`` and/or ``LIBSOCIAL_PROXIES_FILE``),
``libsocial_proxy_include_direct``, ``libsocial_proxy_scope``, and
``libsocial_proxy_request_delay`` configure the shared ``libsocial.ProxyPool`` used by
``mangalib-python-sdk`` and ``ranobelib-python-sdk`` for multi-IP egress, per-proxy pacing,
QoS prioritization (``interactive`` vs ``bulk``), and failover. Left empty, no pool is
created and the app behaves identically to single-IP direct mode.
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import available_timezones

logger = logging.getLogger(__name__)

_DEFAULT_CACHE_DIR = ".ranobelib_cache"
_DEFAULT_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 hours
_DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/ranobelib_companion"
_DEFAULT_SESSION_MAX_AGE_SECONDS = 14 * 24 * 60 * 60  # 14 days - Starlette's own default
_DEFAULT_SESSION_REMEMBER_MAX_AGE_SECONDS = 90 * 24 * 60 * 60  # 90 days
_DEFAULT_DOWNLOAD_FILE_TTL_SECONDS = 30 * 60  # 30 minutes
_DEFAULT_AVATAR_DIR = ".ranobelib_avatars"
_DEFAULT_COMMENT_ATTACHMENT_DIR = ".ranobelib_comment_attachments"
_DEFAULT_PASSWORD_RESET_TOKEN_TTL_SECONDS = 60 * 60  # 1 hour
_DEFAULT_EMAIL_VERIFICATION_TOKEN_TTL_SECONDS = 24 * 60 * 60  # 24 hours
_DEFAULT_EMAIL_PORT = 587
_DEFAULT_ADMIN_SESSION_TTL_SECONDS = 2 * 60 * 60  # 2 hours
_DEFAULT_ADMIN_TIMEZONE = "UTC"
_DEFAULT_ADMIN_AUDIT_RETENTION_DAYS = 365
_DEFAULT_USER_TITLES_DIR = ".ranobelib_user_titles"
_DEFAULT_USER_EPUB_MAX_SIZE_BYTES = 50 * 1024 * 1024  # 50 MB
_DEFAULT_ANILIBERTY_CACHE_DIR = ".aniliberty_cache"
_DEFAULT_ANILIBERTY_CACHE_TTL_SECONDS = 30 * 60  # 30 minutes
_DEFAULT_MANGA_CACHE_DIR = ".mangalib_cache"
_DEFAULT_MANGA_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 hours
_DEFAULT_MANGA_EXPORT_MAX_CONCURRENT: int | None = None  # None = auto from ProxyPool size
_DEFAULT_MANGA_EXPORT_MAX_QUEUED = 5
_DEFAULT_MANGA_EXPORT_CACHE_DIR = ".mangalib_export_cache"
_DEFAULT_MANGA_EXPORT_CACHE_TTL_SECONDS = 2 * 60 * 60  # 2 hours
_DEFAULT_MANGA_EXPORT_CACHE_MAX_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB
_DEFAULT_LIBSOCIAL_PROXY_SCOPE: Literal["all", "bulk"] = "all"
_DEFAULT_LIBSOCIAL_PROXY_REQUEST_DELAY = 0.2
_DEFAULT_APP_ROLE: Literal["all", "web", "jobs"] = "all"


@dataclass(frozen=True)
class Settings:
    cache_dir: Path
    cache_ttl: float
    database_url: str
    session_secret_key: str
    session_max_age: int
    session_remember_max_age: int
    download_file_ttl: float
    avatar_dir: Path
    comment_attachment_dir: Path
    is_production: bool
    password_reset_token_ttl: float
    email_verification_token_ttl: float
    email_host: str | None
    email_port: int
    email_user: str | None
    email_password: str | None
    email_from: str | None
    admin_password: str | None = None
    admin_session_ttl: float = _DEFAULT_ADMIN_SESSION_TTL_SECONDS
    admin_timezone: str = _DEFAULT_ADMIN_TIMEZONE
    admin_audit_retention_days: int = _DEFAULT_ADMIN_AUDIT_RETENTION_DAYS
    user_titles_enabled: bool = False
    user_titles_dir: Path = Path(_DEFAULT_USER_TITLES_DIR)
    user_epub_max_size_bytes: int = _DEFAULT_USER_EPUB_MAX_SIZE_BYTES
    aniliberty_base_url: str | None = None
    aniliberty_cache_dir: Path = Path(_DEFAULT_ANILIBERTY_CACHE_DIR)
    aniliberty_cache_ttl: float = _DEFAULT_ANILIBERTY_CACHE_TTL_SECONDS
    manga_cache_dir: Path = Path(_DEFAULT_MANGA_CACHE_DIR)
    manga_cache_ttl: float = _DEFAULT_MANGA_CACHE_TTL_SECONDS
    manga_export_max_concurrent: int | None = _DEFAULT_MANGA_EXPORT_MAX_CONCURRENT
    manga_export_max_queued: int = _DEFAULT_MANGA_EXPORT_MAX_QUEUED
    manga_export_cache_dir: Path = Path(_DEFAULT_MANGA_EXPORT_CACHE_DIR)
    manga_export_cache_ttl: float = _DEFAULT_MANGA_EXPORT_CACHE_TTL_SECONDS
    manga_export_cache_max_bytes: int = _DEFAULT_MANGA_EXPORT_CACHE_MAX_BYTES
    libsocial_proxies: tuple[str, ...] = field(default=(), repr=False)
    libsocial_proxy_include_direct: bool = False
    libsocial_proxy_scope: Literal["all", "bulk"] = _DEFAULT_LIBSOCIAL_PROXY_SCOPE
    libsocial_proxy_request_delay: float = _DEFAULT_LIBSOCIAL_PROXY_REQUEST_DELAY
    app_role: Literal["all", "web", "jobs"] = _DEFAULT_APP_ROLE
    db_pool_min_size: int | None = None
    db_pool_max_size: int | None = None

    @property
    def admin_enabled(self) -> bool:
        return bool(self.admin_password)


def _admin_timezone() -> str:
    name = os.environ.get("ADMIN_TIMEZONE", "").strip()
    if not name:
        return _DEFAULT_ADMIN_TIMEZONE
    if name not in available_timezones():
        logger.warning("ADMIN_TIMEZONE=%r is not a known IANA zone - using UTC.", name)
        return _DEFAULT_ADMIN_TIMEZONE
    return name


def _admin_audit_retention_days() -> int:
    raw = os.environ.get("ADMIN_AUDIT_RETENTION_DAYS", "").strip()
    if not raw:
        return _DEFAULT_ADMIN_AUDIT_RETENTION_DAYS
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if days < 1:
        logger.warning(
            "ADMIN_AUDIT_RETENTION_DAYS=%r is not a positive number of days - using %d.",
            raw,
            _DEFAULT_ADMIN_AUDIT_RETENTION_DAYS,
        )
        return _DEFAULT_ADMIN_AUDIT_RETENTION_DAYS
    return days


def _user_epub_max_size_bytes() -> int:
    raw = os.environ.get("USER_EPUB_MAX_SIZE_BYTES", "").strip()
    if not raw:
        return _DEFAULT_USER_EPUB_MAX_SIZE_BYTES
    try:
        size = int(raw)
    except ValueError:
        size = 0
    if size < 1:
        logger.warning(
            "USER_EPUB_MAX_SIZE_BYTES=%r is not a positive byte count - using %d.",
            raw,
            _DEFAULT_USER_EPUB_MAX_SIZE_BYTES,
        )
        return _DEFAULT_USER_EPUB_MAX_SIZE_BYTES
    return size


def _aniliberty_cache_ttl() -> float:
    raw = os.environ.get("ANILIBERTY_CACHE_TTL_SECONDS", "").strip()
    if not raw:
        return float(_DEFAULT_ANILIBERTY_CACHE_TTL_SECONDS)
    try:
        ttl = float(raw)
    except ValueError:
        ttl = -1.0
    if ttl < 0:
        logger.warning(
            "ANILIBERTY_CACHE_TTL_SECONDS=%r is not a non-negative number of seconds - using %d.",
            raw,
            _DEFAULT_ANILIBERTY_CACHE_TTL_SECONDS,
        )
        return float(_DEFAULT_ANILIBERTY_CACHE_TTL_SECONDS)
    return ttl


def _manga_cache_ttl() -> float:
    raw = os.environ.get("MANGALIB_CACHE_TTL_SECONDS", "").strip()
    if not raw:
        return float(_DEFAULT_MANGA_CACHE_TTL_SECONDS)
    try:
        ttl = float(raw)
    except ValueError:
        ttl = -1.0
    if ttl < 0:
        logger.warning(
            "MANGALIB_CACHE_TTL_SECONDS=%r is not a non-negative number of seconds - using %d.",
            raw,
            _DEFAULT_MANGA_CACHE_TTL_SECONDS,
        )
        return float(_DEFAULT_MANGA_CACHE_TTL_SECONDS)
    return ttl


def _optional_positive_int_env(name: str, default: int | None = None) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw or raw.lower() == "auto":
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        logger.warning(
            "%s=%r is not 'auto' or a positive whole number - using %r.",
            name,
            raw,
            "auto" if default is None else default,
        )
        return default
    return value


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        logger.warning("%s=%r is not a positive whole number - using %d.", name, raw, default)
        return default
    return value


def _non_negative_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        logger.warning("%s=%r is not a non-negative whole number - using %d.", name, raw, default)
        return default
    return value


def _non_negative_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return float(default)
    try:
        value = float(raw)
    except ValueError:
        value = -1.0
    if value < 0:
        logger.warning("%s=%r is not a non-negative number - using %g.", name, raw, default)
        return float(default)
    return value


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    logger.warning("%s=%r is not a boolean - using %s.", name, raw, default)
    return default


def _parse_proxy_entries(raw: str) -> list[str]:
    entries: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for token in stripped.split(","):
            item = token.strip()
            if item and not item.startswith("#"):
                entries.append(item)
    return entries


def _libsocial_proxies() -> tuple[str, ...]:
    collected: list[str] = []
    env_raw = os.environ.get("LIBSOCIAL_PROXIES", "")
    if env_raw.strip():
        collected.extend(_parse_proxy_entries(env_raw))

    file_raw = os.environ.get("LIBSOCIAL_PROXIES_FILE", "").strip()
    if file_raw:
        proxy_file = Path(file_raw)
        try:
            collected.extend(_parse_proxy_entries(proxy_file.read_text(encoding="utf-8")))
        except OSError as exc:
            logger.warning(
                "LIBSOCIAL_PROXIES_FILE=%r could not be read (%s) - skipping file.",
                file_raw,
                exc,
            )

    deduped = list(dict.fromkeys(collected))
    return tuple(deduped)


def _libsocial_proxy_scope() -> Literal["all", "bulk"]:
    raw = os.environ.get("LIBSOCIAL_PROXY_SCOPE", "").strip().lower()
    if not raw:
        return _DEFAULT_LIBSOCIAL_PROXY_SCOPE
    if raw in ("all", "bulk"):
        return raw  # type: ignore[return-value]
    logger.warning(
        "LIBSOCIAL_PROXY_SCOPE=%r must be 'all' or 'bulk' - using %r.",
        raw,
        _DEFAULT_LIBSOCIAL_PROXY_SCOPE,
    )
    return _DEFAULT_LIBSOCIAL_PROXY_SCOPE


def _app_role() -> Literal["all", "web", "jobs"]:
    raw = os.environ.get("APP_ROLE", "").strip().lower()
    if not raw:
        return _DEFAULT_APP_ROLE
    if raw in ("all", "web", "jobs"):
        return raw  # type: ignore[return-value]
    logger.warning(
        "APP_ROLE=%r must be 'all', 'web', or 'jobs' - using %r.",
        raw,
        _DEFAULT_APP_ROLE,
    )
    return _DEFAULT_APP_ROLE


@lru_cache
def get_settings() -> Settings:
    is_production = os.environ.get("ENVIRONMENT") == "production"
    session_secret_key = os.environ.get("SESSION_SECRET_KEY")
    if not session_secret_key:
        if is_production:
            raise RuntimeError(
                "SESSION_SECRET_KEY is required when ENVIRONMENT=production - without "
                "it, every deploy/restart would silently log everyone out."
            )
        session_secret_key = secrets.token_hex(32)
        logger.warning(
            "SESSION_SECRET_KEY not set - using a random per-process key, which logs "
            "everyone out on every restart. Set it explicitly in production."
        )
    return Settings(
        is_production=is_production,
        cache_dir=Path(os.environ.get("CACHE_DIR", _DEFAULT_CACHE_DIR)),
        cache_ttl=float(os.environ.get("CACHE_TTL_SECONDS", _DEFAULT_CACHE_TTL_SECONDS)),
        database_url=os.environ.get("DATABASE_URL", _DEFAULT_DATABASE_URL),
        session_secret_key=session_secret_key,
        session_max_age=int(
            os.environ.get("SESSION_MAX_AGE_SECONDS", _DEFAULT_SESSION_MAX_AGE_SECONDS)
        ),
        session_remember_max_age=int(
            os.environ.get(
                "SESSION_REMEMBER_MAX_AGE_SECONDS", _DEFAULT_SESSION_REMEMBER_MAX_AGE_SECONDS
            )
        ),
        download_file_ttl=float(
            os.environ.get("DOWNLOAD_FILE_TTL_SECONDS", _DEFAULT_DOWNLOAD_FILE_TTL_SECONDS)
        ),
        avatar_dir=Path(os.environ.get("AVATAR_DIR", _DEFAULT_AVATAR_DIR)),
        comment_attachment_dir=Path(
            os.environ.get("COMMENT_ATTACHMENT_DIR", _DEFAULT_COMMENT_ATTACHMENT_DIR)
        ),
        password_reset_token_ttl=float(
            os.environ.get(
                "PASSWORD_RESET_TOKEN_TTL_SECONDS", _DEFAULT_PASSWORD_RESET_TOKEN_TTL_SECONDS
            )
        ),
        email_verification_token_ttl=float(
            os.environ.get(
                "EMAIL_VERIFICATION_TOKEN_TTL_SECONDS",
                _DEFAULT_EMAIL_VERIFICATION_TOKEN_TTL_SECONDS,
            )
        ),
        email_host=os.environ.get("EMAIL_HOST") or None,
        email_port=int(os.environ.get("EMAIL_PORT", _DEFAULT_EMAIL_PORT)),
        email_user=os.environ.get("EMAIL_USER") or None,
        email_password=os.environ.get("EMAIL_PASSWORD") or None,
        email_from=os.environ.get("EMAIL_FROM") or None,
        admin_password=os.environ.get("ADMIN_PASSWORD") or None,
        admin_session_ttl=float(
            os.environ.get("ADMIN_SESSION_TTL_SECONDS", _DEFAULT_ADMIN_SESSION_TTL_SECONDS)
        ),
        admin_timezone=_admin_timezone(),
        admin_audit_retention_days=_admin_audit_retention_days(),
        user_titles_enabled=_bool_env("USER_TITLES_ENABLED", False),
        user_titles_dir=Path(os.environ.get("USER_TITLES_DIR", _DEFAULT_USER_TITLES_DIR)),
        user_epub_max_size_bytes=_user_epub_max_size_bytes(),
        aniliberty_base_url=os.environ.get("ANILIBERTY_BASE_URL", "").strip() or None,
        aniliberty_cache_dir=Path(
            os.environ.get("ANILIBERTY_CACHE_DIR", _DEFAULT_ANILIBERTY_CACHE_DIR)
        ),
        aniliberty_cache_ttl=_aniliberty_cache_ttl(),
        manga_cache_dir=Path(os.environ.get("MANGALIB_CACHE_DIR", _DEFAULT_MANGA_CACHE_DIR)),
        manga_cache_ttl=_manga_cache_ttl(),
        manga_export_max_concurrent=_optional_positive_int_env(
            "MANGA_EXPORT_MAX_CONCURRENT", _DEFAULT_MANGA_EXPORT_MAX_CONCURRENT
        ),
        manga_export_max_queued=_positive_int_env(
            "MANGA_EXPORT_MAX_QUEUED", _DEFAULT_MANGA_EXPORT_MAX_QUEUED
        ),
        manga_export_cache_dir=Path(
            os.environ.get("MANGA_EXPORT_CACHE_DIR", _DEFAULT_MANGA_EXPORT_CACHE_DIR)
        ),
        manga_export_cache_ttl=_non_negative_float_env(
            "MANGA_EXPORT_CACHE_TTL_SECONDS", _DEFAULT_MANGA_EXPORT_CACHE_TTL_SECONDS
        ),
        manga_export_cache_max_bytes=_non_negative_int_env(
            "MANGA_EXPORT_CACHE_MAX_BYTES", _DEFAULT_MANGA_EXPORT_CACHE_MAX_BYTES
        ),
        libsocial_proxies=_libsocial_proxies(),
        libsocial_proxy_include_direct=_bool_env("LIBSOCIAL_PROXY_INCLUDE_DIRECT", False),
        libsocial_proxy_scope=_libsocial_proxy_scope(),
        libsocial_proxy_request_delay=_non_negative_float_env(
            "LIBSOCIAL_PROXY_REQUEST_DELAY", _DEFAULT_LIBSOCIAL_PROXY_REQUEST_DELAY
        ),
        app_role=_app_role(),
        db_pool_min_size=_optional_positive_int_env("DB_POOL_MIN_SIZE", None),
        db_pool_max_size=_optional_positive_int_env("DB_POOL_MAX_SIZE", None),
    )
