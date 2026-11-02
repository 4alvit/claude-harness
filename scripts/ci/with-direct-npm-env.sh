#!/usr/bin/env bash
set -euo pipefail

if (($# == 0)); then
  printf 'Usage: %s COMMAND [ARG ...]\n' "$0" >&2
  exit 2
fi

if [[ -z "${GITHUB_ENV:-}" || ! -f "$GITHUB_ENV" || ! -w "$GITHUB_ENV" ]]; then
  printf 'GITHUB_ENV must point to a writable file for this browser CI job.\n' >&2
  exit 2
fi

unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
unset NPM_CONFIG_PROXY NPM_CONFIG_HTTPS_PROXY NPM_CONFIG_NOPROXY NPM_CONFIG_REGISTRY
unset npm_config_proxy npm_config_https_proxy npm_config_noproxy npm_config_registry
export NO_PROXY='*' no_proxy='*'
export NPM_CONFIG_PROXY=null NPM_CONFIG_HTTPS_PROXY=null
export npm_config_proxy=null npm_config_https_proxy=null
export NPM_CONFIG_NOPROXY='*' NPM_CONFIG_REGISTRY='https://registry.npmjs.org'
export npm_config_noproxy='*'
export npm_config_registry='https://registry.npmjs.org'

# The vendored reusable workflow installs its locked browser toolchain in a
# later step. Persist the direct npm settings there without logging proxy data.
{
  printf '%s\n' \
    'HTTP_PROXY=' \
    'HTTPS_PROXY=' \
    'ALL_PROXY=' \
    'http_proxy=' \
    'https_proxy=' \
    'all_proxy=' \
    'NO_PROXY=*' \
    'no_proxy=*' \
    'NPM_CONFIG_PROXY=null' \
    'NPM_CONFIG_HTTPS_PROXY=null' \
    'NPM_CONFIG_NOPROXY=*' \
    'NPM_CONFIG_REGISTRY=https://registry.npmjs.org' \
    'npm_config_proxy=null' \
    'npm_config_https_proxy=null' \
    'npm_config_noproxy=*' \
    'npm_config_registry=https://registry.npmjs.org'
} >> "$GITHUB_ENV"

printf '%s\n' 'Direct npm environment enabled for this browser job; runner egress audit remains active.'
exec "$@"
