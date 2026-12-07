"""CI must run the tests that carry no browser marker.

The browser step selects tests by marker, so an unmarked test (the Lambda
suite, the eval harness tests) is only run by the unit-test step. These tests
pin that step and check the two selections cover every non-slow test.
"""

import re
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci-cd.yml"
UNIT_SELECTION = "not (e2e or validation or a11y or slow or ci)"
BROWSER_SELECTION = "e2e or validation or a11y or ci"


def pytest_commands() -> list[str]:
    return re.findall(r"run: (uv run pytest .*)", WORKFLOW.read_text())


def test_workflow_runs_the_unmarked_tests():
    commands = [c for c in pytest_commands() if f'-m "{UNIT_SELECTION}"' in c]
    assert len(commands) == 1
    # No path argument: testpaths must apply, so lambda/tests is included.
    assert not re.search(r"pytest\s+(tests|lambda)", commands[0])


def test_workflow_still_runs_the_browser_selection():
    assert any(f'-m "{BROWSER_SELECTION}"' in c for c in pytest_commands())


def test_selections_cover_every_registered_marker_except_slow():
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    options = config["tool"]["pytest"]["ini_options"]
    markers = {m.split(":", 1)[0].strip() for m in options["markers"]}
    excluded_from_unit = set(re.findall(r"\w+", UNIT_SELECTION)) - {"not", "or"}
    in_browser = set(re.findall(r"\w+", BROWSER_SELECTION)) - {"or"}
    # A marker excluded from the unit step must be run by the browser step,
    # or be `slow` (deliberately left out of CI).
    assert excluded_from_unit - in_browser == {"slow"}
    assert excluded_from_unit == markers
    assert "lambda/tests" in options["testpaths"]
