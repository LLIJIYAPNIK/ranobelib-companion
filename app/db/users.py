"""Access to the ``users`` table (see migrations/0001_users.sql,
0009_users_privacy_flags.sql for the ``show_*`` columns - ``show_favorite`` among them is
still in the table but no longer read or written since PR 293 removed "Избранное",
0015_users_notification_flags.sql for ``notifications_enabled``/``do_not_disturb``,
0019_users_friends_privacy_flags.sql for ``show_friends_activity_home``/``show_friends``,
0023_email_verification.sql for ``email_verified_at``, 0025_users_timezone.sql for
``timezone``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection

from app.db.bans import Ban


@dataclass(frozen=True)
class User:
    id: int
    email: str
    password_hash: str
    created_at: str
    nickname: str | None = None
    bio: str | None = None
    avatar_path: str | None = None
    # PR 124: what a *different*, non-owner visitor sees on this user's public /profile
    # page (PR 122) - the owner's own view of their profile always ignores these. Default
    # True (show everything) so PR 122's existing behavior doesn't change for anyone who
    # has never opened the privacy settings.
    show_currently_reading: bool = True
    show_library: bool = True
    # PR 202: two more privacy toggles, same section/pattern as the two above but
    # different targets. show_friends is the same kind of flag as the two above - what a
    # *different* visitor sees on this user's public profile (PR 201's friends section),
    # ignored on the owner's own view of their own profile. show_friends_activity_home is
    # NOT about what others see - it's a personal preference gating the friends-activity
    # column (PR 200) on *this user's own* home page, so unlike the other three it has no
    # "owner's own view ignores it" carve-out (there's no "someone else's home page" to
    # view in the first place).
    show_friends_activity_home: bool = True
    show_friends: bool = True
    # PR 171: "Показывать уведомления" (hides the sidebar bell entirely) and
    # "Не беспокоить" (hides it temporarily) - see update_notification_settings() below
    # for what each one actually does (both gate visibility identically; neither pauses
    # notify_comment_reaction() itself writing new rows). Default True/False so nobody who
    # has never opened this settings section sees any change in behavior.
    notifications_enabled: bool = True
    do_not_disturb: bool = False
    # PR 225: bumped by update_user_password_from_reset() below on every successful
    # "Забыли пароль?" reset, invalidating every session issued before it - see
    # migrations/0022_users_session_version.sql and app/auth/dependencies.py's
    # get_current_user(), which compares this against the value stashed in the session
    # cookie at login/register time.
    session_version: int = 1
    # PR 246: None until the account confirms its email (app/api/auth.py blocks login
    # until then). Accounts that existed before PR 246 were set to their own created_at
    # by migrations/0023_email_verification.sql, so they count as verified.
    email_verified_at: str | None = None
    # PR 322: IANA zone name for activity day boundaries (app/timezones.py); None = UTC.
    timezone: str | None = None

    @property
    def is_email_verified(self) -> bool:
        return self.email_verified_at is not None


async def create_user(
    conn: AsyncConnection, email: str, password_hash: str, nickname: str | None = None
) -> User:
    """Raises ``psycopg.errors.UniqueViolation`` if `email` is already registered, or if
    `nickname` (case-insensitively, see migrations/0017_users_nickname_unique.sql) is
    already taken by another account - callers (see app/api/auth.py) are expected to check
    `get_user_by_email`/`get_user_by_nickname` first and turn that into a form error, but
    the UNIQUE constraints are the actual source of truth against a race between two
    concurrent registrations. A `nickname` of ``None`` (not set) never collides with
    another ``None`` - the index is a partial one, ``WHERE nickname IS NOT NULL``."""
    email = _normalize_email(email)
    created_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "INSERT INTO users (email, password_hash, created_at, nickname) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (email, password_hash, created_at, nickname),
    )
    row = await cursor.fetchone()
    assert row is not None  # just inserted
    return User(
        id=row["id"],
        email=email,
        password_hash=password_hash,
        created_at=created_at,
        nickname=nickname,
    )


async def update_user_account(
    conn: AsyncConnection,
    user_id: int,
    *,
    email: str,
    nickname: str | None,
    bio: str | None,
) -> User:
    """Raises ``psycopg.errors.UniqueViolation`` if `email` or `nickname` collides with a
    *different* account - same defense-in-depth as `create_user`: callers (see
    app/api/settings.py) check `get_user_by_email`/`get_user_by_nickname` first and turn
    that into a form error, this is the race-safe backstop."""
    await conn.execute(
        "UPDATE users SET email = %s, nickname = %s, bio = %s WHERE id = %s",
        (_normalize_email(email), nickname, bio, user_id),
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def update_user_avatar(conn: AsyncConnection, user_id: int, avatar_path: str) -> User:
    """Called after a validated image has already been written to disk (see
    `app/auth/avatar.py`'s `save_avatar`) - this just records the resulting filename."""
    await conn.execute("UPDATE users SET avatar_path = %s WHERE id = %s", (avatar_path, user_id))
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def clear_profile(
    conn: AsyncConnection, user_id: int, *, bio: bool, avatar: bool
) -> dict[str, str] | None:
    """PR 358: «Очистить профиль» in the admin's «Модерация» - empties «о себе» and/or
    drops the avatar. The image file stays on disk, so «Отменить» can put it back.
    Returns what was cleared (only fields that had a value), or None for no account."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT bio, avatar_path FROM users WHERE id = %s FOR UPDATE", (user_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        cleared = {}
        if bio and row["bio"]:
            cleared["bio"] = row["bio"]
        if avatar and row["avatar_path"]:
            cleared["avatar_path"] = row["avatar_path"]
        if cleared:
            await conn.execute(
                "UPDATE users SET bio = CASE WHEN %s THEN NULL ELSE bio END, "
                "avatar_path = CASE WHEN %s THEN NULL ELSE avatar_path END WHERE id = %s",
                ("bio" in cleared, "avatar_path" in cleared, user_id),
            )
    return cleared


async def restore_profile(conn: AsyncConnection, user_id: int, values: dict[str, str]) -> list[str]:
    """Undoes clear_profile(): puts back each field that is still empty - one the person
    has filled in again since is theirs and stays. Returns the fields restored."""
    restored = []
    for column in ("bio", "avatar_path"):
        if not values.get(column):
            continue
        cursor = await conn.execute(
            f"UPDATE users SET {column} = %s WHERE id = %s AND {column} IS NULL",
            (values[column], user_id),
        )
        if cursor.rowcount:
            restored.append(column)
    return restored


async def update_user_password(conn: AsyncConnection, user_id: int, password_hash: str) -> User:
    """No uniqueness concerns here unlike `update_user_account` - `password_hash` isn't a
    unique column, so there's nothing to check before writing it. Callers (see
    app/api/settings.py) are expected to have already verified the visitor's *current*
    password with `verify_password` before calling this."""
    await conn.execute(
        "UPDATE users SET password_hash = %s WHERE id = %s", (password_hash, user_id)
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def update_user_password_from_reset(
    conn: AsyncConnection, user_id: int, password_hash: str
) -> User:
    """Same write as `update_user_password()` above, plus bumping `session_version` in the
    same statement (PR 225) - unlike an ordinary "know my current password" change
    (settings_security.html), a "Забыли пароль?" reset is exactly the moment someone else
    might have had the *old* session hijacked, so every session issued before this reset
    is invalidated as a defensive step (see get_current_user() in
    app/auth/dependencies.py)."""
    await conn.execute(
        "UPDATE users SET password_hash = %s, session_version = session_version + 1 WHERE id = %s",
        (password_hash, user_id),
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def end_all_sessions(conn: AsyncConnection, user_id: int) -> User:
    """PR 348, the admin's «Завершить все сессии»: bumps `session_version` exactly as a
    password reset does (update_user_password_from_reset() above), so every session
    issued before this moment stops being accepted (get_current_user() in
    app/auth/dependencies.py) - the password itself stays as it was."""
    await conn.execute(
        "UPDATE users SET session_version = session_version + 1 WHERE id = %s", (user_id,)
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def mark_email_verified(conn: AsyncConnection, user_id: int) -> User:
    """PR 246: stamps the account as verified. The COALESCE keeps the first confirmation
    time if a second one (e.g. a stale link opened later) lands after it."""
    await conn.execute(
        "UPDATE users SET email_verified_at = COALESCE(email_verified_at, %s) WHERE id = %s",
        (datetime.now(UTC).isoformat(), user_id),
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def update_privacy_settings(
    conn: AsyncConnection,
    user_id: int,
    *,
    show_currently_reading: bool,
    show_library: bool,
    show_friends_activity_home: bool,
    show_friends: bool,
) -> User:
    """The four "Приватность" toggles (PR 124's original three plus PR 202's two, minus
    show_favorite since PR 293 - its column is left as it is) - independent of each
    other, so all four are always written together as a plain replace, not a partial
    update."""
    await conn.execute(
        "UPDATE users SET show_currently_reading = %s, show_library = %s, "
        "show_friends_activity_home = %s, show_friends = %s "
        "WHERE id = %s",
        # cast bool -> int: the column is INTEGER (0/1), not a native Postgres BOOLEAN -
        # see CLAUDE.md's PR 191 entry on why that stayed as-is - and unlike SQLite,
        # Postgres won't implicitly coerce a bound `True`/`False` into one.
        (
            int(show_currently_reading),
            int(show_library),
            int(show_friends_activity_home),
            int(show_friends),
            user_id,
        ),
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def update_notification_settings(
    conn: AsyncConnection,
    user_id: int,
    *,
    notifications_enabled: bool,
    do_not_disturb: bool,
) -> User:
    """The "Уведомления" settings section's two toggles (PR 171) - same "always write
    both together, not a partial update" shape as update_privacy_settings() above.

    Both flags only ever gate whether base.html renders the sidebar bell/panel -
    notify_comment_reaction() (app/db/notifications.py) writes a row regardless of either
    one. A reaction to someone's comment is a fact that already happened; pausing
    generation while a visitor has either flag set would mean it's gone for good once
    they turn the flag back off (there's no "catch up on what happened while muted" here),
    which is worse than just not showing it live. "Показывать уведомления" and
    "Не беспокоить" end up controlling the exact same thing today (there's no snooze
    timer/schedule yet) - the distinction is only in the settings copy (a standing
    preference vs. a temporary one), not in what either does."""
    await conn.execute(
        "UPDATE users SET notifications_enabled = %s, do_not_disturb = %s WHERE id = %s",
        (int(notifications_enabled), int(do_not_disturb), user_id),
    )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


async def update_user_timezone(conn: AsyncConnection, user_id: int, timezone: str) -> User:
    """PR 322: `timezone` is an IANA name the caller has already validated
    (app/timezones.py's is_valid_timezone())."""
    await conn.execute("UPDATE users SET timezone = %s WHERE id = %s", (timezone, user_id))
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # just updated
    return user


_USER_COLUMNS = (
    "id, email, password_hash, created_at, nickname, bio, avatar_path, "
    "show_currently_reading, show_library, "
    "show_friends_activity_home, show_friends, "
    "notifications_enabled, do_not_disturb, session_version, email_verified_at, timezone"
)


async def get_user_by_email(conn: AsyncConnection, email: str) -> User | None:
    cursor = await conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE email = %s",
        (_normalize_email(email),),
    )
    row = await cursor.fetchone()
    return _row_to_user(row) if row is not None else None


async def get_user_by_nickname(conn: AsyncConnection, nickname: str) -> User | None:
    """Case-insensitive, matching the partial unique index (0017) this backs - two
    accounts can't hold "Nick" and "nick" any more than they could hold the exact same
    string."""
    cursor = await conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE LOWER(nickname) = LOWER(%s)",
        (nickname,),
    )
    row = await cursor.fetchone()
    return _row_to_user(row) if row is not None else None


