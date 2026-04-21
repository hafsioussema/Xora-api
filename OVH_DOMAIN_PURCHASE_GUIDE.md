# OVH Domain Purchase Guide (PromptChain Single-VM Setup)

This guide explains what to select when buying a domain in OVH for this architecture:

- `app.example.com` -> PromptChain Web
- `api.example.com` -> PromptChain API
- `editor.example.com` -> n8n editor gateway
- `trading.example.com` -> AI Trading Assistant

All subdomains can point to the same OVH VM public IP.

## 1) Domain search and extension

When choosing the domain itself:

- Prefer a common extension (`.com`, `.io`, `.ai`) for easier trust and sharing.
- Keep the name short and easy to spell.
- Avoid hyphens and numbers unless brand-required.
- Buy for multiple years if you want reduced renewal risk.

## 2) What to check in OVH checkout

During checkout, you usually see add-ons/options. For this project, use:

- **WHOIS privacy / owner data protection**: `Enable` (Recommended)
  - Keeps personal contact data hidden in public records where supported.

- **DNSSEC**: `Enable` (Recommended)
  - Adds DNS authenticity protection.
  - If enabled, leave it enabled unless troubleshooting with support.

- **Email/website extras**: `Optional`
  - Not required for container deployment.
  - Only buy mail/hosting add-ons if you explicitly need them.

- **Auto-renew**: `Enable` (Recommended)
  - Prevents accidental expiration and downtime.

- **Support pack / premium support**: `Optional`
  - Useful only if you expect frequent platform support needs.

## 3) Right after purchase (critical)

In OVH Control Panel -> Domain Zone, create these DNS records:

- `A` record: `@` -> `<YOUR_VM_PUBLIC_IPV4>`
- `A` record: `app` -> `<YOUR_VM_PUBLIC_IPV4>`
- `A` record: `api` -> `<YOUR_VM_PUBLIC_IPV4>`
- `A` record: `editor` -> `<YOUR_VM_PUBLIC_IPV4>`
- `A` record: `trading` -> `<YOUR_VM_PUBLIC_IPV4>`

If you use IPv6 on VM, also add `AAAA` records for same hosts.

TTL suggestion:

- During setup: `300` seconds
- After stabilization: `3600` seconds

## 4) OVH options you do NOT need for this stack

- Separate domain purchases for each subdomain (not needed)
- Shared web hosting offer from OVH (not needed for Docker VM stack)
- CDN at purchase time (optional later)

## 5) Reverse proxy mapping on VM

After DNS propagation, configure your VM reverse proxy with TLS:

- `app.example.com` -> `http://127.0.0.1:3000`
- `api.example.com` -> `http://127.0.0.1:3001`
- `editor.example.com` -> `http://127.0.0.1:5679`
- `trading.example.com` -> `http://127.0.0.1:8001`

Open only ports `80` and `443` on the VM firewall.

## 6) Certificates

Use Let's Encrypt certificates for each hostname.

- You can issue per-host certs or a SAN cert.
- Wildcard cert (`*.example.com`) is optional.

## 7) Final pre-launch checklist

- Domain active and paid
- WHOIS privacy enabled
- DNSSEC enabled
- A/AAAA records created for all 4 subdomains
- TLS certs issued and valid
- Reverse proxy routes configured
- Health checks pass:
  - `https://app.example.com`
  - `https://api.example.com/api/health`
  - `https://editor.example.com/healthz`
  - `https://trading.example.com/`
