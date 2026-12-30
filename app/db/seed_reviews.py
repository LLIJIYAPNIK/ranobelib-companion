"""Idempotent editorial/community seed reviews for featured anime releases.

Runs automatically once on production startup (single-worker ``jobs`` or standalone
``APP_ROLE=all``) serialized with a Postgres advisory lock. Kept out of SQL migrations so
unit/integration Postgres tests always start with an empty ``users`` table unless they
explicitly invoke :func:`seed_initial_anime_reviews`.
"""

from __future__ import annotations

from dataclasses import dataclass

from psycopg import AsyncConnection

_SEED_LOCK_KEY = 732_948_103
# Locked non-loginable sentinel hash (bcrypt verifies against $2b$ hashes; a plain
# marker can never match any submitted password).
_LOCKED_PASSWORD_HASH = "!seed-review-account-no-login"


@dataclass(frozen=True)
class _SeedReviewer:
    email: str
    nickname: str
    bio: str
    created_at: str


@dataclass(frozen=True)
class _SeedReview:
    reviewer_email: str
    release_alias: str
    created_at: str
    body: str
    upvoters: tuple[str, ...] = ()


_SEED_REVIEWERS: tuple[_SeedReviewer, ...] = (
    _SeedReviewer(
        email="alisa.art@reviews.webnovells.ru",
        nickname="AlisaArt",
        bio="Люблю романтику, повседневность и хорошую режиссуру.",
        created_at="2026-10-12T10:15:00+00:00",
    ),
    _SeedReviewer(
        email="dmitry.v@reviews.webnovells.ru",
        nickname="dmitry_v",
        bio="Смотрю аниме и читаю мангу вечерами после работы.",
        created_at="2026-10-18T17:40:00+00:00",
    ),
    _SeedReviewer(
        email="kira.m@reviews.webnovells.ru",
        nickname="Kira_M",
        bio="Коллекционирую уютные тайтлы и саундтреки.",
        created_at="2026-11-02T14:20:00+00:00",
    ),
    _SeedReviewer(
        email="soren.k@reviews.webnovells.ru",
        nickname="soren_k",
        bio="Ценю крепкий сценарий и честные эмоции без фальши.",
        created_at="2026-11-11T19:05:00+00:00",
    ),
)

_SEED_REVIEWS: tuple[_SeedReview, ...] = (
    _SeedReview(
        reviewer_email="alisa.art@reviews.webnovells.ru",
        release_alias="sono-bisque-doll-wa-koi-wo-suru",
        created_at="2026-12-20T18:10:00+00:00",
        body=(
            "Редкий случай, когда ромком подкупает не неловкими штампами, а искренним "
            "уважением героев к увлечениям друг друга. Вакана не пытается «переделать» Марин, "
            "а Марин с первой серии принимает его страсть к куклам хина без тени насмешки — "
            "и именно из этого рождается химия, которой веришь.\n\n"
            "Отдельное удовольствие — работа CloverWorks со светом, тканями и мимикой. "
            "Сцены в мастерской, где Годзё выбирает материал или расписывает глаза кукле, "
            "сняты с таким же трепетом, как самые трогательные романтические моменты."
        ),
        upvoters=(
            "dmitry.v@reviews.webnovells.ru",
            "kira.m@reviews.webnovells.ru",
            "soren.k@reviews.webnovells.ru",
        ),
    ),
    _SeedReview(
        reviewer_email="dmitry.v@reviews.webnovells.ru",
        release_alias="sono-bisque-doll-wa-koi-wo-suru",
        created_at="2026-12-22T20:35:00+00:00",
        body=(
            "Заходил ради лёгкой романтики на вечер, а в итоге с интересом следил за тем, "
            "как шьются костюмы, подбираются парики и выставляется свет для съёмки. Автору "
            "реально есть что рассказать про косплей изнутри — без снобизма и с любовью к "
            "ремеслу.\n\n"
            "Арка Ваканы от замкнутого парня, который стесняется собственного хобби, до "
            "человека, горящего общим делом, получилась удивительно тёплой. Финальные серии "
            "первого сезона вообще идеальны по настроению."
        ),
        upvoters=(
            "alisa.art@reviews.webnovells.ru",
            "kira.m@reviews.webnovells.ru",
        ),
    ),
    _SeedReview(
        reviewer_email="kira.m@reviews.webnovells.ru",
        release_alias="sono-bisque-doll-wa-koi-wo-suru",
        created_at="2026-12-25T15:50:00+00:00",
        body=(
            "Марин Китагава легко могла бы остаться просто «идеальной гяру с обложки», но "
            "сериал постоянно показывает её живой: она забывает про дедлайны, искренне "
            "переживает, когда нагоняет на Годзё лишнюю нагрузку, и по-детски радуется "
            "мелочам.\n\n"
            "Саундтрек и летний фестиваль под конец сезона оставляют то самое уютное "
            "послевкусие, после которого хочется сразу перечитать мангу или включить "
            "продолжение."
        ),
        upvoters=("alisa.art@reviews.webnovells.ru",),
    ),
    _SeedReview(
        reviewer_email="soren.k@reviews.webnovells.ru",
        release_alias="sono-bisque-doll-wa-koi-wo-suru",
        created_at="2026-12-27T11:20:00+00:00",
        body=(
            "По атмосфере и анимации — одна из самых красивых повседневных романтик "
            "последних лет. Фансервиса местами больше, чем нужно для сюжета, и кому-то это "
            "может мешать, но за ним всё равно стоит очень доброе и честное кино про "
            "принятие себя. Если перетерпеть пару чересчур откровенных сцен в первых сериях, "
            "дальше сериал полностью раскрывается."
        ),
        upvoters=("dmitry.v@reviews.webnovells.ru",),
    ),
    _SeedReview(
        reviewer_email="alisa.art@reviews.webnovells.ru",
        release_alias="sono-bisque-doll-wa-koi-wo-suru-season-2",
        created_at="2026-12-28T16:40:00+00:00",
        body=(
            "Второй сезон отлично держит планку первого: больше классных второстепенных "
            "персонажей, новые сложные образы и ещё заметнее, насколько увереннее стал сам "
            "Годзё. CloverWorks снова выкладываются в деталях мимики и постановки кадра."
        ),
        upvoters=(
            "dmitry.v@reviews.webnovells.ru",
            "kira.m@reviews.webnovells.ru",
        ),
    ),
    _SeedReview(
        reviewer_email="dmitry.v@reviews.webnovells.ru",
        release_alias="sono-bisque-doll-wa-koi-wo-suru-season-2",
        created_at="2026-12-29T19:15:00+00:00",
        body=(
            "Радует, что продолжение не сбавило темп и не скатилось в бесконечное "
            "топтание на месте. Косплей-проекты стали масштабнее, а взаимодействие Марин и "
            "Ваканы ощущается ещё теплее и естественнее."
        ),
        upvoters=("alisa.art@reviews.webnovells.ru",),
    ),
)


