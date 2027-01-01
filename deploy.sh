#!/usr/bin/env bash
# ==============================================================================
# Folio — Step-by-Step VPS Setup & Deployment Script
# Tested on Ubuntu 22.04 / 24.04 & Debian 12
# Usage: bash deploy.sh
# ==============================================================================
set -euo pipefail

BOLD="\033[1m"
DIM="\033[2m"
GREEN="\033[32m"
YELLOW="\033[33m"
RED="\033[31m"
RESET="\033[0m"

info()  { printf "\n${BOLD}==> %s${RESET}\n" "$*"; }
ok()    { printf "${GREEN}  ✓ %s${RESET}\n" "$*"; }
warn()  { printf "${YELLOW}  ! %s${RESET}\n" "$*"; }
fail()  { printf "${RED}  ✗ %s${RESET}\n" "$*"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo -e "${BOLD}Folio — Self-Hosted PDF & Universal File Workbench${RESET}"
echo -e "${DIM}Automated VPS setup (Docker + optional Caddy HTTPS)${RESET}"

# ─── Step 1: Check / Install Docker & Compose ─────────────────────────────────
info "Step 1/6 — Checking Docker & Docker Compose"
if ! command -v docker >/dev/null 2>&1; then
  warn "Docker is not installed. Installing via official get.docker.com script…"
  if [[ "$EUID" -eq 0 ]]; then
    curl -fsSL https://get.docker.com | sh
  else
    curl -fsSL https://get.docker.com | sudo sh
    sudo usermod -aG docker "$USER" || true
    warn "Added $USER to the docker group (you may need to log out & back in later)."
  fi
fi

# Determine docker prefix (use sudo only if current user lacks socket access)
DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
  if sudo docker info >/dev/null 2>&1; then
    DOCKER="sudo docker"
  else
    fail "Cannot talk to the Docker daemon. Start Docker or run with sudo."
  fi
fi

if ! $DOCKER compose version >/dev/null 2>&1; then
  fail "Docker Compose v2 plugin not found. Install 'docker-compose-plugin' and re-run."
fi
ok "Docker ready ($($DOCKER --version | head -n1))"
ok "Compose ready ($($DOCKER compose version --short 2>/dev/null || echo 'v2'))"

# ─── Step 2: Gather configuration ─────────────────────────────────────────────
info "Step 2/6 — Configuration"
read -rp "  Subdomain for Convert (e.g. convert.yourdomain.com) [convert.localhost]: " DOMAIN
DOMAIN="${DOMAIN:-convert.localhost}"

read -rp "  Max upload size in MB [500]: " MAX_MB
MAX_MB="${MAX_MB:-500}"

read -rp "  Auto-delete uploaded/output files after hours [2]: " TTL_HOURS
TTL_HOURS="${TTL_HOURS:-2}"
TTL_SECONDS=$(( TTL_HOURS * 3600 ))

echo ""
echo "  HTTPS / Reverse Proxy setup:"
echo "    1) Bundle Caddy inside Docker (auto Let's Encrypt HTTPS — ports 80/443)"
echo "    2) Cloudflare Tunnel / cloudflared (no open ports, Zero Trust token)"
echo "    3) App only on 127.0.0.1:8000 (existing Caddy / Nginx / Traefik / host cloudflared)"
read -rp "  Choose [1/2/3] (default 2): " PROXY_MODE
PROXY_MODE="${PROXY_MODE:-2}"

CF_TOKEN=""
if [[ "$PROXY_MODE" == "2" ]]; then
  echo ""
  echo "  Large files (>20 MB) auto-upload in 16 MB chunks, bypassing Cloudflare's 100 MB cap."
  echo "  • With a Zero Trust token: Cloudflare Zero Trust -> Networks -> Tunnels -> Create -> Docker,"
  echo "    add Public Hostname '${DOMAIN}' -> http://folio:8000, and paste the token below."
  echo "  • No token yet (or want CLI login with no dashboard)? Leave blank to switch to Option 3."
  read -rsp "  Cloudflare Tunnel token (or Enter for Option 3): " CF_TOKEN
  echo ""
  if [[ -z "$CF_TOKEN" ]]; then
    warn "No token entered — switching to Option 3 (app on 127.0.0.1:8000 for host cloudflared)."
    PROXY_MODE="3"
  fi
fi

echo ""
read -rp "  Enable HTTP Basic Auth password lock? (leave N for open public + rate limits) [y/N]: " USE_AUTH
USE_AUTH="${USE_AUTH:-N}"
BASIC_USER=""
BASIC_PASS=""
if [[ "$USE_AUTH" =~ ^[Yy]$ ]]; then
  read -rp "    Username [admin]: " BASIC_USER
  BASIC_USER="${BASIC_USER:-admin}"
  read -rsp "    Password: " BASIC_PASS
  echo ""
  if [[ -z "$BASIC_PASS" ]]; then
    fail "Password cannot be empty when Basic Auth is enabled."
  fi
fi

# ─── Step 3: Write .env ───────────────────────────────────────────────────────
info "Step 3/6 — Writing .env"
cat > "$SCRIPT_DIR/.env" <<EOF
FOLIO_APP_NAME=Convert
FOLIO_STORAGE_DIR=/data
FOLIO_MAX_UPLOAD_MB=${MAX_MB}
FOLIO_FILE_TTL_SECONDS=${TTL_SECONDS}
FOLIO_TIMEOUT_SECONDS=180
FOLIO_BASIC_USER=${BASIC_USER}
FOLIO_BASIC_PASS=${BASIC_PASS}
FOLIO_RATE_LIMIT_ENABLED=true
FOLIO_TRUST_PROXY_HEADERS=true
FOLIO_RATE_LIMIT_JOBS_PER_MIN=20
FOLIO_RATE_LIMIT_UPLOADS_PER_MIN=30
FOLIO_RATE_LIMIT_CHUNKS_PER_MIN=150
FOLIO_RATE_LIMIT_READS_PER_MIN=240
FOLIO_MAX_CONCURRENT_JOBS_PER_IP=2
FOLIO_MAX_CONCURRENT_JOBS_GLOBAL=4
FOLIO_PUBLIC_HISTORY=false
FOLIO_MAX_TOTAL_STORAGE_MB=4096
FOLIO_MAX_ARCHIVE_FILES=1000
FOLIO_MAX_ARCHIVE_UNCOMPRESSED_MB=500
EOF
if [[ -n "$CF_TOKEN" ]]; then
  echo "TUNNEL_TOKEN=${CF_TOKEN}" >> "$SCRIPT_DIR/.env"
fi
chmod 600 "$SCRIPT_DIR/.env"
ok "Saved .env (chmod 600)"

# ─── Step 4: Configure Reverse Proxy / Compose ────────────────────────────────
info "Step 4/6 — Configuring reverse proxy"
if [[ "$PROXY_MODE" == "1" ]]; then
  cat > "$SCRIPT_DIR/Caddyfile" <<EOF
${DOMAIN} {
    encode gzip zstd

    request_body {
        max_size ${MAX_MB}MB
    }

    reverse_proxy folio:8000
}
EOF

  cat > "$SCRIPT_DIR/docker-compose.override.yml" <<'EOF'
services:
  caddy:
    image: caddy:2-alpine
    container_name: folio-caddy
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on:
      - folio

volumes:
  caddy_data:
  caddy_config:
EOF
  ok "Configured bundled Caddy for https://${DOMAIN}"
elif [[ "$PROXY_MODE" == "2" ]]; then
  cat > "$SCRIPT_DIR/docker-compose.override.yml" <<'EOF'
services:
  cloudflared:
    image: cloudflare/cloudflared:latest
    container_name: folio-cloudflared
    restart: unless-stopped
    command: tunnel --no-autoupdate run
    environment:
      - TUNNEL_TOKEN=${TUNNEL_TOKEN}
    read_only: true
    mem_limit: 256m
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
    depends_on:
      - folio
EOF
  ok "Configured bundled cloudflared tunnel (service URL: http://folio:8000)"
else
  rm -f "$SCRIPT_DIR/docker-compose.override.yml"
  ok "App-only mode: Convert will bind to 127.0.0.1:8000"
fi

# ─── Step 5: Optional Firewall Hint / Check ───────────────────────────────────
info "Step 5/6 — Building & starting containers (first build takes ~2-4 min)"
$DOCKER compose up -d --build
ok "Containers started"

# ─── Step 6: Health Check ─────────────────────────────────────────────────────
info "Step 6/6 — Waiting for Folio health check"
HEALTHY=0
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    HEALTHY=1
    break
  fi
  sleep 2
done

if [[ "$HEALTHY" -eq 1 ]]; then
  ok "Folio is healthy on http://127.0.0.1:8000"
else
  warn "Health check timed out — check logs with: $DOCKER compose logs -f folio"
fi

# Optional UFW reminder when using bundled Caddy
if [[ "$PROXY_MODE" == "1" ]] && command -v ufw >/dev/null 2>&1; then
  if sudo ufw status 2>/dev/null | grep -q "Status: active"; then
    warn "UFW is active. Ensure ports 80 and 443 are open:"
    echo "      sudo ufw allow 80/tcp && sudo ufw allow 443/tcp"
  fi
fi

# ─── Summary ──────────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${GREEN}Deployment complete!${RESET}"
if [[ "$PROXY_MODE" == "1" ]]; then
  echo "  • URL:       https://${DOMAIN}"
  echo "  • DNS:       Point an A record for '${DOMAIN}' to this VPS public IP"
elif [[ "$PROXY_MODE" == "2" ]]; then
  echo "  • URL:       https://${DOMAIN} (via Cloudflare Tunnel — no open ports needed!)"
  echo "  • Tunnel:    Ensure Public Hostname '${DOMAIN}' points to HTTP -> folio:8000"
else
  echo "  • Local:     http://127.0.0.1:8000"
  echo "  • Proxy:     Forward '${DOMAIN}' -> http://127.0.0.1:8000 (max body ${MAX_MB}MB)"
fi
if [[ -n "$BASIC_USER" ]]; then
  echo "  • Auth:      Basic Auth enabled (user: ${BASIC_USER})"
fi
echo ""
echo "Useful commands:"
echo "  Logs:        $DOCKER compose logs -f"
echo "  Restart:     $DOCKER compose restart"
echo "  Update:      git pull && $DOCKER compose up -d --build"
echo "  Stop:        $DOCKER compose down"
echo ""
