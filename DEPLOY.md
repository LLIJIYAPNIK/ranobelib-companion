# Deploying

This covers taking `webnovells.ru` from a bare VPS to a running site, and keeping it
running afterwards. It assumes no prior context about the project beyond what's in
`README.md`.

Not covered here, and deliberately not done yet - discussed separately and postponed:
backups (Postgres data, avatars, comment attachments), SSH/VPS hardening beyond the
minimal `ufw` rules below (no fail2ban, no key-only SSH enforcement), Docker log
rotation, and uptime monitoring.

## Prerequisites on the server

- Docker Engine + the Docker Compose plugin (`docker compose version` works)
- `nginx`
- `certbot` with its nginx plugin (`python3-certbot-nginx` on Debian/Ubuntu) - installing
  the `certbot` package on Debian/Ubuntu also installs and enables the `certbot.timer`
  systemd timer that renews certificates automatically; nothing else to set up for
  renewal
- `ufw`
- `git`

## DNS

Point an A record for `webnovells.ru` at the server's IP before running `certbot` below -
it validates ownership of the domain over HTTP, so it fails if the domain doesn't resolve
to this server yet. This deployment only serves the bare domain; there is no separate
`www.` A record or redirect set up.

## Configuration

The app reads all configuration from environment variables (`app/config.py`). Set
`ENVIRONMENT=production` to enable production-only behavior; **`SESSION_SECRET_KEY`
becomes required** when it's set (the app refuses to start without it, instead of
falling back to a random per-process key that would log every visitor out on each
deploy/restart), and the session cookie gets the `Secure` flag (so this should stay
unset for a plain `http://localhost` deployment - it would otherwise stop the browser
from ever sending the cookie back).

