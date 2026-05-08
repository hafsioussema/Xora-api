# Xora API + AI Trading - OVH Single-VM Deployment Guide

This guide deploys two independent stacks from `xora-api` on one OVH VM:

- API stack: `promptchain-api + n8n + nginx-n8n + redis`
- AI stack: `ai-trading-assistant`

Web stack is deployed from `xora-web` repository.

## 1) DNS and subdomains (OVH)

In OVH DNS zone, point these A records to the same VM public IP:

- `api.example.com`
- `editor.example.com`
- `trading.example.com`
- `app.example.com` (web stack, deployed from web repo)

Yes, this is supported by OVH domain management.

## 2) VM prerequisites

- Ubuntu VM with Docker Engine + Compose plugin
- External reverse proxy (Nginx/Caddy/Traefik) on 80/443
- Repo cloned at `/opt/xora/xora-api`

```bash
mkdir -p /opt/xora
cd /opt/xora
git clone <repo-url> xora-api
cd xora-api
git checkout production
```

## 3) Configure environment files

Create production env files:

```bash
cp .env.prod.example .env.prod
cp .env.ai.prod.example .env.ai.prod
```

### API stack (`.env.prod`) minimum

- `MONGODB_URI`
- `JWT_SECRET`
- `ENCRYPTION_KEY`
- `FRONTEND_URL=https://app.example.com`
- `N8N_PUBLIC_HOST=editor.example.com`
- `N8N_EMBED_URL=https://editor.example.com`
- `WEBHOOK_URL=https://editor.example.com/`
- `N8N_URL=http://n8n:5678/api/v1`
- `N8N_API_KEY`
- `N8N_ADMIN_EMAIL`
- `N8N_ADMIN_PASSWORD`
- `N8N_DB_TYPE=postgresdb`
- `N8N_DB_POSTGRES_HOST`
- `N8N_DB_POSTGRES_PORT=5432`
- `N8N_DB_POSTGRES_DB`
- `N8N_DB_POSTGRES_USER`
- `N8N_DB_POSTGRES_PASSWORD`
- `N8N_DB_POSTGRES_SCHEMA=public`
- `N8N_DB_POSTGRES_SSL=true`
- `N8N_DB_POSTGRES_SSL_REJECT_UNAUTHORIZED=false`
- `POSTGRES_DB=xora_n8n`
- `POSTGRES_USER=xora`
- `POSTGRES_PASSWORD=replace-with-strong-password`
- `AI_PROVIDER=gemini` (or another cloud provider)
- `XORA_API_IMAGE`

### AI stack (`.env.ai.prod`) minimum

- `MONGODB_URI`
- `AUTH_VALIDATE_URL=https://api.example.com/api/users/me`
- `CORS_ALLOWED_ORIGINS=https://app.example.com`
- `OLLAMA_ENABLED=false`
- `XORA_AI_IMAGE`

## 4) Reverse proxy routes

- `api.example.com` -> `http://127.0.0.1:3001`
- `editor.example.com` -> `http://127.0.0.1:5679`
- `trading.example.com` -> `http://127.0.0.1:8001`

Keep TLS enabled with valid certificates.

## 5) Deploy API stack

```bash
docker compose --project-name xora-api \
  --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  config > /tmp/xora-api-stack-config.yaml

docker compose --project-name xora-api \
  --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  up -d --force-recreate promptchain-api nginx-n8n n8n redis postgres
```

## 6) Deploy AI stack

```bash
docker compose --project-name xora-ai \
  --env-file .env.ai.prod \
  -f docker-compose.ai.prod-vm.yml \
  config > /tmp/xora-ai-stack-config.yaml

docker compose --project-name xora-ai \
  --env-file .env.ai.prod \
  -f docker-compose.ai.prod-vm.yml \
  up -d --force-recreate ai-trading-assistant
```

## 7) Health checks

```bash
curl -I http://127.0.0.1:3001/api/health
curl -I http://127.0.0.1:5679/healthz
curl -I http://127.0.0.1:8001/
```

## 8) n8n first-time setup

- Open `https://editor.example.com`
- Complete owner creation if data volume is new
- Ensure `.env.prod` has matching `N8N_ADMIN_EMAIL` / `N8N_ADMIN_PASSWORD`
- Recreate API service after updating credentials

## 9) Operations

Tail API stack logs:

```bash
docker compose --project-name xora-api \
  --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  logs -f promptchain-api nginx-n8n n8n redis
```

Tail AI stack logs:

```bash
docker compose --project-name xora-ai \
  --env-file .env.ai.prod \
  -f docker-compose.ai.prod-vm.yml \
  logs -f ai-trading-assistant
```

## 10) Rollback

- Set image tags in env files to previous `sha-*` images
- Re-run `pull` and `up -d --force-recreate` for impacted stack only

## 11) Security checklist

- Bind service ports to localhost only (`127.0.0.1`)
- Expose only 80/443 publicly
- Keep `.env.prod` and `.env.ai.prod` out of git
- Rotate all API keys before production
