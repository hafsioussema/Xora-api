# OVH VPS1 Complete Deployment Guide (Xora, Domain -> Live)

This is the complete, production-focused guide for your chosen setup:

- Provider: OVHcloud
- VM: **VPS1 (4 vCores / 8 GB RAM / 75 GB SSD)**
- Architecture: single VM, 3 stacks
  - API stack: `xora-api + n8n + nginx-n8n + redis`
  - AI stack: `ai-trading-assistant`
  - Web stack: `xora-web`

It includes readiness checks, exact file usage, DNS, reverse proxy, and deployment commands.

---

## 1) Are you ready right now?

Yes, almost fully ready.

Current repo state is already aligned with production split:

- API production compose chain exists:
  - `docker-compose.yml` (base)
  - `docker-compose.prod.yml` (prod app override)
  - `docker-compose.prod-vm.yml` (localhost bind + public-domain env)
- AI production compose exists:
  - `docker-compose.ai.prod-vm.yml` (standalone AI service)
- Web production compose exists:
  - `xora-web/docker-compose.prod-vm.yml`
- Production env templates exist:
  - `xora-api/.env.prod.example`
  - `xora-api/.env.ai.prod.example`
  - `xora-web/.env.prod.example`
- CI/CD workflows exist in both repos for publish + deploy.

### Small but important correction already applied

AI stack Redis connectivity is now production-correct:

- `xora-api/docker-compose.ai.prod-vm.yml` now uses `REDIS_URL=redis://redis:6379/0`
- AI stack now joins external Docker network `n8n_network` (same as API stack)

This avoids `host.docker.internal` dependency and is more reliable on Linux VPS.

---

## 2) Production compose files to keep (only needed)

### In `xora-api`

Keep:

- `docker-compose.yml`
- `docker-compose.prod.yml`
- `docker-compose.prod-vm.yml`
- `docker-compose.ai.prod-vm.yml`

Do not use in production runtime commands:

- ngrok flow (`ngrok`, `nginx-browser-proxy`) is disabled by profile in VM compose.

### In `xora-web`

Keep:

- `docker-compose.prod-vm.yml`

This is already minimal and production-appropriate.

---

## 3) Buy and configure OVH domain

When buying domain at OVH:

- Enable WHOIS privacy
- Enable auto-renew
- Enable DNSSEC if available
- Do **not** link shared web hosting plan (not needed for Docker VPS architecture)

After purchase, in OVH DNS zone create A records to your VPS public IP:

- `app.example.com` -> `<VPS_PUBLIC_IP>`
- `api.example.com` -> `<VPS_PUBLIC_IP>`
- `editor.example.com` -> `<VPS_PUBLIC_IP>`
- `trading.example.com` -> `<VPS_PUBLIC_IP>`

TTL:

- setup phase: `300`
- stable phase: `3600`

---

## 4) Buy OVH VPS and initial server prep

Choose:

- VPS1: 4 vCores / 8 GB / 75 GB SSD
- OS: Ubuntu 22.04 LTS or Ubuntu 24.04 LTS

### 4.1 First login and base packages

```bash
ssh ubuntu@<VPS_PUBLIC_IP>
sudo apt update && sudo apt upgrade -y
sudo apt install -y ca-certificates curl gnupg lsb-release git ufw
```

### 4.2 Firewall

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

---

## 5) Install Docker + Compose plugin

```bash
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

sudo usermod -aG docker $USER
newgrp docker

docker --version
docker compose version
```

---

## 6) Clone repos on VPS

```bash
sudo mkdir -p /opt/xora
sudo chown $USER:$USER /opt/xora
cd /opt/xora

git clone <YOUR_XORA_API_REPO_URL> xora-api
git clone <YOUR_XORA_WEB_REPO_URL> xora-web

cd /opt/xora/xora-api && git checkout production
cd /opt/xora/xora-web && git checkout production
```

---

## 7) Prepare env files

