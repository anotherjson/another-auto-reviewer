"""Decision 12: nothing under `tool/` imports `hosts`, `entrypoints` or `git`."""

from __future__ import annotations

import ast
from pathlib import Path

import another_auto_reviewer.tool

PACKAGE = "another_auto_reviewer"
FORBIDDEN = frozenset({"git", "hosts", "entrypoints"})


def _touched(node: ast.Import | ast.ImportFrom) -> frozenset[str]:
    """Top-level sibling package(s) an import statement reaches into."""
    if isinstance(node, ast.Import):
        return frozenset(
            alias.name.removeprefix(f"{PACKAGE}.").split(".")[0]
            for alias in node.names
            if alias.name.startswith(f"{PACKAGE}.")
        )
    head = (node.module or "").removeprefix(PACKAGE).lstrip(".").split(".")[0]
    return frozenset({head}) if head else frozenset(alias.name for alias in node.names)


def _offending_imports(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(), filename=str(path))
    return tuple(
        f"{path.name}:{node.lineno}: {ast.unparse(node)}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom) and _touched(node) & FORBIDDEN
    )


def test_tool_imports_no_host_or_entrypoint_code() -> None:
    tool_dir = Path(another_auto_reviewer.tool.__file__).parent
    files = sorted(tool_dir.rglob("*.py"))
    offenders = tuple(line for p in files for line in _offending_imports(p))
    assert offenders == ()
