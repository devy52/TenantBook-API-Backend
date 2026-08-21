# 🚀 TenantBook Production Deployment Directory (`deploy/`)

This directory contains all production deployment manifests, configuration files, and scripts for TenantBook.

---

## 📁 Directory Structure

```
deploy/
├── Dockerfile.prod            # Hardened multi-stage production container with non-root appuser
├── docker-compose.prod.yml    # Production Compose stack (API, Worker, Postgres, Redis)
├── entrypoint.sh              # Container startup & automatic Alembic migration runner
├── fly.toml                   # Fly.io deployment manifest with health checks
├── railway.json               # Railway build & deploy specification
├── render.yaml                # Render Blueprint multi-service specification
├── Procfile                   # Process definitions (web, worker, release) for PaaS
└── README.md                  # Deployment reference guide
```

---

## 🛠️ Usage Instructions

### 1. Run Production Stack with Docker Compose
From the project root:
```bash
docker compose -f deploy/docker-compose.prod.yml up -d --build
```
To view logs:
```bash
docker compose -f deploy/docker-compose.prod.yml logs -f
```
To stop the stack:
```bash
docker compose -f deploy/docker-compose.prod.yml down
```

---

### 2. Build and Run Standalone Production Container
From the project root:
```bash
docker build -t tenant_book_api:prod -f deploy/Dockerfile.prod .
docker run -p 8000:8000 --env-file .env tenant_book_api:prod
```

---

### 3. Deploy to Fly.io
From the project root:
```bash
fly launch --config deploy/fly.toml --no-deploy
fly secrets set \
  DATABASE_URL="postgresql+asyncpg://<user>:<pass>@<host>:5432/<dbname>" \
  REDIS_URL="rediss://default:<pass>@<redis-host>:6379" \
  SECRET_KEY="production-secret-key" \
  ENV="production"
fly deploy --config deploy/fly.toml
```

---

### 4. Deploy to Railway / Render
1. Set the root Dockerfile path in your service settings to `deploy/Dockerfile.prod` (or point Railway to `deploy/railway.json`).
2. Populate required environment variables (`DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `ENV=production`).
3. Deploy! The release phase runs `alembic upgrade head` before booting web workers.