### 7.1 API repo

```bash
cd /opt/xora/xora-api
cp .env.prod.example .env.prod
cp .env.ai.prod.example .env.ai.prod
```

Set `.env.prod` minimum:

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
- `AI_PROVIDER=gemini` (or your cloud provider)
- `XORA_API_IMAGE=ghcr.io/<owner>/xora-api:latest`

Set `.env.ai.prod` minimum:

- `MONGODB_URI` (same or dedicated DB)
- `REDIS_URL=redis://redis:6379/0`
- `AUTH_VALIDATE_URL=https://api.example.com/api/users/me`
- `CORS_ALLOWED_ORIGINS=https://app.example.com`
- `OLLAMA_ENABLED=false`
- `XORA_AI_IMAGE=ghcr.io/<owner>/xora-ai-trading-assistant:latest`

### 7.2 Web repo

```bash
cd /opt/xora/xora-web
cp .env.prod.example .env.prod
```

Set `.env.prod` minimum:

- `NEXT_PUBLIC_API_URL=https://api.example.com`
- `NEXT_PUBLIC_TRADING_API_URL=https://trading.example.com`
- `NEXT_PUBLIC_N8N_URL=https://editor.example.com`
- `XORA_WEB_IMAGE=ghcr.io/<owner>/xora-web:latest`

---

## 8) Configure reverse proxy (Nginx)

Install Nginx:

```bash
sudo apt install -y nginx
```

Create `/etc/nginx/sites-available/promptchain.conf`:

```nginx
server {
    listen 80;
    server_name app.example.com;
    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}

server {
    listen 80;
    server_name api.example.com;
    location / {
        proxy_pass http://127.0.0.1:3001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}

server {
    listen 80;
    server_name editor.example.com;
    location / {
        proxy_pass http://127.0.0.1:5679;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}

server {
    listen 80;
    server_name trading.example.com;
    location / {
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Enable site:

```bash
sudo ln -s /etc/nginx/sites-available/promptchain.conf /etc/nginx/sites-enabled/promptchain.conf
sudo nginx -t
sudo systemctl reload nginx
```

---

## 9) Enable HTTPS (Let's Encrypt)

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d app.example.com -d api.example.com -d editor.example.com -d trading.example.com
```

Verify renewal timer:

```bash
systemctl status certbot.timer
```

---

## 10) Deploy stacks

### 10.1 Login to GHCR

Use GitHub PAT with `read:packages`:

```bash
echo "<GHCR_PAT>" | docker login ghcr.io -u <GITHUB_USERNAME> --password-stdin
```

### 10.2 Deploy API stack

```bash
cd /opt/xora/xora-api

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
  pull promptchain-api n8n nginx-n8n redis

docker compose --project-name xora-api \
  --env-file .env.prod \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  -f docker-compose.prod-vm.yml \
  up -d --force-recreate promptchain-api nginx-n8n n8n redis
```

### 10.3 Deploy AI stack

```bash
cd /opt/xora/xora-api

docker compose --project-name xora-ai \
  --env-file .env.ai.prod \
  -f docker-compose.ai.prod-vm.yml \
  config > /tmp/xora-ai-stack-config.yaml

docker compose --project-name xora-ai \
  --env-file .env.ai.prod \
  -f docker-compose.ai.prod-vm.yml \
  pull ai-trading-assistant

docker compose --project-name xora-ai \
  --env-file .env.ai.prod \
  -f docker-compose.ai.prod-vm.yml \
  up -d --force-recreate ai-trading-assistant
```

### 10.4 Deploy Web stack

```bash
cd /opt/xora/xora-web

docker compose --project-name xora-web \
  --env-file .env.prod \
  -f docker-compose.prod-vm.yml \
  config > /tmp/xora-web-stack-config.yaml

docker compose --project-name xora-web \
  --env-file .env.prod \
  -f docker-compose.prod-vm.yml \
  pull promptchain-web

docker compose --project-name xora-web \
  --env-file .env.prod \
  -f docker-compose.prod-vm.yml \
  up -d --force-recreate promptchain-web
```

