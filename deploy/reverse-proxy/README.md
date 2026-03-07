# Reverse Proxy Hardening (Nginx)

## Goals
- Keep backend bound to `127.0.0.1` only.
- Expose `/ws` and `/health` only through authenticated reverse proxy.
- Restrict source networks with explicit allowlist.

## Setup
1. Copy `deploy/reverse-proxy/nginx.conf` to your Nginx host.
2. Generate basic auth file:
   - `htpasswd -c /etc/nginx/.htpasswd <username>`
3. Install TLS certificates and update `ssl_certificate` paths.
4. Reload Nginx.

## Validation
1. Access without auth => denied.
2. Access from non-allowlisted IP => denied.
3. Access with auth and allowlisted IP => allowed.
4. Direct `http://<host>:8000/ws` from LAN => refused (backend local-only).

## Optional shared token
If you set `WS_SHARED_TOKEN` in backend environment, clients (or proxy) must send matching header:
- `X-Agent-Token: <token>`

This is defense-in-depth and does not replace proxy auth/TLS.
