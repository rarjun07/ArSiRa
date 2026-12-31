# Portfolio CMS Backend

FastAPI backend for the custom portfolio CMS.

## Day 1 Scope

- FastAPI app setup.
- PostgreSQL database configuration.
- SQLAlchemy async engine and session dependency.
- Basic health endpoints.
- Project folder structure for future CMS modules.

## Setup

1. Create a virtual environment:

```bash
python3 -m venv .venv
```

2. Activate it:

```bash
source .venv/bin/activate
```

3. Install dependencies:

```bash
pip install -e ".[dev]"
```

4. For a new local setup, copy the example if you do not already have a `.env` file:

```bash
cp -n .env.example .env
```

5. Set `APP_ENV=local` and update `DATABASE_URL` in `.env`. Set a persistent local signing key as described below if you want logins to survive restarts.

6. Run the app:

```bash
uvicorn app.main:app --reload
```

## Runtime environments

Every process must supply `APP_ENV` through the environment or the working directory's
`.env` file. Missing, blank and unknown names stop startup. Names are case-insensitive
and surrounding whitespace is ignored. `DEBUG` defaults to false.

| `APP_ENV` | `DEBUG=true` | Signing key |
| --- | --- | --- |
| `local`, `dev`, `development` | Allowed | A missing key or the local example placeholder generates a key per process |
| `test` | Allowed | Same fallback as local development |
| `staging`, `prod`, `production` | Rejected | An explicit strong key is required |

The backend test suite selects `test` before importing the application. Render selects
`production` and generates the signing key. Docker Compose supplies `production` by
default and requires a signing key. Both deployment configurations disable debug by
default. The startup script uses the supplied settings. For a standalone container,
provide the environment, debug setting and key explicitly. Keep local `.env` files
out of deployments.

## JWT configuration

For local development, generate a signing key in the shell before starting Uvicorn.
The following command sets the variable without displaying the key.

```bash
export SECRET_KEY="$(openssl rand -hex 32)"
```

Keep the same key across workers and restarts if sessions should persist. Keep it in a
local secret manager or the ignored `backend/.env` file. Never commit it. Restarting
a process that uses a generated development key invalidates its tokens.

For production, set `APP_ENV=production` and `DEBUG=false`. For staging, use
`APP_ENV=staging` and `DEBUG=false`. Inject a separate `SECRET_KEY` for each
environment through the deployment secret manager. Generate it from at least
32 random bytes. Startup rejects missing keys, known placeholders, single-character
repetitions and keys shorter than 32 UTF-8 bytes after trimming.
Changing the production signing key invalidates all existing access and refresh JWTs.

| Variable | Default | Accepted values |
| --- | --- | --- |
| `JWT_ALGORITHM` | HS256 | HS256 only |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 30 | 1–60 minutes |
| `REFRESH_TOKEN_EXPIRE_DAYS` | 7 | 1–30 days |

## Authentication rate-limit storage foundation

The PostgreSQL rate-limit bucket tables and standalone counter service are storage
foundation only. Login, refresh and logout do not call the service in this release.
`AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS` defaults to 10,000 only in local/test
environments and remains unset in staging/production. The storage service rejects
calls without an explicit capacity. `AUTH_RATE_LIMIT_CLEANUP_BATCH_SIZE` defaults
to 500. The capacity value is not a production recommendation; measure database
storage and headroom before configuring or integrating request limits in a deployment.
Bucket identity includes category, HMAC digest, window duration and window start.
The migration backfills durations from existing bucket expiry values. Cleanup calls
serialize on the capacity row; within each bounded batch, `SKIP LOCKED` avoids waiting
on bucket rows held by a concurrent counter update. A commit exception is propagated
without retry because PostgreSQL may have committed before its acknowledgement was lost.
The caller must treat that outcome as uncertain. The test injects an exception after a
real commit to verify propagation and no retry; it does not simulate a network failure.

Both token types require a canonical positive user ID in `sub`, the correct `type`,
and integer Unix timestamps in `iat` and `exp`. Issuance allows 30 seconds of clock skew.
Expiration has no grace period. Reducing a lifetime also rejects existing tokens whose
original duration exceeds the new limit.

Refresh issues another token pair. Previously issued refresh tokens remain usable
until expiration while the account is active and authorized. There is no refresh-token
rotation or server-side revocation.

## Create First Admin

After PostgreSQL is running and `.env` is configured:

```bash
python scripts/create_admin.py --email admin@example.com --username admin --full-name "Admin User"
```

## Endpoints

