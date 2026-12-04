# Security report

Scope: backend (auth, RBAC, validation, ingestion, configuration), frontend auth handling, Docker/Compose, CI, Git-tracked files.
Method: manual code review, secret/PII scan of all tracked files (`git grep` for key/token/password patterns, provider key
formats, private keys, JWTs, emails, external URLs), and automated tests for each fix. No production system or credential was used.

## 1. Fixed in this audit
| # | Severity | Issue | Fix | Test |
|---|---|---|---|---|
| S1 | High | `ENVIRONMENT=production` started with the default `SECRET_KEY` (`dev-insecure-change-me`) or any short key; the key signs JWTs **and** derives all device keys, so a known default = forgeable admin tokens and device keys. | `core/config.production_config_errors` refuses defaults and keys < 32 chars (value never echoed). | `test_production_refuses_default_or_short_secret_key` |
| S2 | Medium | CORS allowed the regex `https://gridwise-ai[a-z0-9-]*\.vercel\.app` – any Vercel project with that prefix (anyone can create one), tied to a deployment this repo does not control. | Exact origins by default; optional `CORS_ORIGIN_REGEX`. (Impact was limited: bearer tokens, `allow_credentials=False`.) | `test_cors_allows_configured_frontend_only` |
| S3 | Medium | Unauthenticated `POST /api/iot/ingest` cleared the analytics cache on **every** request (even rejected), letting anyone force repeated expensive pandas rebuilds (DoS amplification). | Invalidate only after a stored reading. | `test_rejected_ingestion_does_not_invalidate_analytics_cache` |
| S4 | Medium | No brute-force protection on `/api/auth/login`; unknown emails skipped bcrypt (timing-based user enumeration). | Per-(IP, email) limit (5 failures / 15 min → 429, configurable); dummy bcrypt verification for unknown emails. | `test_login_throttled_after_repeated_failures` |
| S5 | Medium | `PATCH /api/users/{id}` accepted `zone_manager` without a zone (user then sees nothing / inconsistent RBAC) and nonexistent zone ids (500 on PostgreSQL). | Validation (422). | `test_user_and_settings_patch_validation` |
| S6 | Low | Unbounded/unchecked inputs: building lat/lon on PATCH, operating hours, `days` on cooling/renewable/anomaly endpoints (CPU-heavy). | Range validation. | same test |
| S7 | Low | API container ran as root. | Dedicated UID 10001 user in `backend/Dockerfile`. | – (image build blocked by network, see testing report) |
| S8 | Low | Compose published PostgreSQL, Redis (no auth) and Mosquitto on all host interfaces with default passwords. | Ports bound to `127.0.0.1`; file labelled development-only. | `docker compose config` |
| S9 | Low | Build context included `.env`, `.venv`, `node_modules`, `.git`. | `.dockerignore`. | – |
| S10 | Low | `npx playwright test` would send requests to the original author's live deployment by default (`production.spec.ts`). | Opt-in via `E2E_BASE_URL` + `E2E_API_URL`. | Playwright run: 9 skipped |
| S11 | Low | Unreachable DB could hang start-up (availability). | `connect_timeout`. | `test_unreachable_database_is_reported_clearly` |

## 2. Verified as sound
* Passwords: bcrypt with per-hash salt; min length 10 for users, 12 for the bootstrap admin; never logged (tested); no public registration.
* JWT: HS256 with an explicit `algorithms=[...]` allow-list (prevents `alg` confusion), 8 h expiry, user re-loaded and `is_active` checked on every request.
* RBAC: role checks via `require(...)`; zone managers are scoped to one zone in every query path reviewed; viewers cannot see building-level residential data (tested).
* The per-user GET cache keys on the verified user id + role and is cleared by any successful write (incl. deactivating a user).
* IoT: HMAC device keys compared with `hmac.compare_digest`; source-label and meter-status checks; payload size bounded by schema; duplicates prevented by a unique constraint.
* SQL: SQLAlchemy expressions throughout; no string-built SQL from user input.
* Health endpoint exposes booleans only; bootstrap masks DB passwords (tested).
* Audit log records logins, failed logins and all administrative writes.

## 3. Git / repository scan
* **No secrets found** in tracked files (no API keys, tokens, private keys, JWTs or real passwords). Password-like strings are clearly labelled local-development fallbacks in `docker-compose.yml` (`gridwise_dev_pw`, `mqtt_dev_pw`), test fixtures, and the documented local demo password `Gridwise#Demo1` (only used by local seeding; the production bootstrap never creates demo accounts).
* **No personal data:** only `*@gridwise.demo` and `*@example.org` addresses.
* `.gitignore` covers `.env*`, databases, `data/synthetic/`, `.venv/`, `node_modules/`, build outputs and Playwright artefacts. Git history was not rewritten (one commit; nothing sensitive found in it).
* Tracked binaries are intentional: 4 model bundles (~6.5 MB), 11 screenshots, a 10 MB demo video.
* External references: the original upstream repository and its former Vercel/Render deployments – removed from instructions/defaults, kept as history in the README credits and `demo/README.md`.
* No LICENSE file: legal re-use terms are unstated (see README credits).

## 4. Open recommendations (not changed – larger design decisions)
| Priority | Recommendation |
|---|---|
| High | Store the session in an HttpOnly, Secure, SameSite cookie instead of `localStorage` (currently any XSS could read the token). Pair with CSRF protection. |
| High | Use separate secrets for JWT signing and device-key derivation, and store per-device random keys (hashed) in `meters.api_key_hash` (column exists but is unused) so keys can be rotated individually. |
| Medium | Replace `python-jose` (lightly maintained; past CVEs in JWE/ECDSA paths – not used here, but avoid the dependency) with PyJWT. |
| Medium | Move the login limiter to Redis (the in-process limiter does not work across multiple instances) and add a global rate limit on `/api/iot/ingest` at the proxy. |
| Medium | MQTT over TLS (8883) with per-device broker credentials/ACLs restricting each device to its own topic. |
| Medium | Token revocation (logout is client-side only; a stolen token is valid for up to 8 h). Shorter access tokens + refresh tokens. |
| Low | Add security headers (CSP, HSTS, X-Frame-Options) at the frontend host; dependency scanning (`pip-audit`, `npm audit`) in CI; drop test tools from the production image. |
| Low | `NEXT_PUBLIC_DEMO_PASSWORD` must never be set for a real deployment (it is embedded in the public bundle). |
