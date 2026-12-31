# Deployment Stack

This Compose file runs PostgreSQL, the FastAPI backend, and the React CMS admin panel together.

## Local development

1. Copy `.env.example` to `.env` inside this directory.
2. Replace `POSTGRES_PASSWORD` and `SECRET_KEY` with local values. Compose has no
   fallback database password, and the backend rejects the example secret outside
   local development.
3. Start the stack from this directory:

```bash
docker compose --env-file .env up --build -d
```

4. Create the first admin user:

```bash
docker compose --env-file .env exec backend python scripts/create_admin.py --email admin@example.com --username admin --full-name "Admin User"
```

The API is available at `http://localhost:8000`, the CMS is available at `http://localhost:8080`, and the public portfolio is available at `http://localhost:8081`.

This Compose stack uses an internal database container and is for local development.
Do not use it as the staging or production deployment. Configure those environments
through their deployment platform with a managed PostgreSQL URL, a strong secret,
HTTPS frontend origins, and a measured `AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS` value.
The deployed backend rejects missing or local database URLs, placeholder database
passwords, local HTTP CORS origins, and a missing rate-limit capacity. It does not
select or modify those deployment values.
