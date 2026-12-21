# SwipeCull Production Deployment Readiness Audit

- **Audit date:** 2026-12-21
- **Baseline commit:** `8350a99` (branch `gOps132/swipecull-oauth-audit`, based on `main`)
- **Scope:** docs-only audit. No application code, tests, dependencies or workflows were changed.
- Companion document: [`GOOGLE_OAUTH_VERIFICATION.md`](GOOGLE_OAUTH_VERIFICATION.md)

> **Verdict: not ready for production.** Functionality and tests pass locally, but the
> app has no production server or static-file pipeline, ships insecure defaults
> (`DEBUG=True`, a hard-coded `SECRET_KEY`, `ALLOWED_HOSTS=*`), stores Google OAuth
> tokens in plaintext, never revokes them at Google, has no privacy policy/terms pages
> (which Google OAuth verification requires), and `manage.py check --deploy` fails.

## 0. Verification record

An earlier draft of this file existed untracked in the worktree. Every claim in it was
re-checked against the code and commands below. Corrections are noted inline (for example the
Django version, and the previously missing OAuth-token and Google-Sign-In findings).

Environment: macOS, Python `3.12.14` in a throwaway venv outside the repo
(`/opt/homebrew/bin/python3.12 -m venv /tmp/sc-venv && pip install -r requirements.txt`).
Resolved versions: Django `6.1.4`, django-allauth `65.23.2`, dj-database-url `3.2.0`,
Pillow `13.0.0`, psycopg2-binary `2.9.13`, requests `2.34.2`. Node `v22.23.1`.
No `.env` file was present, so all settings were at their code defaults.

| Command | Result |
| :-- | :-- |
| `python manage.py test` | **OK**: `Ran 36 tests`, no failures |
| `node --test tests/home-swipe.test.cjs` | **OK**: 7 tests, 7 pass, 0 fail |
| `python manage.py makemigrations --check --dry-run` | `No changes detected` |
| `python manage.py check --deploy` (defaults) | **FAILS**: 1 error (`mail.E001`) + 6 warnings (`security.W004`, `W008`, `W009`, `W012`, `W016`, `W018`) |
| `DEBUG=False SECRET_KEY=x python manage.py check --deploy` | **FAILS**: 1 error (`mail.E001`) + 5 warnings (`W018` clears; `W009` still fires because the key is short) |
| `python manage.py collectstatic --dry-run --noinput` | **FAILS**: `ImproperlyConfigured: ... without having set the STATIC_ROOT setting` |

Note: `node --test tests/` (directory form) fails on Node 22 ("test failed", 0 tests run); use the explicit
file path above. There is no `package.json`, so no `npm test` script exists.

Not verified (needs a real host or credentials): live Google OAuth round trip, Postgres
behaviour behind a pooler, TLS/proxy header behaviour, behaviour under gunicorn load.

---

## 1. Critical / Blockers

### B1. `check --deploy` fails: development email backend (`mail.E001`)
- `config/settings.py:135-139` sets `MAILERS['default']['BACKEND']` to the console backend. Django 6.1's
  deploy check treats this as an **error**.
- No code sends email today (`UserSettings.email_notifications`, `apps/user_settings/models.py:8`, is a
  stored flag only), so this is a check failure rather than a runtime failure.
- Fix: read the backend from env (SMTP/transactional provider) when `DEBUG` is false, or remove the
  unused `MAILERS` block so the check passes. Password reset and account email need a real backend anyway.

### B2. Insecure defaults: `DEBUG`, `SECRET_KEY`, `ALLOWED_HOSTS`
- `config/settings.py:19`: `SECRET_KEY` falls back to a hard-coded `django-insecure-...` string that is in git history.
  Anyone can forge sessions and the signed Drive folder keys (`apps/home/views.py:655-663`, `signing.dumps` at
  `apps/home/views.py:811` and `:873`).