async def seed_initial_anime_reviews(conn: AsyncConnection) -> int:
    """Ensure featured anime reviews exist in ``anime_comments`` (idempotent).

    Returns the number of newly inserted review rows (``0`` on repeat calls).
    """
    await conn.execute("SELECT pg_advisory_lock(%s)", (_SEED_LOCK_KEY,))
    inserted = 0
    try:
        user_ids: dict[str, int] = {}
        for reviewer in _SEED_REVIEWERS:
            await conn.execute(
                "INSERT INTO users (email, password_hash, created_at, nickname, bio, "
                "email_verified_at) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (email) DO NOTHING",
                (
                    reviewer.email,
                    _LOCKED_PASSWORD_HASH,
                    reviewer.created_at,
                    reviewer.nickname,
                    reviewer.bio,
                    reviewer.created_at,
                ),
            )
            cur = await conn.execute("SELECT id FROM users WHERE email = %s", (reviewer.email,))
            row = await cur.fetchone()
            if row is not None:
                user_ids[reviewer.email] = int(row["id"])

        for review in _SEED_REVIEWS:
            author_id = user_ids.get(review.reviewer_email)
            if author_id is None:
                continue
            existing_cur = await conn.execute(
                "SELECT id FROM anime_comments "
                "WHERE user_id = %s AND release_alias = %s AND episode_id = '' "
                "AND parent_comment_id IS NULL "
                "LIMIT 1",
                (author_id, review.release_alias),
            )
            existing = await existing_cur.fetchone()
            if existing is not None:
                comment_id = int(existing["id"])
            else:
                ins_cur = await conn.execute(
                    "INSERT INTO anime_comments "
                    "(user_id, release_alias, episode_id, parent_comment_id, body, created_at) "
                    "VALUES (%s, %s, '', NULL, %s, %s) RETURNING id",
                    (author_id, review.release_alias, review.body, review.created_at),
                )
                ins_row = await ins_cur.fetchone()
                if ins_row is None:
                    continue
                comment_id = int(ins_row["id"])
                inserted += 1

            for voter_email in review.upvoters:
                voter_id = user_ids.get(voter_email)
                if voter_id is None:
                    continue
                await conn.execute(
                    "INSERT INTO anime_comment_reactions (comment_id, user_id, value, created_at) "
                    "VALUES (%s, %s, 1, %s) "
                    "ON CONFLICT (comment_id, user_id) DO NOTHING",
                    (comment_id, voter_id, review.created_at),
                )
    finally:
        await conn.execute("SELECT pg_advisory_unlock(%s)", (_SEED_LOCK_KEY,))
    return inserted
