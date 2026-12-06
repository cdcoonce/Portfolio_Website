"""Resolve the Anthropic API key from the environment or the macOS login Keychain."""

import subprocess
import sys
from typing import Callable, Mapping

KEYCHAIN_SERVICE = "portfolio-evals-anthropic"
_TIMEOUT_SECONDS = 10


def _default_run_command(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, capture_output=True, text=True, shell=False, timeout=_TIMEOUT_SECONDS
    )


def resolve_api_key(
    env: Mapping[str, str],
    *,
    run_command: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    platform: str = sys.platform,
) -> str | None:
    """Find the Anthropic API key without ever exposing its value.

    Parameters
    ----------
    env : Mapping[str, str]
        Environment to read ``ANTHROPIC_API_KEY`` from.
    run_command : Callable, optional
        Runs a command and returns a ``CompletedProcess``; injectable for tests.
    platform : str
        Platform name; the Keychain is only queried on ``"darwin"``.

    Returns
    -------
    str | None
        The stripped key, or None when none is available. Never raises on a
        Keychain failure.
    """
    key = (env.get("ANTHROPIC_API_KEY") or "").strip()
    if key:
        return key
    if platform != "darwin":
        return None
    run = run_command or _default_run_command
    try:
        result = run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return (result.stdout or "").strip() or None
