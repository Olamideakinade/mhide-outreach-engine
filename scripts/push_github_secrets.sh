#!/usr/bin/env bash
set -euo pipefail

# Safely uploads required GitHub Actions secrets straight from local .env
# without printing any secret values to the terminal.
REPO="Olamideakinade/mhide-outreach-engine"
ENV_FILE=".env"

if ! command -v gh >/dev/null 2>&1; then
  if [ -x "/tmp/gh_bin/gh" ]; then
    export PATH="/tmp/gh_bin:${PATH}"
  else
    echo "Downloading prebuilt GitHub CLI (gh) binary (fast, no compile)..."
    ARCH="$(uname -m)"
    if [ "${ARCH}" = "arm64" ]; then
      GH_ARCH="macOS_arm64"
    else
      GH_ARCH="macOS_amd64"
    fi
    GH_VER="2.65.0"
    mkdir -p /tmp/gh_bin
    curl -fsSL "https://github.com/cli/cli/releases/download/v${GH_VER}/gh_${GH_VER}_${GH_ARCH}.zip" -o /tmp/gh.zip
    unzip -oq /tmp/gh.zip -d /tmp/gh_extract
    cp -f /tmp/gh_extract/gh_${GH_VER}_${GH_ARCH}/bin/gh /tmp/gh_bin/gh
    chmod +x /tmp/gh_bin/gh
    rm -rf /tmp/gh.zip /tmp/gh_extract
    export PATH="/tmp/gh_bin:${PATH}"
  fi
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "Sign in to GitHub in your browser to authorize secret upload:"
  gh auth login -h github.com -w
fi

if [ ! -f "${ENV_FILE}" ]; then
  echo "Missing ${ENV_FILE} in current directory."
  exit 1
fi

set_from_env() {
  local key="$1"
  local val
  val="$(grep -E "^${key}=" "${ENV_FILE}" | tail -n 1 | cut -d '=' -f2- || true)"
  val="${val%\"}"
  val="${val#\"}"
  val="${val%\'}"
  val="${val#\'}"
  if [ -n "${val}" ]; then
    printf "%s" "${val}" | gh secret set "${key}" --repo "${REPO}"
    echo "Uploaded secret: ${key}"
  else
    echo "Skipped (not set in .env): ${key}"
  fi
}

set_from_env "DATABASE_URL"
set_from_env "SMTP_PASSWORD"
set_from_env "SENDER_EMAIL"
set_from_env "SENDER_NAME"
set_from_env "TELEGRAM_BOT_TOKEN"
set_from_env "TELEGRAM_CHAT_ID"

echo ""
echo "Optional: enter your Render DASHBOARD_PASSWORD (hidden input, press Enter to skip):"
read -r -s DASH_PW
echo ""
if [ -n "${DASH_PW}" ]; then
  printf "%s" "${DASH_PW}" | gh secret set "DASHBOARD_PASSWORD" --repo "${REPO}"
  echo "Uploaded secret: DASHBOARD_PASSWORD"
fi

echo ""
echo "Done! Triggering the 24/7 Cloud Autopilot workflow now..."
gh workflow run "cloud-autopilot-cron.yml" --repo "${REPO}" || true
echo "All set! Check Actions tab on GitHub to confirm the first cloud SMTP tick."