- `config/settings.py:21`: `DEBUG` defaults to **True** when the env var is unset (`os.getenv('DEBUG', 'True') == 'True'`). A deploy that forgets
  the variable serves debug pages and settings.
- `config/settings.py:23`: `ALLOWED_HOSTS` defaults to `['*']`. This also feeds
  `request.build_absolute_uri()` in `_get_google_redirect_uri` (`apps/home/views.py:575-577`) when
  `GOOGLE_REDIRECT_URI` is unset, so a spoofed `Host` header changes the `redirect_uri` the app sends to Google.
- `.env.example:2-3` sets `DEBUG=True` and `SECRET_KEY=your-secret-key-here`, which invites copying unsafe values.
- Fix: default `DEBUG` to false; raise `ImproperlyConfigured` when not debugging and `SECRET_KEY`/`ALLOWED_HOSTS`
  are missing; require `GOOGLE_REDIRECT_URI` in production; rotate the key (assume the committed one is burned).

### B3. No production web server, packaging or release process
- `requirements.txt:1-9` has no WSGI/ASGI server. Open `>=` ranges and no lockfile make builds non-reproducible.
  `django-allauth` is listed (`requirements.txt:4`) but not in `INSTALLED_APPS` and not imported anywhere
  (`grep -rn allauth` finds only `requirements.txt`).
- No `Dockerfile`, `Procfile`, `docker-compose.yml`, `render.yaml`, `fly.toml`, `pyproject.toml`, `.python-version`
  or `.github/` exist in the repo (checked with `git ls-files` and `ls`). `config/wsgi.py` exposes `application`.
- Fix: add `gunicorn`, pin versions (lockfile or `==` pins), add a deploy manifest that runs
  `migrate` and `collectstatic` at release, and set Python to 3.12 (Django 6.1 needs >= 3.12).

### B4. Static files cannot be collected or served with `DEBUG=False`
- `config/settings.py:125-129`: `STATIC_URL = 'static/'`, `STATICFILES_DIRS` set, **no `STATIC_ROOT`**, no WhiteNoise/CDN.
  `collectstatic` fails (see table) and `runserver`-style static serving stops when `DEBUG=False`.
- Fix: `STATIC_URL = '/static/'`, `STATIC_ROOT = BASE_DIR / 'staticfiles'`, add WhiteNoise after `SecurityMiddleware`
  (or serve via nginx/CDN).

### B5. Google OAuth tokens: plaintext at rest and never revoked at Google
- `apps/home/models.py:17-18`: `access_token` and `refresh_token` are plain `TextField`s in `drive_connection`. A DB dump or
  SQL injection leaks long-lived Drive access (refresh tokens with scope `.../auth/drive`, see
  [`GOOGLE_OAUTH_VERIFICATION.md`](GOOGLE_OAUTH_VERIFICATION.md)). Google's policy expects user data to be secure in transit and at rest.
- `apps/home/views.py:641-652` (`google_drive_disconnect`) only blanks the local columns. There is **no call to
  `https://oauth2.googleapis.com/revoke`** anywhere (`grep -rn revoke apps` returns nothing), so the grant stays live in the
  user's Google account after "Disconnect".
- No data-deletion path: deleting a user cascades the `DriveConnection` row, but nothing revokes the token first.
- Fix: encrypt tokens at rest (field-level encryption with a key from env/KMS), call the revoke endpoint on disconnect and
  account deletion, and handle `invalid_grant` on refresh (`apps/home/drive_service.py:85-86` raises, but the stale connection stays `is_active`).

### B6. No privacy policy or terms of service (blocks Google OAuth verification)
- No route, template or link for either (`grep -rni "privacy\|terms" templates apps config` finds nothing relevant).
  Google requires a privacy policy linked from the consent screen and homepage for any production external app that
  requests sensitive or restricted scopes (see companion doc).
- Fix: publish privacy policy and ToS pages on the production domain, link them from the footer and login/register pages.

---

## 2. High

