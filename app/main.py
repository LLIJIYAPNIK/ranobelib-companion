import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from app.access_log import install_access_log_redaction
from app.api import (
    activity,
    admin,
    anime,
    auth,
    chapters,
    cookies,
    downloads,
    downloads_section,
    exports,
    friendships,
    health,
    home,
    images,
    library,
    manga,
    notifications,
    offline,
    profile,
    pwa,
    reading_progress,
    reports,
    settings,
    titles,
    user_titles,
)
from app.auth.dependencies import get_current_user
from app.auth.session_middleware import RememberMeSessionMiddleware
from app.config import get_settings
from app.db import admin_audit
from app.db import connection as db_connection
from app.db.migrate import run_migrations
from app.db.seed_reviews import seed_initial_anime_reviews
from app.exceptions import register_exception_handlers
from app.gzip_middleware import TemplateSafeGZipMiddleware
from app.request_metrics import install_request_metrics
from app.security_headers import install_security_headers
from app.services.anime_client import close_anime_http_client, open_anime_http_client
from app.services.proxy_pool import close_proxy_pool, open_proxy_pool
from app.static_assets import STATIC_DIR, VersionedStaticFiles, install_cache_policy

if sys.platform == "win32":
    # psycopg's async mode refuses to run on Windows' default ProactorEventLoop (see
    # app/db/connection.py) - must be set before uvicorn (or asyncio.run(), e.g. in tests)
    # creates its own event loop, so this has to happen at import time, here, rather than
    # inside lifespan() below. app/gif_video.py's ffmpeg subprocess call was rewritten
    # (PR 191's async follow-up) specifically so nothing else in the app still needs the
    # ProactorEventLoop this replaces.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db_connection.open_pool()
    settings = get_settings()
    async with db_connection.connection() as conn:
        await run_migrations(conn)
        if settings.is_production and settings.app_role != "web":
            await seed_initial_anime_reviews(conn)
    app.state.hls_http_client = anime.build_hls_proxy_http_client()
    app.state.image_http_client = images.build_image_proxy_http_client()
    app.state.anime_http_client = await open_anime_http_client()
    app.state.libsocial_proxy_pool = await open_proxy_pool()
    # PR 343: the admin action log's retention - a cleanup now, then daily.
    # In split multi-worker deployments (APP_ROLE=web + dedicated APP_ROLE=jobs), only the
    # single-worker jobs service runs background maintenance so N web workers don't duplicate it.
    retention: asyncio.Task[None] | None = None
    if settings.app_role != "web":
        retention = asyncio.create_task(
            admin_audit.retention_loop(settings.admin_audit_retention_days)
        )
    yield
    if retention is not None:
        retention.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await retention
    await close_proxy_pool()
    app.state.libsocial_proxy_pool = None
    await close_anime_http_client()
    app.state.anime_http_client = None
    await app.state.image_http_client.aclose()
    app.state.image_http_client = None
    await app.state.hls_http_client.aclose()
    app.state.hls_http_client = None
    await db_connection.close_pool()


app = FastAPI(
    title="ranobelib-companion",
    lifespan=lifespan,
    # Runs get_current_user() for every request (not just routes that declare it
    # themselves) so app/templating.py's Jinja context processor - which can't itself
    # await a database call the way a FastAPI dependency can - always finds a resolved
    # current_user cached on request.state by the time a template renders.
    dependencies=[Depends(get_current_user)],
)
install_security_headers(app)
# PR 355: no admin search text or emailed token in the access log.
install_access_log_redaction()
install_cache_policy(app)
# PR 324: after install_cache_policy, so its no-store wins on /admin*.
admin.install_admin_headers(app)
app.add_middleware(
    RememberMeSessionMiddleware,
    secret_key=get_settings().session_secret_key,
    default_max_age=get_settings().session_max_age,
    remember_max_age=get_settings().session_remember_max_age,
    session_cookie="session",
    same_site="lax",
    https_only=get_settings().is_production,
)
# Compress HTML, CSS (788 KB -> ~100 KB), JS, and JSON responses on the wire.
app.add_middleware(TemplateSafeGZipMiddleware, minimum_size=1000, compresslevel=5)
# PR 351: last, so it's the outermost middleware and times the whole request.
install_request_metrics(app)
# PR 317: immutable for a matching ?v= hash (static_url()), no-cache otherwise.
app.mount("/static", VersionedStaticFiles(directory=STATIC_DIR), name="static")
# Uploaded avatars (PR 96) live outside app/static - user data, not an app asset, same
# reasoning as cache_dir/db_path being kept outside the source tree. StaticFiles requires
# the directory to exist at mount time, unlike app/static which ships with the repo.
get_settings().avatar_dir.mkdir(parents=True, exist_ok=True)
app.mount("/avatars", StaticFiles(directory=get_settings().avatar_dir), name="avatars")
# Converted GIF-as-video comment attachments (PR 150) - same "user data outside
# app/static, directory must exist at mount time" treatment as /avatars above.
get_settings().comment_attachment_dir.mkdir(parents=True, exist_ok=True)
app.mount(
    "/comment-attachments",
    StaticFiles(directory=get_settings().comment_attachment_dir),
    name="comment-attachments",
)
app.include_router(health.router)
app.include_router(admin.router)
app.include_router(activity.router)
app.include_router(anime.router)
app.include_router(manga.router)
app.include_router(home.router)
app.include_router(auth.router)
app.include_router(chapters.router)
app.include_router(cookies.router)
app.include_router(exports.router)
app.include_router(downloads.router)
app.include_router(downloads_section.router)
app.include_router(friendships.router)
app.include_router(images.router)
app.include_router(library.router)
app.include_router(library.catalog_router)
app.include_router(notifications.router)
app.include_router(offline.router)
app.include_router(profile.router)
app.include_router(pwa.router)
app.include_router(reading_progress.router)
app.include_router(reports.router)
app.include_router(settings.router)
app.include_router(titles.router)
app.include_router(user_titles.router)
app.include_router(user_titles.community_router)
register_exception_handlers(app)