| Variable | Required | Default | Notes |
|---|---|---|---|
| `ENVIRONMENT` | no | (unset = development) | Set to `production` for a real deploy - see above. |
| `SESSION_SECRET_KEY` | **yes, in production** | random per process | Signs the session cookie. Must stay stable across restarts, or every visitor gets logged out on each deploy. |
| `CACHE_DIR` | no | `.ranobelib_cache` | SDK's public response cache (title/chapter data), shared across all users. Point at a persistent volume - it's wiped on every container restart otherwise. |
| `CACHE_TTL_SECONDS` | no | 6 hours | How long a cached API response is trusted before being re-fetched. |
| `MANGALIB_CACHE_DIR` | no | `.mangalib_cache` | MangaLib SDK's public response cache (manga metadata, chapter lists, page lists, image servers). Point at a persistent volume just like `CACHE_DIR`. |
| `MANGALIB_CACHE_TTL_SECONDS` | no | 6 hours | How long a cached MangaLib API response is trusted before being re-fetched. |
| `MANGA_EXPORT_MAX_CONCURRENT` | no | `auto` | Max concurrent whole-title manga CBZ/PDF export jobs. `auto` uses `1` without `ProxyPool` and automatically scales to `2–4` jobs with multi-IP `ProxyPool`; set an explicit integer to override. |
| `MANGA_EXPORT_MAX_QUEUED` | no | `5` | Max whole-title manga export jobs allowed to wait in queue before rejecting new requests with 429. |
| `MANGA_EXPORT_CACHE_DIR` | no | `.mangalib_export_cache` | Short-term cache directory for finished whole-title manga CBZ/PDF archives (mounted on `manga_export_cache_data` volume). |
| `MANGA_EXPORT_CACHE_TTL_SECONDS` | no | `7200` (2 hours) | TTL in seconds for cached whole-title manga archives (`0` disables export caching). |
| `MANGA_EXPORT_CACHE_MAX_BYTES` | no | `2147483648` (2 GiB) | Hard disk budget for cached manga archives; oldest-used files are evicted automatically when exceeded. |
| `LIBSOCIAL_PROXIES` | no | (unset) | Comma- or newline-separated HTTP/HTTPS/SOCKS5 proxy URLs for multi-IP `libsocial.ProxyPool` egress (`mangalib-python-sdk` & `ranobelib-python-sdk`). Credentials are never logged or shown in `/admin/system`. |
| `LIBSOCIAL_PROXIES_FILE` | no | (unset) | Optional path to a file with one proxy URL per line (`#` comments and blank lines ignored), merged and deduplicated with `LIBSOCIAL_PROXIES`. |
| `LIBSOCIAL_PROXY_INCLUDE_DIRECT` | no | `false` | If `true`, adds the server's own direct IP as an extra slot in `ProxyPool`. |
| `LIBSOCIAL_PROXY_SCOPE` | no | `all` | `all` routes both interactive (QoS priority) and bulk traffic through `ProxyPool`; `bulk` uses proxies only for bulk downloads/exports while keeping live readers direct. |
| `LIBSOCIAL_PROXY_REQUEST_DELAY` | no | `0.2` | Minimum per-`(proxy, host)` delay between request starts in seconds (`0.2` = safe 5 req/s per IP). |
| `ANILIBERTY_BASE_URL` | no | `https://aniliberty.top/api/v1` | Optional mirror override for `py-aniliberty` (e.g. `https://anilibria.top/api/v1`). |
| `ANILIBERTY_CACHE_DIR` | no | `.aniliberty_cache` | Persistent on-disk response cache for `py-aniliberty>=1.1.0` public GET endpoints (mounted on `aniliberty_cache_data` volume). |
| `ANILIBERTY_CACHE_TTL_SECONDS` | no | `1800` (30 minutes) | TTL in seconds for `py-aniliberty` on-disk and in-memory public response caches (`0` disables caching). |
| `DATABASE_URL` | no | `postgresql://postgres:postgres@localhost:5432/ranobelib_companion` | This app's own Postgres database (accounts, personal library, activity) - separate from `CACHE_DIR`. A real deploy should point this at a managed/persistent Postgres instance, not a container's own ephemeral storage. |
| `AVATAR_DIR` | no | `.ranobelib_avatars` | Uploaded profile avatars. Needs the same persistent-volume treatment. |
| `COMMENT_ATTACHMENT_DIR` | no | `.ranobelib_comment_attachments` | Converted comment attachments (GIF → silent looping mp4). Needs the same persistent-volume treatment. |
| `USER_TITLES_DIR` | no | `.ranobelib_user_titles` | Private user-uploaded EPUB books, covers and chapter images (issue 432). Kept outside `app/static` and never mounted publicly; needs a persistent volume. |
| `USER_EPUB_MAX_SIZE_BYTES` | no | `52428800` (50 MB) | Maximum size of an uploaded EPUB file in bytes. Matches nginx's `client_max_body_size 60m` with multipart framing headroom. |
| `SESSION_MAX_AGE_SECONDS` | no | 14 days | Session cookie lifetime for an ordinary login. |
| `SESSION_REMEMBER_MAX_AGE_SECONDS` | no | 90 days | Session cookie lifetime when "Запомнить меня" was checked. |
| `DOWNLOAD_FILE_TTL_SECONDS` | no | 30 minutes | Fallback cleanup window for an exported title's file if nobody comes back to download it. |
| `PASSWORD_RESET_TOKEN_TTL_SECONDS` | no | 1 hour | How long a "Забыли пароль?" link stays valid before it's rejected. |
| `EMAIL_VERIFICATION_TOKEN_TTL_SECONDS` | no | 24 hours | How long the registration confirmation link and code stay valid (PR 246). |
| `EMAIL_HOST` | **yes** | (unset) | SMTP host used to send password-reset and registration confirmation emails. Left unset, `app/email.py` logs the email instead of sending it - fine for local dev, not for a real deploy: without it, nobody can finish registering (PR 246 blocks login until the email is confirmed) or recover a forgotten password. Any SMTP-compatible transactional-email provider works. |
| `EMAIL_PORT` | no | 587 | SMTP port (submission with STARTTLS). |
| `EMAIL_USER` | no | (unset) | SMTP auth username, if the provider requires one. |
| `EMAIL_PASSWORD` | no | (unset) | SMTP auth password/API key. |
| `EMAIL_FROM` | no | `EMAIL_USER`, else `no-reply@webnovells.ru` | `From:` address on outgoing mail. |
| `ADMIN_PASSWORD` | no | (unset = panel off) | Password for the `/admin` panel (PR 324) - its own login, not a user account, nothing stored in the database. Unset or empty switches the panel off: every `/admin*` URL answers 404 like any unknown page, in production too. Set a long random value (e.g. `openssl rand -base64 24`); login attempts are throttled per IP, but the password is the only factor. Never logged. |
| `ADMIN_SESSION_TTL_SECONDS` | no | 2 hours | How long an admin login lasts before `/admin` asks for the password again. |
| `ADMIN_TIMEZONE` | no | `UTC` | IANA time zone (e.g. `Europe/Moscow`) the admin panel shows the server's date/time and groups its stats in. An unknown name falls back to UTC with a warning in the log. |
| `ADMIN_AUDIT_RETENTION_DAYS` | no | `365` | How many days the admin action log keeps an entry; older entries are removed at startup and then once a day. Anything but a positive whole number falls back to 365 with a warning. |
| `UVICORN_WORKERS` | no | `4` (in `docker-compose.yml`) | Number of `uvicorn` worker processes in the `app` web container (passed to `uvicorn` via `WEB_CONCURRENCY`). The separate `jobs` container always runs 1 worker on `127.0.0.1:8001` for whole-title downloads, exports, and `/admin`. |
| `APP_ROLE` | no | `all` | Process role (`all`, `web`, or `jobs`). Set to `web` on multi-worker web containers so only the single-worker `jobs` container runs daily background retention. |
| `DB_POOL_MIN_SIZE` / `DB_POOL_MAX_SIZE` | no | auto (`2` / `15` in compose) | Per-process PostgreSQL connection pool bounds; auto-scaled down when `WEB_CONCURRENCY > 1` so `workers * max_size` stays safely under `PG_MAX_CONNECTIONS` (default `150`). |

