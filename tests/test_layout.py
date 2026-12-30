"""Decision 12: nothing under `tool/` imports `hosts`, `entrypoints` or `git`, and
nothing under `hosts/` imports `entrypoints`."""

from __future__ import annotations

import ast
from pathlib import Path

import another_auto_reviewer.hosts
import another_auto_reviewer.tool

PACKAGE = "another_auto_reviewer"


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


def _offending_imports(path: Path, forbidden: frozenset[str]) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(), filename=str(path))
    return tuple(
        f"{path.name}:{node.lineno}: {ast.unparse(node)}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom) and _touched(node) & forbidden
    )


def _offenders(package, forbidden: frozenset[str]) -> tuple[str, ...]:
    files = sorted(Path(package.__file__).parent.rglob("*.py"))
    return tuple(line for p in files for line in _offending_imports(p, forbidden))


def test_tool_imports_no_host_or_entrypoint_code() -> None:
    assert _offenders(another_auto_reviewer.tool, frozenset({"git", "hosts", "entrypoints"})) == ()


def test_hosts_import_no_entrypoint_code() -> None:
    assert _offenders(another_auto_reviewer.hosts, frozenset({"entrypoints"})) == ()
