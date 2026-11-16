#!/usr/bin/env python3
"""Hold an OS-released lock across the full cron, including its subprocesses."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys

lock = Path.home() / '.arthur-digest/earnings_notes/cron.lock'
lock.parent.mkdir(parents=True, exist_ok=True)
with lock.open('a') as handle:
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print('earnings cron already running', file=sys.stderr)
        raise SystemExit(0)
    # Pass the FD so descendants retain the lock even if this wrapper is killed.
    result = subprocess.run(['/bin/zsh', *sys.argv[1:]],
                            env={**os.environ, 'EARNINGS_LOCKED': '1'},
                            pass_fds=(handle.fileno(),))
    raise SystemExit(result.returncode)
