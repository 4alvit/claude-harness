"""Secret-free readiness classification; a connection is not a successful graph query."""
from __future__ import annotations
from pathlib import Path
import shutil
import subprocess
import worker_config


def inspect(root: Path, *, live=False, runner=subprocess.run):
    try:
        worker_config.load(root / 'mcp.graphify.json', {'graphify'})
    except ValueError:
        return {'status': 'configuration_missing_or_invalid', 'action': 'Run bin/setup with --profile graphify; configuration must use the reviewed HTTPS endpoint.'}
    if not live:
        return {'status': 'configured', 'authenticated': None, 'query_verified': False}
    claude = shutil.which('claude')
    if not claude:
        return {'status': 'claude_missing', 'query_verified': False}
    try:
        result = runner([claude, 'mcp', 'get', 'graphify'], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return {'status': 'connection_check_failed', 'query_verified': False}
    text = result.stdout + result.stderr
    if 'Needs authentication' in text:
        return {'status': 'authentication_required', 'action': 'In Claude CLI run /mcp and authenticate graphify, then repeat a useful read-only query.', 'query_verified': False}
    if result.returncode == 0 and worker_config.GRAPHIFY_ENDPOINT in text and 'Connected' in text:
        return {'status': 'connected', 'scope': 'ambient_claude_connection_only', 'query_verified': False, 'action': 'Select and verify the intended workspace and repository before analysis. PR review enablement must be checked separately.'}
    return {'status': 'unavailable_or_unrecognized', 'query_verified': False, 'action': 'Inspect Graphify in Claude /mcp; no raw configuration or credentials are included in this diagnostic.'}
