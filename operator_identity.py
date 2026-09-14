"""Human-readable account identity; independent of snapshot writer ownership."""
import getpass
import os
import subprocess
from functools import lru_cache


@lru_cache(maxsize=1)
def account_name():
    try:
        executable = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'whoami.exe') if os.name == 'nt' else 'whoami'
        result = subprocess.run(
            [executable], capture_output=True, text=True, timeout=3, check=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0,
        )
        name = result.stdout.strip()
        if name:
            return name
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return getpass.getuser()
