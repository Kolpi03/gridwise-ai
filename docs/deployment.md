# Deployment

There is **no maintained public deployment** of this repository. Earlier versions of this file described a Vercel + Render
deployment owned by the original upstream author (see "Project history" in the README); those URLs are not controlled by
this repository's maintainer and are intentionally not listed here. The instructions below describe how *you* can deploy it.

## Option A – local stack with Docker Compose (development only)
```bash
cp .env.example .env        # set POSTGRES_PASSWORD, MQTT_PASSWORD, SECRET_KEY to your own values
docker compose up --build   # API :8000, PostgreSQL, Redis, Mosquitto (authenticated), Celery worker, MQTT ingest worker
```
All ports are bound to `127.0.0.1`. The compose file contains development fallback passwords; it is not a production setup.
The API container runs `python -m backend.app.bootstrap` (migrations → first admin → optional seed) and then uvicorn as an
unprivileged user. To load the simulated demo data set `SEED_DEMO_DATA=true` (and `SEED_DEMO_USERS=true` for the demo accounts).

## Option B – hosted (example: Vercel for the frontend, Render/any Docker host for the API)
| Piece | Notes |
|---|---|
| Frontend | Build with Root Directory `frontend`. Set `NEXT_PUBLIC_API_URL=https://<your-api>` **before** building (it is inlined at build time). |
| API | Docker image from `backend/Dockerfile` (build context = repo root). `render.yaml` is a Render Blueprint example. Health check: `/api/health`. |
| Database | Managed PostgreSQL; pass its URL as `DATABASE_URL`. |
| MQTT broker / workers | Need a persistent host (not serverless). Use TLS (port 8883) and per-device credentials in production. |

### Required API environment
| Variable | Value |
|---|---|
| `ENVIRONMENT` | `production` – refuses SQLite and a default/short `SECRET_KEY`; schema managed by Alembic only |
| `DATABASE_URL` | PostgreSQL URL (secret) |
| `SECRET_KEY` | ≥ 32 random characters (secret). Signs JWTs **and** derives device keys: rotating it invalidates sessions and all device keys |
| `FRONTEND_URL` | your frontend origin (CORS). Extra origins: `EXTRA_CORS_ORIGINS`; preview-URL patterns only via `CORS_ORIGIN_REGEX` |
| `GRIDWISE_ADMIN_EMAIL`, `GRIDWISE_ADMIN_PASSWORD` | first Super Administrator (secrets, password ≥ 12 chars); can be removed after first login |
| `SEED_DEMO_DATA` | `true` only for a demonstration instance (loads SIMULATED data into an empty database) |
| `DEMO_MODE` | `true` labels responses as simulated demonstration data |

## What happens when the API container starts
1. Waits for PostgreSQL (10 attempts, `DB_CONNECT_TIMEOUT` seconds each) and fails fast with a clear message (password masked).
2. Runs Alembic migrations (adopting a `create_all` schema with `stamp head` if needed; no data touched).
3. Creates the first Super Administrator from the env vars (idempotent: an existing email is never modified, the password is never reset or logged).
4. If `SEED_DEMO_DATA=true` and no completed seed exists: loads the simulated campus (35 buildings, 302k readings), runs model
   inference and writes a `seed_complete` marker; half-finished seeds are redone; refuses if any non-simulated data exists.

Local equivalent for the first admin: `GRIDWISE_ADMIN_PASSWORD=… python -m backend.app.cli create-admin --email you@org`.

## Notes
* The image regenerates the simulated dataset at build time (`scripts/generate_data.py`) and includes the committed model
  artifacts. Model bundles are platform-portable (`ml/serialization.py`).
* Free hosting tiers sleep when idle and have ~512 MB RAM; the API bounds worker threads (`API_THREADS`, default 6) and builds one cached analytics frame.
* The login rate limiter is in-process; with several API instances put a rate limit in the reverse proxy or move it to Redis.
