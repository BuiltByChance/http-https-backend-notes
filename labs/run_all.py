"""Run the HTTP review labs with the current Python interpreter."""

import argparse
import os
from pathlib import Path
import subprocess
import sys


CORE = ("http_basics.py", "cache.py", "web.py", "retries.py")
FULL = (*CORE, "auth.py", "transport/run.py")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", action="store_true", help="run only the standard-library experiments")
    scripts = CORE if parser.parse_args().core else FULL
    root = Path(__file__).resolve().parent
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise SystemExit("Run without -O or PYTHONOPTIMIZE to enable the experiment assertions.")
    if "auth.py" in scripts:
        try:
            import aioquic, cryptography, h2, hpack, pylsqpack  # noqa: F401
        except ImportError as exc:
            print(f"{exc}\nInstall: python -m pip install -r labs/transport/requirements.txt", file=sys.stderr)
            return 1
    for script in scripts:
        print(f"\n>>> {script}", flush=True)
        result = subprocess.run([sys.executable, str(root / script)])
        if result.returncode:
            return result.returncode
    print(f"\nPASS: {len(scripts)} experiment groups.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
