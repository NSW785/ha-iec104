"""Ensure the protocol package stays independent of Home Assistant (ADR-003)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

PROTO_DIR = (
    Path(__file__).resolve().parents[2] / "custom_components" / "iec104" / "iec104proto"
)
FORBIDDEN_PREFIXES = (
    "homeassistant",
    "custom_components",
    "probatio",
    "voluptuous",
)


def _python_files() -> list[Path]:
    files = sorted(PROTO_DIR.rglob("*.py"))
    assert files, f"no Python files found in {PROTO_DIR}"
    return files


def test_no_forbidden_imports() -> None:
    """No module may import Home Assistant or reach into the parent package."""
    violations: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        depth = len(path.relative_to(PROTO_DIR).parts)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                # A relative import climbing above the package root is forbidden.
                if node.level > depth:
                    violations.append(f"{path.name}: relative import above package")
                    continue
                names = [node.module or ""] if node.level == 0 else []
            else:
                continue
            violations.extend(
                f"{path.name}: imports {name}"
                for name in names
                if name.startswith(FORBIDDEN_PREFIXES)
            )
    assert violations == []


def test_imports_without_homeassistant() -> None:
    """The package imports in a fresh interpreter where HA is unavailable."""
    code = (
        "import sys\n"
        "sys.modules['homeassistant'] = None\n"
        f"sys.path.insert(0, {str(PROTO_DIR.parent)!r})\n"
        "import iec104proto\n"
        "print(iec104proto.__version__)\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()