# PR 209: "Друзья" page's own nickname search - a hard cap so an empty/single-letter
# query (matching almost every nickname in the table) can't come back with the entire
# user base, not just a nicety for a genuinely narrow search.
_SEARCH_RESULT_LIMIT = 20


async def search_users_by_nickname(
    conn: AsyncConnection, query: str, limit: int = _SEARCH_RESULT_LIMIT
) -> list[User]:
    """Case-insensitive partial match, unlike `get_user_by_nickname()`'s exact one (that's
    for the registration/settings uniqueness check, PR 194 - a different job). A blank/
    whitespace-only `query` returns [] outright rather than reaching the database at all -
    `'%' || '' || '%'` is just `'%'`, which would otherwise ILIKE-match every non-NULL
    nickname in the table.

    The literal `%` characters below are doubled (`%%`) - psycopg's own `%s` placeholder
    syntax otherwise treats a bare `%` in the query text itself as the start of another
    placeholder it doesn't recognize."""
    query = query.strip()
    if not query:
        return []
    cursor = await conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE nickname ILIKE '%%' || %s || '%%' "
        "ORDER BY nickname LIMIT %s",
        (query, limit),
    )
    rows = await cursor.fetchall()
    return [_row_to_user(row) for row in rows]


async def get_user_by_id(conn: AsyncConnection, user_id: int) -> User | None:
    cursor = await conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE id = %s",
        (user_id,),
    )
    row = await cursor.fetchone()
    return _row_to_user(row) if row is not None else None


