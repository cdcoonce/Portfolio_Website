"""The deployed SDK version must be the one the tests and evals run on."""

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def locked_version(package: str) -> str:
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text())
    (entry,) = [p for p in lock["package"] if p["name"] == package]
    return entry["version"]


def required_pins() -> dict[str, str]:
    pins = {}
    for line in (REPO_ROOT / "lambda" / "requirements.txt").read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s;]+)", line)
        assert match, f"requirements.txt line is not an exact pin: {line!r}"
        pins[match.group(1).lower()] = match.group(2)
    return pins


def test_every_lambda_requirement_is_an_exact_pin_matching_the_lockfile():
    pins = required_pins()
    assert "anthropic" in pins
    for package, version in pins.items():
        assert version == locked_version(package)


def third_party_imports() -> set[str]:
    import ast
    import sys

    tree = ast.parse((REPO_ROOT / "lambda" / "lambda_function.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return {name for name in names if name not in sys.stdlib_module_names}


def test_every_third_party_import_of_the_lambda_is_pinned():
    # A package the handler imports directly must not float with the SDK's
    # transitive resolution at packaging time (httpx did, 2026-12-07).
    imports = third_party_imports()
    assert {"anthropic", "httpx"} <= imports
    assert imports <= set(required_pins())
