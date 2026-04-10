# PromptChain API - Ubuntu VM Production Deployment (Option 1)

This guide deploys PromptChain on Ubuntu VM with an external reverse proxy (Nginx/Caddy/Traefik) terminating TLS.
It now includes preflight checks, smoke tests, and rollback steps for safer cutover.

## Files used by this flow

- `docker-compose.yml` (dev baseline)
- `docker-compose.prod.yml` (production image/runtime overrides)
- `docker-compose.prod-vm.yml` (Ubuntu VM overrides)
- `.env.prod.example` (production env template)

## Architecture

- Public HTTPS domains are handled by the VM reverse proxy.
- Docker services stay bound to localhost:
  - API: `127.0.0.1:3001`
  - n8n editor gateway: `127.0.0.1:5679`
  - n8n internal UI/API: `127.0.0.1:5678`
- `promptchain-api` calls n8n through Docker DNS:
  - `N8N_URL=http://n8n:5678/api/v1`

## 1) VM prerequisites

Install Docker Engine + Compose plugin.

Login to GHCR (needed if image is private):

```bash
docker login ghcr.io
```

Clone repository on VM (path expected by CI deploy workflow):

```bash
mkdir -p /opt/promptchain
cd /opt/promptchain
git clone <repo-url> PromptChain-api
cd PromptChain-api
git checkout production
```

## 2) Configure `.env.prod`

Create env file from template:

```bash
cp .env.prod.example .env.prod
```

Set at minimum:

- `MONGODB_URI`
- `JWT_SECRET`
- `ENCRYPTION_KEY`
- `FRONTEND_URL` (example `https://app.example.com`)
- `N8N_PUBLIC_HOST` (example `editor.example.com`)
- `N8N_EMBED_URL` (example `https://editor.example.com`)
- `WEBHOOK_URL` (example `https://editor.example.com/`)
- `N8N_URL` (keep `http://n8n:5678/api/v1` in this compose setup)
- `N8N_API_KEY` (required for create/update/delete workflow calls from backend)
- `N8N_ADMIN_EMAIL`
- `N8N_ADMIN_PASSWORD`
- `PROMPTCHAIN_API_IMAGE` (optional override)

Important:

- `N8N_ADMIN_EMAIL` and `N8N_ADMIN_PASSWORD` must match the n8n owner/admin account used by this instance (server-side auto-login).
- `NGROK_*` is not used in this VM production flow.

## 3) Preflight validation (before first `up`)

Validate merged compose:

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  config > /tmp/promptchain-compose-config.yaml
```

Sanity-check in generated config:

- `promptchain-api` uses your GHCR image (`image:`), not local build.
- `promptchain-api` has no dev command (`start:dev`) and no bind-mounts.
- service ports are localhost-only (`127.0.0.1:*`).

## 4) Start or update production stack

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  up -d
```

## 5) Reverse proxy routes (outside this repo)

Route external domains to local Docker services:

- `api.example.com` -> `http://127.0.0.1:3001`
- `editor.example.com` -> `http://127.0.0.1:5679`

Use valid HTTPS certificates (Let's Encrypt).

## 6) First-time n8n initialization

If `n8n_data` is empty, open:

- `https://editor.example.com`

Complete owner setup, then put same credentials into `.env.prod`:

- `N8N_ADMIN_EMAIL`
- `N8N_ADMIN_PASSWORD`

Restart API after editing `.env.prod`:

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  up -d promptchain-api
```

## 7) Baseline health checks

```bash
curl -I http://127.0.0.1:3001/api/health
curl -I http://127.0.0.1:5679/healthz
```

Expected: HTTP `200` on both.

## 8) Cutover smoke test matrix (editor-critical)

Run these after each production deploy:

1. Open PromptChain web app and navigate to one workflow editor.
2. Confirm iframe loads without n8n sign-in prompt.
3. In browser DevTools Network, confirm `GET /rest/login?...` on `editor.example.com` returns `200` JSON (not redirect).
4. Try escaping scope (`/home`, `/workflows`, `/workflow/<anotherId>`): expect redirect back to current allowed workflow.
5. Make one node change, exit editor, confirm sync persists in PromptChain dashboard.
6. Repeat in incognito window.
7. Repeat on mobile browser or narrow viewport.

## 9) Common operations

Update images and restart:

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  pull promptchain-api n8n nginx-n8n

docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  up -d --force-recreate promptchain-api nginx-n8n n8n
```

Tail logs:

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  logs -f promptchain-api nginx-n8n n8n
```

## 10) Rollback (fast)

If the latest API image breaks production:

1. Set `PROMPTCHAIN_API_IMAGE` in `.env.prod` to known-good tag (example `ghcr.io/hafsioussema/promptchain-api:sha-<commit>`).
2. Pull and restart only API:

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  pull promptchain-api

docker compose --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  up -d --force-recreate promptchain-api
```

If issue is editor proxy behavior, recreate `nginx-n8n` too.

## 11) Known bad signals and quick diagnosis

- `editor iframe asks to sign in`: check `N8N_ADMIN_EMAIL`/`N8N_ADMIN_PASSWORD`, and inspect API logs for cookie bootstrap failures.
- `/rest/login` returns `302` instead of `200`: verify `nginx-n8n.conf` is updated and `nginx-n8n` was recreated.
- editor escape is possible to other pages/workflows: verify guard script injection is active and scoped workflow headers are returned by `editor/session/validate`.
- workflow create/deploy fails from backend: verify `N8N_API_KEY` is set in `.env.prod`.
- webhook callbacks fail: verify `WEBHOOK_URL` matches public HTTPS editor domain.

## 12) Security checklist

- Keep `3001`, `5678`, `5679` localhost-only.
- Expose only `80/443` on firewall.
- Use strong secrets in `.env.prod`.
- Keep `.env.prod` out of git.
