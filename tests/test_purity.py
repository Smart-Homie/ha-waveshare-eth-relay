"""The core safety modules must stay free of I/O and Home Assistant imports."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parent.parent / "custom_components" / "waveshare_eth_relay"
PURE_MODULES = ["protocol.py", "guard.py"]
FORBIDDEN = {"homeassistant", "socket", "asyncio", "time", "threading", "requests", "aiohttp"}


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


@pytest.mark.parametrize("module", PURE_MODULES)
def test_module_is_pure(module: str) -> None:
    assert not _imported_roots(PACKAGE / module) & FORBIDDEN
