#!/usr/bin/env bash
# Install the native libraries a Playwright browser needs on a self-hosted Linux
# worker. GitHub-hosted workers install these through `playwright install
# --with-deps`, which the reusable workflow already runs for them. Private ARC
# images carry the fixture toolchain but not the browser runtime, so the caller
# adds this bounded step before the workflow launches a browser.
set -euo pipefail

if (($# != 1)); then
  printf 'Usage: %s BROWSER\n' "$0" >&2
  exit 2
fi

browser="$1"
case "$browser" in
  ''|*[!a-z-]*) printf 'Unsupported browser name: %q\n' "$browser" >&2; exit 2 ;;
esac

platform="${RUNNER_OS:-$(uname -s)}"
if [[ "$platform" != Linux || "${RUNNER_ENVIRONMENT:-}" != self-hosted ]]; then
  printf 'Browser system dependencies are provisioned by the workflow for %s/%s; nothing to install here.\n' \
    "$platform" "${RUNNER_ENVIRONMENT:-unknown}"
  exit 0
fi

module="${CI_PLAYWRIGHT_MODULE:-}"
toolchain="${CI_BROWSER_TOOLCHAIN:-}"
if [[ -z "$module" && -f "$PWD/node_modules/playwright/cli.js" ]]; then
  module="$PWD/node_modules/playwright"
fi
if [[ ! -f "$module/cli.js" ]]; then
  if [[ -z "$toolchain" || ! -f "$toolchain/package.json" ]]; then
    printf 'No locked Playwright module is available to resolve browser dependencies.\n' >&2
    exit 1
  fi
  npm ci --prefix "$toolchain" --ignore-scripts --omit=optional --no-audit --no-fund
  module="$toolchain/node_modules/playwright"
fi

if [[ ! -f "$module/cli.js" ]]; then
  printf 'Playwright module is missing its CLI at %s.\n' "$module" >&2
  exit 1
fi

# Playwright elevates itself with sudo. Prove that the worker grants it without
# a prompt so a missing grant fails here instead of inside a browser launch.
if ! sudo -n true 2>/dev/null; then
  printf 'Self-hosted Linux workers must grant passwordless sudo to install browser libraries.\n' >&2
  exit 1
fi

printf 'Installing native libraries for the %s browser.\n' "$browser"
node "$module/cli.js" install-deps "$browser"
