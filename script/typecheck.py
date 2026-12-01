"""Run mypy (strict) in two passes.

The protocol package is imported under two names: as
``custom_components.iec104.iec104proto`` by Home Assistant and as the
stand-alone top-level package ``iec104proto`` by the isolated protocol
tests. mypy cannot check one file under two module names in one run, so:

1. integration + HA tests (files from pyproject.toml),
2. protocol tests, with ``custom_components/iec104`` on the module path.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    """Run both passes and return the combined exit code."""
    mypy = [sys.executable, "-m", "mypy"]
    first = subprocess.run(mypy, cwd=ROOT, check=False)
    env = dict(os.environ)
    env["MYPYPATH"] = str(ROOT / "custom_components" / "iec104")
    second = subprocess.run(
        [*mypy, "tests/protocol", "tests/mock_scada.py"],
        cwd=ROOT,
        env=env,
        check=False,
    )
    return first.returncode or second.returncode


if __name__ == "__main__":
    sys.exit(main())
