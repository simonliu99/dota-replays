"""The application and its tests run on the Python standard library alone.

The case reads each source file's import statements, including imports inside
functions, rather than the modules a run happened to load, so its verdict does
not depend on what the host's python3 has installed or on test order.
"""

import ast
import os
import re
import subprocess
import sys
import tokenize
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
SEQUENCE_HELPERS = SCRIPTS / "lib"
PYTHON_SHEBANG = re.compile(
    rb"#![ \t]*(?:[^ \t\r\n]*/)?(?:env[ \t]+(?:-S[ \t]+)?)?"
    rb"python(?:3(?:\.[0-9]+)?)?(?:[ \t\r\n]|$)"
)
STDLIB_SINCE_PY314 = {"compression"}


def python_sources() -> dict[Path, bool]:
    """Map tracked Python sources to whether they can be launched directly."""
    tracked = subprocess.check_output(("git", "ls-files", "-z"), cwd=ROOT, timeout=10)
    sources = {}
    for name in tracked.split(b"\0"):
        if not name:
            continue
        path = ROOT / os.fsdecode(name)
        if not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"{path}: tracked path resolves outside the checkout")
        with path.open("rb") as source:
            first_line = source.readline(256)
            direct = bool(PYTHON_SHEBANG.match(first_line)) or (
                first_line.rstrip() == b"#!/bin/sh" and source.readline(256).rstrip() == b'""":"'
            )
        if path.suffix == ".py" or direct:
            sources[path] = direct
    return sources


def import_roots(path: Path, direct: bool, sources: dict[Path, bool]) -> tuple[tuple[Path, ...], ...]:
    """Return the search roots for each supported way of loading a source."""
    if path in (SCRIPTS / "sequence", SEQUENCE_HELPERS / "run_queue_progress.py"):
        return ((SEQUENCE_HELPERS, SCRIPTS),)
    if not direct or path.parent == ROOT:
        return ((ROOT,),)
    if path.match("test*.py") and path.stem.isidentifier() and all(
        directory / "__init__.py" in sources
        for directory in path.parents
        if directory != ROOT and directory.is_relative_to(ROOT)
    ):
        return ((ROOT,), (path.parent,))
    return ((path.parent,),)


def local_modules(sources: dict[Path, bool], roots: tuple[Path, ...]) -> set[str]:
    """Return the module and package names visible from the given roots."""
    names = set()
    for root in roots:
        for path in sources:
            if path.suffix != ".py" or not path.is_relative_to(root):
                continue
            parts = path.relative_to(root).parts
            name = path.stem if len(parts) == 1 else parts[0]
            if name.isidentifier():
                names.add(name)
    return names


def imported_names(path: Path) -> set[str]:
    """Return the top-level module names a source file imports."""
    with tokenize.open(path) as source:
        tree = ast.parse(source.read(), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


class TestStandardLibraryOnly(unittest.TestCase):
    def test_no_source_imports_a_module_outside_the_standard_library(self):
        sources = python_sources()
        self.assertGreaterEqual(len(sources), 8)
        stdlib = sys.stdlib_module_names | STDLIB_SINCE_PY314
        outside = {}
        for path, direct in sources.items():
            imports = imported_names(path) - stdlib
            missing = set()
            for roots in import_roots(path, direct, sources):
                missing.update(imports - local_modules(sources, roots))
            if missing:
                outside[str(path.relative_to(ROOT))] = sorted(missing)
        self.assertEqual(outside, {})


if __name__ == "__main__":
    unittest.main()
