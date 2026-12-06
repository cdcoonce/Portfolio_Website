"""Tests for evals.credentials. Fakes only: never runs `security`, never reads a real key."""

import subprocess

import pytest

from evals.credentials import KEYCHAIN_SERVICE, resolve_api_key


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


class FakeRunner:
    """Records calls and returns a scripted result or raises a scripted error."""

    def __init__(self, *, returncode: int = 0, stdout: str = "", raises: Exception | None = None):
        self.returncode = returncode
        self.stdout = stdout
        self.raises = raises
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, "")


class TestResolveApiKey:
    def test_env_var_wins_and_command_is_not_run(self):
        runner = FakeRunner(stdout="from-keychain\n")
        key = resolve_api_key({"ANTHROPIC_API_KEY": " env-key \n"}, run_command=runner,
                              platform="darwin")
        assert key == "env-key"
        assert runner.calls == []

    def test_blank_env_var_falls_through_to_keychain(self):
        runner = FakeRunner(stdout="kc-key\n")
        key = resolve_api_key({"ANTHROPIC_API_KEY": "   "}, run_command=runner,
                              platform="darwin")
        assert key == "kc-key"
        assert runner.calls == [
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"]
        ]

    def test_darwin_returns_stripped_stdout(self):
        runner = FakeRunner(stdout="  kc-key \n")
        assert resolve_api_key({}, run_command=runner, platform="darwin") == "kc-key"

    def test_darwin_nonzero_returncode_is_none(self):
        runner = FakeRunner(returncode=44, stdout="ignored")
        assert resolve_api_key({}, run_command=runner, platform="darwin") is None

    def test_darwin_blank_stdout_is_none(self):
        runner = FakeRunner(stdout="\n")
        assert resolve_api_key({}, run_command=runner, platform="darwin") is None

    def test_missing_security_binary_is_none(self):
        runner = FakeRunner(raises=FileNotFoundError("security"))
        assert resolve_api_key({}, run_command=runner, platform="darwin") is None

    def test_timeout_is_none(self):
        runner = FakeRunner(raises=subprocess.TimeoutExpired(cmd="security", timeout=10))
        assert resolve_api_key({}, run_command=runner, platform="darwin") is None

    def test_non_darwin_never_runs_the_command(self):
        runner = FakeRunner(stdout="kc-key\n")
        assert resolve_api_key({}, run_command=runner, platform="linux") is None
        assert runner.calls == []