### H1. Cookie, HTTPS and header hardening missing (`check --deploy` warnings W004, W008, W012, W016)
- `config/settings.py` sets none of `SECURE_HSTS_SECONDS`, `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`,
  `CSRF_COOKIE_SECURE`, `SECURE_PROXY_SSL_HEADER`, `CSRF_TRUSTED_ORIGINS`.
- Fix: set them from `not DEBUG`. Behind a TLS-terminating proxy, add `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`;
  without it `SECURE_SSL_REDIRECT` loops. Ramp HSTS gradually (start at 3600). Keep session cookie `SameSite=Lax`
  (Django default) so the OAuth redirect back to `/drive/callback/` carries the session holding `google_oauth_state`
  (`apps/home/views.py:590-591`, checked at `:604-608`).

### H2. Database configuration
- `config/settings.py:77-94`: falls back to SQLite when `DATABASE_URL` is unset, and `db.sqlite3` is in the repo directory
  (git-ignored: `.gitignore:10`). On ephemeral PaaS disks this silently loses data; also write locks under concurrency
  (`SwipeDecision`, `DriveImport`).
- With `DATABASE_URL` set: `conn_max_age=600`, `ssl_require=True`, `DISABLE_SERVER_SIDE_CURSORS=True`. `conn_max_age`
  with a transaction-mode pooler (for example Supabase port 6543) can misbehave; make it env-configurable and consider
  `CONN_HEALTH_CHECKS`. `config/settings.py:82` is a redundant `os.environ.get('DATABASE_URL', DATABASE_URL)`.
- Fix: require `DATABASE_URL` when `DEBUG` is false.

### H3. Long synchronous Drive work inside request handlers
- `REQUEST_TIMEOUT = 15` per Drive call (`apps/home/drive_service.py:15`). `finalize_session` loops one HTTP call per
  trashed photo (`apps/home/views.py:376-389`; `move_drive_file` makes two calls per file, `apps/home/drive_service.py:400,418`).
  `sync_folder_files` can make several paged calls plus `update_or_create` per file (`apps/home/views.py:210`, `drive_service.py:219-261`).
  With default gunicorn sync workers and a ~30 s proxy timeout, a 100-file finalize can time out mid-way, leaving some files moved/trashed in Drive
  and the matching `MediaFile` rows not yet deleted.
- Fix: run gunicorn with threads and a larger timeout as a stopgap; longer term move cleanup to a background job or chunk it.

