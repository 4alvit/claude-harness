"""Secret-free image qualification smoke; no model or remote API requests."""
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys


def main():
    root = Path('/opt/harness')
    if platform.system() != 'Linux' or platform.python_version() != '3.14.7':
        raise SystemExit('Requires Linux and exact Python3.14.7')
    if os.getuid() != 1000 or os.getgid() != 1000:
        raise SystemExit('Requires nonroot UID/GID1000')
    def command(argv):
        return subprocess.check_output(argv, timeout=30, text=True, stderr=subprocess.STDOUT).strip()
    assert command(['claude','--version']).startswith('2.1.267 ')
    assert command(['node','--version']) == 'v'+os.environ['PR_REPAIR_NODE_VERSION']
    assert re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', command(['npm','--version']))
    assert command(['gh','--version']).startswith('gh version '+os.environ['PR_REPAIR_GH_VERSION']+' ')
    assert command(['git','--version']).startswith('git version ')
    command(['ps','-p',str(os.getpid()),'-o','pid='])
    # This verifies exact FCC source fingerprint/launcher adapters, not just its version.
    compatibility = json.loads(command([sys.executable,str(root/'lib/fcc_vision_server.py'),'check']))
    assert compatibility['compatible'] is True
    command([sys.executable,str(root/'bin/harness'),'profiles','--backend','fcc'])
    print(json.dumps({'runtime': 'qualified_local_smoke', 'live_model_verified': False, 'fcc_compatible': True}))


if __name__ == '__main__':
    main()
