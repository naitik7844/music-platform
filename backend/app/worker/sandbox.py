"""Process sandbox for FFmpeg.

FFmpeg never runs through a shell: arguments are passed as a list, the working directory is a
per-job temp directory, and the child environment is scrubbed down to PATH and temp/home paths
inside the work directory (no cloud credentials, queue URLs, or proxy variables).

Network isolation is supplied by `FFMPEG_SANDBOX_PREFIX`. In production the worker refuses to
start unless that prefix declares a network namespace (for example bubblewrap's
`--unshare-net`). Locally the prefix may be empty, which gives argument and environment hygiene
but not OS-level egress blocking; see docs/architecture.md.
"""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import signal
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

WORKDIR_PLACEHOLDER = "{workdir}"
NETWORK_ISOLATION_FLAGS = frozenset({"--unshare-net", "--net=none"})
MAX_ERROR_CHARS = 800


class SandboxError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class SandboxTimeout(SandboxError):
    def __init__(self, timeout_seconds: float) -> None:
        super().__init__(
            "ffmpeg_timeout",
            f"FFmpeg exceeded the {timeout_seconds:g} second time limit and was terminated.",
        )


class SandboxPolicyError(RuntimeError):
    """The worker is configured without the isolation required for its environment."""


@dataclass(frozen=True, slots=True)
class SandboxConfig:
    ffmpeg_binary: str
    timeout_seconds: float
    prefix: tuple[str, ...]
    workdir: Path


@dataclass(frozen=True, slots=True)
class SandboxResult:
    returncode: int
    stdout: str
    stderr: str


def parse_sandbox_prefix(value: str) -> tuple[str, ...]:
    cleaned = value.strip()
    if not cleaned:
        return ()
    return tuple(shlex.split(cleaned))


def prefix_isolates_network(prefix: Sequence[str]) -> bool:
    return any(token in NETWORK_ISOLATION_FLAGS for token in prefix)


def ensure_sandbox_policy(settings: object) -> tuple[str, ...]:
    """Return the parsed sandbox prefix, refusing unsafe production configurations."""
    prefix = parse_sandbox_prefix(str(getattr(settings, "ffmpeg_sandbox_prefix", "")))
    is_production = bool(getattr(settings, "is_production", False))
    if is_production and not prefix_isolates_network(prefix):
        raise SandboxPolicyError(
            "FFMPEG_SANDBOX_PREFIX must isolate FFmpeg from the network in production "
            "(for example a bubblewrap prefix containing --unshare-net)."
        )
    return prefix


def resolve_executable(binary: str) -> str:
    candidate = Path(binary)
    if candidate.is_file():
        return str(candidate.resolve())
    found = shutil.which(binary)
    if found is None:
        raise SandboxError(
            "ffmpeg_not_found",
            "The configured FFmpeg binary could not be found. Looked for "
            f"'{binary}' on PATH and as an absolute path.",
        )
    return found


def build_sandbox_command(config: SandboxConfig, args: Sequence[str]) -> list[str]:
    """Build the argv list. Never returns a shell string."""
    argv = [config.ffmpeg_binary, *(str(arg) for arg in args)]
    if not config.prefix:
        return argv
    if not any(WORKDIR_PLACEHOLDER in token for token in config.prefix):
        raise SandboxError(
            "invalid_sandbox_prefix",
            f"FFMPEG_SANDBOX_PREFIX must contain {WORKDIR_PLACEHOLDER} so the sandbox can reach "
            "the per-job work directory.",
        )
    prefix = [token.replace(WORKDIR_PLACEHOLDER, str(config.workdir)) for token in config.prefix]
    return [*prefix, *argv]


def build_child_env(workdir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Minimal environment: no credentials, proxies, or service URLs from the parent process."""
    tmp_dir = workdir / "tmp"
    home_dir = workdir / "home"
    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home_dir),
        "USERPROFILE": str(home_dir),
        "TMP": str(tmp_dir),
        "TEMP": str(tmp_dir),
        "TMPDIR": str(tmp_dir),
        "LC_ALL": "C",
    }
    for key in ("SYSTEMROOT", "WINDIR", "COMSPEC"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    if extra:
        env.update(extra)
    return env


def _short_error(stderr: str) -> str:
    cleaned = stderr.strip()
    if not cleaned:
        return "FFmpeg exited with an error."
    lines = [line for line in cleaned.splitlines() if line.strip()]
    tail = " | ".join(lines[-4:])
    if len(tail) > MAX_ERROR_CHARS:
        tail = tail[-MAX_ERROR_CHARS:]
    return tail


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "posix":
            # POSIX-only attributes: resolve dynamically so the module imports on Windows too.
            killpg = getattr(os, "killpg")  # noqa: B009 - POSIX-only attribute
            getpgid = getattr(os, "getpgid")  # noqa: B009 - POSIX-only attribute
            sigkill = getattr(signal, "SIGKILL")  # noqa: B009 - POSIX-only attribute
            killpg(getpgid(proc.pid), sigkill)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except (TimeoutError, ProcessLookupError):
        pass


async def run_sandboxed(
    config: SandboxConfig,
    args: Sequence[str],
    *,
    allow_exit_codes: tuple[int, ...] = (0,),
    env_extra: dict[str, str] | None = None,
) -> SandboxResult:
    """Run one process in the per-job work directory and return its output.

    Raises SandboxError (or SandboxTimeout) when the exit code is not allowed or the time limit
    is exceeded. The child process tree is killed on timeout.
    """
    workdir = config.workdir
    (workdir / "tmp").mkdir(parents=True, exist_ok=True)
    (workdir / "home").mkdir(parents=True, exist_ok=True)
    resolved = replace(config, ffmpeg_binary=resolve_executable(config.ffmpeg_binary))
    command = build_sandbox_command(resolved, args)
    env = build_child_env(workdir, env_extra)

    spawn_kwargs: dict[str, object] = {}
    if os.name == "posix":
        spawn_kwargs["start_new_session"] = True
    elif os.name == "nt":
        # This constant exists only on Windows; getattr keeps POSIX type checks green.
        spawn_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    proc = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(workdir),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **spawn_kwargs,  # type: ignore[arg-type]
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=config.timeout_seconds
        )
    except TimeoutError:
        await _terminate(proc)
        raise SandboxTimeout(config.timeout_seconds) from None

    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")
    returncode = proc.returncode if proc.returncode is not None else -1
    if returncode not in allow_exit_codes:
        raise SandboxError("ffmpeg_failed", _short_error(stderr))
    return SandboxResult(returncode=returncode, stdout=stdout, stderr=stderr)


def python_for_tests() -> str:
    """Executable used by sandbox tests to emulate a child process cross-platform."""
    return sys.executable
