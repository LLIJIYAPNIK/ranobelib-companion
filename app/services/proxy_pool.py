"""Application-wide shared ``libsocial.ProxyPool`` lifecycle and QoS priority context.

This is the single place in the app that constructs ``libsocial.ProxyPool``. The pool is
opened once in ``app/main.py``'s lifespan and borrowed by short-lived ``MangaLib``,
``RanobeLib``, and ``Catalog`` clients so they share persistent HTTP connections,
per-``(proxy, host)`` pacing, failover cooldowns, and ``interactive`` vs ``bulk`` QoS
scheduling.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import httpx
from libsocial import Priority, ProxyPool, ProxySlotSnapshot

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_SUPPORTED_PROXY_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})

_priority_var: ContextVar[Priority] = ContextVar("libsocial_sdk_priority", default="interactive")
_pool: ProxyPool | None = None


@contextmanager
def sdk_priority(priority: Priority) -> Iterator[None]:
    """Run nested libsocial SDK calls under the given QoS priority (``interactive`` / ``bulk``)."""
    token = _priority_var.set(priority)
    try:
        yield
    finally:
        _priority_var.reset(token)


def current_sdk_priority() -> Priority:
    """Return the active libsocial QoS priority for the current async task."""
    return _priority_var.get()


def _validate_proxy_urls(raw_urls: tuple[str, ...]) -> list[str]:
    valid: list[str] = []
    for index, raw in enumerate(raw_urls, start=1):
        try:
            parsed = httpx.URL(raw)
        except httpx.InvalidURL:
            logger.warning("Ignoring malformed libsocial proxy entry #%d.", index)
            continue
        scheme = parsed.scheme.lower()
        if scheme not in _SUPPORTED_PROXY_SCHEMES or not parsed.host:
            logger.warning(
                "Ignoring unsupported or incomplete libsocial proxy entry #%d (scheme=%r).",
                index,
                scheme,
            )
            continue
        valid.append(raw)
    return valid


def build_proxy_pool(settings: Settings | None = None) -> ProxyPool | None:
    """Build a ``ProxyPool`` from application settings, or ``None`` when disabled."""
    cfg = settings or get_settings()
    valid_proxies = _validate_proxy_urls(cfg.libsocial_proxies)
    if not valid_proxies and not cfg.libsocial_proxy_include_direct:
        return None
    try:
        return ProxyPool(
            proxies=valid_proxies,
            include_direct=cfg.libsocial_proxy_include_direct,
            request_delay=cfg.libsocial_proxy_request_delay,
        )
    except ValueError as exc:
        logger.warning("Could not initialize libsocial ProxyPool (%s) - using direct mode.", exc)
        return None


async def open_proxy_pool(settings: Settings | None = None) -> ProxyPool | None:
    """Create and register the process-wide ``ProxyPool`` (called from FastAPI lifespan)."""
    global _pool
    if _pool is not None:
        await close_proxy_pool()
    cfg = settings or get_settings()
    pool = build_proxy_pool(cfg)
    _pool = pool
    if pool is not None:
        logger.info(
            "Libsocial proxy pool enabled: %d slot(s) (scope=%s, include_direct=%s, delay=%.2fs)",
            len(pool),
            cfg.libsocial_proxy_scope,
            cfg.libsocial_proxy_include_direct,
            cfg.libsocial_proxy_request_delay,
        )
    return pool


async def close_proxy_pool() -> None:
    """Close and unregister the process-wide ``ProxyPool``."""
    global _pool
    pool = _pool
    _pool = None
    if pool is not None:
        await pool.aclose()


def get_proxy_pool(*, priority: Priority | None = None) -> ProxyPool | None:
    """Return the shared ``ProxyPool`` if active for ``priority``, else ``None``."""
    pool = _pool
    if pool is None:
        return None
    effective = priority or current_sdk_priority()
    if get_settings().libsocial_proxy_scope == "bulk" and effective != "bulk":
        return None
    return pool


def has_active_proxy_pool(*, priority: Priority | None = None) -> bool:
    """True when requests at ``priority`` will route through the shared ``ProxyPool``."""
    return get_proxy_pool(priority=priority) is not None


def proxy_pool_snapshot() -> list[ProxySlotSnapshot]:
    """Return credential-free health and counter snapshots for every configured pool slot."""
    pool = _pool
    if pool is None:
        return []
    return pool.snapshot()


def proxy_pool_client_kwargs(*, priority: Priority | None = None) -> dict[str, object]:
    """Return ``proxy_pool``/``priority`` kwargs for SDK constructors when pooled, else ``{}``."""
    effective = priority or current_sdk_priority()
    pool = get_proxy_pool(priority=effective)
    if pool is None:
        return {}
    return {"proxy_pool": pool, "priority": effective}


def set_proxy_pool_for_tests(pool: ProxyPool | None) -> ProxyPool | None:
    """Override the process-wide pool in tests; returns the previous pool."""
    global _pool
    previous = _pool
    _pool = pool
    return previous