Local development also reads these same variables, but every one of them falls back to a
working default under the project directory except `DATABASE_URL` - see `README.md`'s
Development section. `EMAIL_HOST` is the one exception worth calling out again: its
"default" (unset) is a silent no-op send, not a working SMTP connection - fine while
developing (outside production the log line includes the email body, so a confirmation
link/code can be copied from the server log), but a real deploy must set the whole
`EMAIL_*` block - since PR 246 a new account can't log in until it confirms its email, so
without SMTP nobody can finish registering. A reset or confirmation link is only safe to
send once the site has its own HTTPS domain (see the DNS/TLS sections above) - sending one
over plain `http://` both looks like phishing and exposes the token itself in transit.

## First deploy

1. Clone the repository on the server and `cd` into it.

2. Create `.env` from `.env.example` and fill in real values - at minimum
   `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB` (matching the credentials encoded in
   `DATABASE_URL`), `ENVIRONMENT=production`, a generated `SESSION_SECRET_KEY` (e.g.
   `openssl rand -hex 32`), and `DATABASE_URL` pointing at the `db` service (e.g.
   `postgresql://postgres:<password>@db:5432/ranobelib_companion`). See the table above
   for the rest - their defaults are fine for a normal deploy.

   ```
   cp .env.example .env
   ```