async def get_users_by_ids(conn: AsyncConnection, user_ids: list[int]) -> dict[int, User]:
    """Batch load users by id (eliminates N+1 lookups in friend feeds)."""
    if not user_ids:
        return {}
    cursor = await conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE id = ANY(%s)",
        (user_ids,),
    )
    rows = await cursor.fetchall()
    return {int(row["id"]): _row_to_user(row) for row in rows}


_USER_WITH_BAN_COLUMNS = (
    "u.id, u.email, u.password_hash, u.created_at, u.nickname, u.bio, u.avatar_path, "
    "u.show_currently_reading, u.show_library, "
    "u.show_friends_activity_home, u.show_friends, "
    "u.notifications_enabled, u.do_not_disturb, u.session_version, "
    "u.email_verified_at, u.timezone, "
    "b.id AS ban_id, b.reason AS ban_reason, b.created_at AS ban_created_at, "
    "b.expires_at AS ban_expires_at, b.lifted_at AS ban_lifted_at, "
    "b.lifted_reason AS ban_lifted_reason"
)


async def get_user_with_active_ban(
    conn: AsyncConnection, user_id: int, now: datetime | None = None
) -> tuple[User | None, Ban | None]:
    """Fetch a user and their currently active ban (if any) in a single round-trip."""
    at_iso = (now or datetime.now(UTC)).isoformat()
    cursor = await conn.execute(
        f"SELECT {_USER_WITH_BAN_COLUMNS} FROM users u "
        "LEFT JOIN LATERAL ("
        "  SELECT id, reason, created_at, expires_at, lifted_at, lifted_reason "
        "  FROM user_bans "
        "  WHERE user_id = u.id AND lifted_at IS NULL "
        "    AND (expires_at IS NULL OR expires_at > %s) "
        "  ORDER BY id DESC LIMIT 1"
        ") b ON TRUE "
        "WHERE u.id = %s",
        (at_iso, user_id),
    )
    row = await cursor.fetchone()
    if row is None:
        return None, None
    user = _row_to_user(row)
    ban = (
        Ban(
            id=row["ban_id"],
            user_id=user.id,
            reason=row["ban_reason"],
            created_at=row["ban_created_at"],
            expires_at=row["ban_expires_at"],
            lifted_at=row["ban_lifted_at"],
            lifted_reason=row["ban_lifted_reason"],
        )
        if row["ban_id"] is not None
        else None
    )
    return user, ban


def _row_to_user(row: dict[str, Any]) -> User:
    return User(
        id=row["id"],
        email=row["email"],
        password_hash=row["password_hash"],
        created_at=row["created_at"],
        nickname=row["nickname"],
        bio=row["bio"],
        avatar_path=row["avatar_path"],
        show_currently_reading=bool(row["show_currently_reading"]),
        show_library=bool(row["show_library"]),
        show_friends_activity_home=bool(row["show_friends_activity_home"]),
        show_friends=bool(row["show_friends"]),
        notifications_enabled=bool(row["notifications_enabled"]),
        do_not_disturb=bool(row["do_not_disturb"]),
        session_version=row["session_version"],
        email_verified_at=row["email_verified_at"],
        timezone=row["timezone"],
    )


def _normalize_email(email: str) -> str:
    return email.strip().lower()