- `GET /health` - app health check
- `GET /health/db` - database connectivity check
- `POST /api/v1/upload/image` - protected image upload
- `POST /api/v1/contact` - public contact message submission
- `POST /api/v1/auth/login` - admin login with username/email and password
- `POST /api/v1/auth/refresh` - refresh access token
- `GET /api/v1/auth/me` - protected current admin user check
- `GET`, `PUT /api/v1/about` - portfolio about content
- `GET`, `POST /api/v1/skills` - skill records
- `GET`, `PUT`, `DELETE /api/v1/skills/{skill_id}` - single skill record
- `GET`, `POST /api/v1/projects` - project records
- `GET`, `PUT`, `DELETE /api/v1/projects/{project_id}` - single project record
- `GET`, `POST /api/v1/blogs` - blog records
- `GET`, `PUT`, `DELETE /api/v1/blogs/{blog_id}` - single blog record
- `GET`, `POST /api/v1/experience` - experience records
- `GET`, `PUT`, `DELETE /api/v1/experience/{experience_id}` - single experience record
- `GET`, `POST /api/v1/certificates` - certificate records
- `GET`, `PUT`, `DELETE /api/v1/certificates/{certificate_id}` - single certificate record
- `GET`, `POST /api/v1/testimonials` - testimonial records
- `GET`, `PUT`, `DELETE /api/v1/testimonials/{testimonial_id}` - single testimonial
- `GET`, `POST /api/v1/services` - service records
- `GET`, `PUT`, `DELETE /api/v1/services/{service_id}` - single service record

## Day 2 Auth Notes

The first admin user can be created with `scripts/create_admin.py`. Passwords are stored with `hash_password()` from `app.core.security`, never in plain text.

## Day 3 Content Notes

Content `GET` routes are public so the portfolio frontend can read them. Create, update, and delete routes require a bearer access token from the admin login flow.

## Verification

```bash
pytest
ruff check app scripts
```

## Local PostgreSQL migrations

Run these commands in `backend/` with the backend virtual environment activated.
The existing dependencies include Alembic, SQLAlchemy and asyncpg. Alembic loads
all models through `app.models` and uses `Base.metadata`. It does not load
application settings, read `.env`, start FastAPI or bootstrap an admin.

### Inspect and review offline

These commands need no database URL or running server.

```bash
python -m alembic history --verbose
python -m alembic heads
python -m alembic upgrade head --sql
```

Revision `0001_initial_schema` captures the 12 application tables, 126 columns,
12 primary keys, 30 explicit indexes (six unique) and the separate unique
constraint on `media.file_name`. There are no foreign keys or check constraints
in this baseline. The existing initializer adds three nullable columns if missing,
`about.phone_number` and `about.whatsapp_number` (both varchar(40)), and
`certificates.image_url` (varchar(500)). All three are in the models. On
disposable PostgreSQL 16.14, both fresh initialization and initialization with
only those columns missing produced zero metadata differences. This verifies
the initializer, not the state of any deployed or developer database.

### Run the disposable integration test

On macOS or Linux, run as a non-root user with `initdb` on PATH and matching
`postgres`, `pg_ctl` and `pg_dump` binaries alongside it.

```bash
python -B -m scripts.verify_migrations
```

No existing database or credentials are needed. The script clears inherited
settings in its process, uses a temporary home and starts a separate cluster
under a private directory in `/tmp`. TCP is disabled. Local trust applies only
to the private Unix socket. The script verifies the server data directory and
listener settings before creating two test databases. It checks that an
initialized database stays unversioned and intact, upgrades an empty database,
runs `alembic check`, compares schema-only dumps excluding Alembic bookkeeping,
and checks a saved row after a repeat upgrade and schema initialization.
It stops the server and removes its own temporary cluster on exit.

### Upgrade an empty, dedicated local database

Use the disposable test above for routine verification. For manual development,
first provision an empty, expendable local database and verify its destination.
Use the following example only if the address and database match that instance.
Do not use forwarded ports or sockets. Run the baseline before application
startup, which still runs `create_all()` and the three column additions.

```bash
export ALEMBIC_DATABASE_URL='postgresql+asyncpg://127.0.0.1:5432/arsira_scratch'
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

Online commands require `ALEMBIC_DATABASE_URL` and never fall back to
`DATABASE_URL`. Use a numeric loopback host (`127.0.0.1` or `::1`) without query
parameters, or a Unix socket URL like
`postgresql+asyncpg:///arsira_scratch?host=/absolute/socket/directory`.
Keep passwords out of source files and command history. The online baseline
refuses a schema that already has application tables. Offline SQL cannot check
the destination. The complete base-to-head SQL is only for an empty schema.

### Generate and review a future revision

Start from a local scratch database at the previous head. Make the intended
model changes, then generate a candidate and inspect its Python operations.

```bash
python -m alembic revision --autogenerate -m "Describe the schema change"
python -m alembic history
# Substitute the two revision IDs shown in history to review just this change.
python -m alembic upgrade PREVIOUS_ID:NEW_ID --sql
```

Review types, defaults, indexes, constraints, possible renames, data backfills
and locking before applying the revision. The template disables downgrade by
default. After review, run the disposable test and the local upgrade and check
commands above. Finish with `unset ALEMBIC_DATABASE_URL`.

### Existing databases and production precautions

There is no automatic adoption, production migration step or startup change.
Do not run these commands against Render or any live database. Never apply the
initial create statements to a populated database or stamp a database based
on the disposable test alone. For future adoption, verify a restorable backup,
compare a restored isolated copy against the exact revision including manually
added columns and constraints, resolve any drift, and rehearse preservation of
existing data. Require a separately reviewed adoption, rollout and recovery
plan before changing production. The baseline has no destructive downgrade.
