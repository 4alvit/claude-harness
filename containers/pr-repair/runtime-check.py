"""Secret-free image qualification smoke; no model or remote API requests."""
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time


SMOKE_SECONDS = 180
PROBE_SECONDS = 30
FCC_CHECK_SECONDS = 120


def main():
    deadline = time.monotonic() + SMOKE_SECONDS
    root = Path('/opt/harness')
    if platform.system() != 'Linux' or platform.python_version() != '3.14.10':
        raise SystemExit('Requires Linux and exact Python3.14.10')
    if os.getuid() != 1000 or os.getgid() != 1000:
        raise SystemExit('Requires nonroot UID/GID1000')
    def command(stage, argv, seconds=PROBE_SECONDS, env=None):
        started = time.monotonic()
        end = min(deadline, started + seconds)
        if end <= started:
            raise TimeoutError(f'Runtime probe {stage}: smoke deadline exhausted')
        try:
            output = subprocess.check_output(argv, timeout=end-started, text=True, stderr=subprocess.STDOUT, env=env)
        except subprocess.TimeoutExpired:
            raise TimeoutError(f'Runtime probe {stage}: timed out after {time.monotonic()-started:.3f}s') from None
        if time.monotonic() >= end:
            raise TimeoutError(f'Runtime probe {stage}: late result after {time.monotonic()-started:.3f}s')
        return output.strip()
    assert command('claude', ['claude','--version']).startswith('2.1.267 ')
    assert command('node', ['node','--version']) == 'v'+os.environ['PR_REPAIR_NODE_VERSION']
    assert re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', command('npm', ['npm','--version']))
    assert command('gh', ['gh','--version'], env={**os.environ, 'GH_NO_UPDATE_NOTIFIER': '1'}).startswith('gh version '+os.environ['PR_REPAIR_GH_VERSION']+' ')
    assert command('git', ['git','--version']).startswith('git version ')
    command('process', ['ps','-p',str(os.getpid()),'-o','pid='])
    # This verifies exact FCC source fingerprint/launcher adapters, not just its version.
    # Cold FCC imports have their own allowance inside the same smoke deadline.
    compatibility = json.loads(command('fcc_compatibility',
        [sys.executable,str(root/'lib/fcc_vision_server.py'),'check'], FCC_CHECK_SECONDS))
    assert compatibility['compatible'] is True
    command('profiles', [sys.executable,str(root/'bin/harness'),'profiles','--backend','fcc'])
    reporting = json.loads(command('reporting', [str(root/'reporting/reporting-mcp'), '--check']))
    assert reporting['compatible'] is True and reporting['tool_names'] == ['report_result'], reporting
    print(json.dumps({'runtime': 'qualified_local_smoke', 'live_model_verified': False, 'fcc_compatible': True,
                      'reporting_mcp': True}))


if __name__ == '__main__':
    main()