---

## 11) First-time n8n setup

1. Open `https://editor.example.com`
2. Complete owner setup (first boot only)
3. Ensure owner email/password match `N8N_ADMIN_EMAIL` and `N8N_ADMIN_PASSWORD`
4. Recreate API service after credential alignment:

```bash
cd /opt/xora/xora-api
docker compose --project-name xora-api --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.prod-vm.yml up -d --force-recreate promptchain-api
```

---

## 12) Validation checklist

Local health checks on VPS:

```bash
curl -I http://127.0.0.1:3001/api/health
curl -I http://127.0.0.1:5679/healthz
curl -I http://127.0.0.1:8001/
curl -I http://127.0.0.1:3000
```

Public checks:

- `https://app.example.com`
- `https://api.example.com/api/health`
- `https://editor.example.com/healthz`
- `https://trading.example.com/`

Editor UX checks:

- Open workflow editor from app
- Confirm no manual n8n login prompt
- Confirm `GET /rest/login` returns 200 JSON in network tab
- Confirm scope guard redirects to active workflow when escaping

---

## 13) Operations (day-2)

### Update API/AI repo and redeploy

```bash
cd /opt/xora/xora-api
git pull --ff-only origin production

docker compose --project-name xora-api --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.prod-vm.yml pull
docker compose --project-name xora-api --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.prod-vm.yml up -d --force-recreate promptchain-api nginx-n8n n8n redis

docker compose --project-name xora-ai --env-file .env.ai.prod -f docker-compose.ai.prod-vm.yml pull
docker compose --project-name xora-ai --env-file .env.ai.prod -f docker-compose.ai.prod-vm.yml up -d --force-recreate ai-trading-assistant
```

### Update web repo and redeploy

```bash
cd /opt/xora/xora-web
git pull --ff-only origin production

docker compose --project-name xora-web --env-file .env.prod -f docker-compose.prod-vm.yml pull
docker compose --project-name xora-web --env-file .env.prod -f docker-compose.prod-vm.yml up -d --force-recreate promptchain-web
```

### View logs

```bash
cd /opt/xora/xora-api
docker compose --project-name xora-api --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.prod-vm.yml logs -f promptchain-api nginx-n8n n8n redis

docker compose --project-name xora-ai --env-file .env.ai.prod -f docker-compose.ai.prod-vm.yml logs -f ai-trading-assistant

cd /opt/xora/xora-web
docker compose --project-name xora-web --env-file .env.prod -f docker-compose.prod-vm.yml logs -f promptchain-web
```

---

## 14) VPS1 capacity evaluation

Your chosen VPS1 is a valid launch target.

Expected fit:

- Good for low-to-medium production traffic
- Good for current 3-stack split
- Works best if:
  - `OLLAMA_ENABLED=false`
  - MongoDB is managed externally (Atlas or equivalent)
  - n8n execution retention is controlled

Watch these limits:

- RAM pressure under spikes (n8n + API + AI + web together)
- SSD pressure from Docker layers, logs, n8n data

Upgrade trigger to VPS2:

- RAM > 80% sustained during normal load
- CPU > 70% sustained over several days
- Disk > 70% used or fast growth from n8n/logs

---

## 15) Security checklist

- Only expose `80/443` publicly
- Keep service ports localhost-bound (`127.0.0.1`)
- Keep `.env.prod` and `.env.ai.prod` out of git
- Rotate credentials and API keys before go-live
- Use SSH keys only (disable password auth)

---

## 16) Final readiness status

You are deployment-ready for OVH VPS1 with domain-based production routing.

Remaining go-live items are operational, not architecture-level:

- buy domain + VPS
- set DNS
- set env secrets
- configure Nginx + TLS
- run deployment commands
- run smoke tests