3. Start the app and database:

   ```
   docker compose up -d --build
   ```

   The app applies its own database migrations on startup (`app/main.py`'s `lifespan()`
   calls `run_migrations()` every time it boots) - no separate migration step.

   This builds the image locally the first time. Once CD (below) has pushed at least one
   image to `ghcr.io/llijiyapnik/ranobelib-companion`, later `docker compose pull` calls
   will need to authenticate to it - a brand-new GHCR package is created **private** by
   default even though this repository is public. Either switch its visibility to Public
   (the package's own page on GitHub → Package settings → Change visibility), or run
   `docker login ghcr.io -u <github-username> -p <a PAT with read:packages>` once on the
   server - the login persists in its Docker credential store, no CI secret needed for
   this.

4. Install the nginx site config and get a certificate:

   ```
   sudo cp deploy/webnovells.ru.conf /etc/nginx/sites-available/webnovells.ru.conf
   sudo ln -s /etc/nginx/sites-available/webnovells.ru.conf /etc/nginx/sites-enabled/
   sudo nginx -t
   sudo systemctl reload nginx
   sudo certbot --nginx -d webnovells.ru --redirect
   ```

   `certbot` edits the deployed copy of the config in place to add the 443 server block
   and the HTTP→HTTPS redirect - the tracked `deploy/webnovells.ru.conf` in the repo
   stays the pre-TLS bootstrap version on purpose (see the comment at its top).

   **This `cp` is a one-time step for the first deploy only.** Once certbot has run, never
   re-run this `cp` (or otherwise overwrite `/etc/nginx/sites-available/webnovells.ru.conf`
   with the tracked file again) - it would silently discard the 443/TLS block certbot
   added, since the tracked copy still has none. Without a matching `server_name
   webnovells.ru` block on port 443, nginx falls back to whichever other HTTPS site on
   this server happens to be configured first (this has actually happened on this VPS,
   which also hosts other sites - `https://webnovells.ru` briefly served a different
   site's content until the 443 block was restored with `sudo certbot --nginx -d
   webnovells.ru --redirect`, run again with **option 1, "reinstall existing
   certificate"** - the certificate itself was still valid, only the nginx config needed
   redoing). See "Changing the nginx config after the first deploy" below for how to
   apply a change to `deploy/webnovells.ru.conf` safely instead.

5. Lock down the firewall:

   ```
   sudo ufw allow 22/tcp
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw enable
   ```

6. Verify: `https://webnovells.ru` loads, `http://webnovells.ru` redirects to `https://`,
   and `http://<server IP>:8000` does not respond at all (the app container only binds
   `127.0.0.1:8000`, per `docker-compose.yml`).

## Redeploying after changes

`.github/workflows/cd.yml` builds and pushes an image to GitHub Container Registry on
every push to `main` (i.e. every merged PR, after CI already passed on it) as
`ghcr.io/llijiyapnik/ranobelib-companion:latest`, using the workflow's own `GITHUB_TOKEN` -
no separate registry credential to provision. It then SSHes into the server and runs
`docker compose pull && docker compose up -d` in `~/ranobelib-companion` - an ordinary
merge to `main` deploys itself, no manual step needed. Migrations run automatically on
the app container's next startup, same as in the first deploy.

The workflow never sees or handles application secrets - it only tells the server to
pull the new image and restart; the server's own `.env`, already sitting there, supplies
everything the containers need. It also only pulls/restarts the **image** - a change to
`docker-compose.yml` itself needs a `git pull` on the server before the next
`docker compose up -d` picks it up.

It authenticates over SSH using three repository secrets, set under this repository's
**Settings → Secrets and variables → Actions**:

| Secret | Value |
|---|---|
| `DEPLOY_HOST` | Server hostname or IP |
| `DEPLOY_USER` | SSH user to deploy as |
| `DEPLOY_SSH_KEY` | Private key (PEM) for that user, authorized on the server |

To redeploy by hand instead (e.g. while debugging, or before those secrets exist):

```
git pull
docker compose up -d --build
```

## Changing the nginx config after the first deploy

Neither CD nor `docker compose up` ever touches nginx - it runs on the host, outside
Docker, and a PR that changes `deploy/webnovells.ru.conf` only updates the copy tracked in
the repo. Applying the change on the server is a manual step, and **it is not a plain
`cp`** once TLS is set up (see the warning in step 4 above): the deployed
`/etc/nginx/sites-available/webnovells.ru.conf` has certbot's 443/TLS block that the
tracked file deliberately doesn't carry, and a `cp` would delete it.

Instead, after `git pull` on the server:

1. `diff /etc/nginx/sites-available/webnovells.ru.conf deploy/webnovells.ru.conf` to see
   exactly what changed - it should be additions/edits inside the existing `listen 80`
   server block (e.g. a new `proxy_*` directive), not anything touching `listen 443`,
   `ssl_certificate`, or the redirect block, all of which are certbot's and aren't in the
   tracked file at all.
2. Apply just that diff to the deployed file by hand (a text editor over SSH, or `patch`),
   leaving certbot's 443 block untouched.
3. `sudo nginx -t && sudo systemctl reload nginx`.

If the 443 block is ever lost anyway (accidental `cp`, manual edit gone wrong), it doesn't
need a new certificate - `sudo certbot certificates` will still show the existing
`webnovells.ru` one as valid, and `sudo certbot --nginx -d webnovells.ru --redirect` (then
choosing **"reinstall existing certificate"** when asked) rebuilds just the nginx config
around it.