### H4. Media (avatars) not served in production, unbounded uploads
- `apps/profile/models.py:9` stores `ImageField(upload_to='profile/')`; `config/settings.py:131-132` `MEDIA_URL = 'media/'` (no leading slash)
  and `MEDIA_ROOT = BASE_DIR / 'media'`. `config/urls.py:21-22` serves media only when `settings.DEBUG`.
  `apps/profile/forms.py:5-13` adds no size/type limit (beyond Django's `ImageField` check).
- Fix: object storage (`django-storages`) or a reverse-proxy media route; add max file size validation; make `MEDIA_URL = '/media/'`.

### H5. Google Sign-In is not implemented (documentation/expectation gap)
- Login button: `templates/login/login.html:75-81` is `disabled` and labelled "(Coming soon)". Register button
  (`templates/register/register.html:76-79`) is an enabled `<button type="button">` with no handler or form. No view requests
  `openid`, `email` or `profile`. Authentication is Django username/password (`apps/login/views.py`, `apps/register/views.py`).
- Impact: the only Google scope in the product today is Drive (`config/settings.py:149-151`). Clicking "Sign up with Google" does nothing, which is also
  a poor look during OAuth review. Either hide/disable the register button or implement sign-in before submitting for review.

### H6. No rate limiting or brute-force protection
- `/login/` and `/register/` (`apps/register/views.py:5-14` uses bare `UserCreationForm`, open sign-up, no email verification, no CAPTCHA)
  and the Drive endpoints have no throttling. Authenticated users can drive many Drive API calls via `/drive/contents/` and previews.
- Fix: rate limit at the proxy or with `django-axes`/`django-ratelimit`; consider email verification.

### H7. No CI
- No `.github/workflows/` (checked). Tests, `makemigrations --check`, `check --deploy` and dependency scanning are never run automatically.
  (Out of scope to add here; the task forbids touching workflows.)

---

## 3. Medium

- **M1. Google error bodies surfaced to users and logs.** `apps/home/drive_service.py:66,86,126,243,366,390,409,427` embed `resp.text`
  in `DriveAPIError`, and views flash it (`apps/home/views.py:212,618`). Return generic text to users; log details server-side.
- **M2. No `LOGGING` config and no error tracker** (`config/settings.py` has none). Add stdout logging and Sentry or equivalent.
- **M3. No health endpoint.** `config/urls.py:12-19` has no unauthenticated `/healthz`; `/` redirects to `/login/` for anonymous users
  (`@login_required`, `apps/home/views.py:166`), which breaks `200`-based health checks.
- **M4. `create_session` trusts `drive_folder_id` from the POST body.** `apps/home/views.py:188` passes it to
  `sync_folder_files` (`drive_service.py:222` only escapes `'`, not backslashes), unlike the signed-key flow used for imports and moves
  (`_picker_folder`, `views.py:659-663`, which also calls `valid_drive_id`). Impact is limited to the user's own Drive but it should be validated the same way.
- **M5. Frontend depends on third-party hosts.** Tailwind Play CDN script in 8 templates (`templates/home/home.html:18`, `analytics.html:13`,
  `decision_log.html:13`, `sessions_with_decisions.html:13`, `templates/login/login.html:11`, `templates/register/register.html:11`,
  `templates/profile/profile.html:17`, `templates/user_settings/settings.html:17`). The Play CDN is documented by Tailwind as not for production
  and blocks a strict CSP. Also hotlinked: `templates/login/login.html:77` (cdn.21st.dev) and `:93`, `templates/register/register.html:92` (Unsplash),
  `templates/register/register.html:78` (gstatic), demo thumbnails `apps/home/services.py:22` (picsum.photos), Google Fonts. Compile Tailwind at build time and self-host assets.
- **M6. No security headers beyond Django defaults** (no CSP, no `Referrer-Policy` override; `XFrameOptionsMiddleware` is on, `settings.py:50`).
- **M7. Demo-mode token sentinel.** `apps/home/views.py:231-235` creates `DriveConnection(access_token='demo-token')`; `is_real_connection`
  (`drive_service.py:27-35`) compares against `'demo'`/`'demo-token'`. Works, but a flag column would be safer than a magic string.
- **M8. Sequential, uncached `drive_file_preview` proxy.** Each preview triggers Drive calls on the web worker (`views.py:880-911`); set
  expectations for capacity, and cache thumbnails if traffic grows.

## 4. Low / Nice-to-have

- `STATIC_URL`/`MEDIA_URL` are relative (`settings.py:125,131`); use leading slashes.
- `settings.py:145-151` lists only `https://www.googleapis.com/auth/drive`; no `include_granted_scopes` or incremental auth (see companion doc).
- `manage.py` default `TIME_ZONE='UTC'` is fine; no changes needed.
- Add `.python-version`, a `Makefile`/scripts for release steps, and a `CHANGELOG`.
- README has no deployment section; add one once B3/B4 land.

---

## 5. Suggested order of work

1. B2, B1, H1: settings hardening (env-driven, fail closed). Re-run `check --deploy` until clean.
2. B3, B4, H2: gunicorn, pinned deps, static pipeline, Postgres required; add deploy manifest.
3. B5: token encryption + revocation + invalid-grant handling.
4. B6 + OAuth verification prerequisites (see companion doc); decide drive scope strategy first, since it changes B5's urgency.
5. H3, H4, H6, M-series.
