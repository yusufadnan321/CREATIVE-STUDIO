"""Running external programs (FFmpeg, FFprobe) safely.

* Arguments are always passed as a list — never through a shell.
* No console window flashes up on Windows.
* Output is decoded as UTF-8 with replacement, so odd bytes never raise.
* A timeout and an optional cancellation check are enforced; the process is killed
  if either triggers.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from creative_studio.errors import ExternalToolError, OperationCancelled

log = logging.getLogger(__name__)

_POLL_INTERVAL_S = 0.1
_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass(frozen=True)
class ToolResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def stderr_tail(self, lines: int = 15) -> str:
        return "\n".join(self.stderr.strip().splitlines()[-lines:])


ToolRunner = Callable[..., ToolResult]


def run_tool(
    args: Sequence[str | Path],
    *,
    timeout: float = 30.0,
    is_cancelled: Callable[[], bool] | None = None,
) -> ToolResult:
    """Run a program to completion and capture its output.

    Raises ExternalToolError if it cannot be started or exceeds ``timeout``, and
    OperationCancelled if ``is_cancelled`` returns True while it runs. A non-zero
    exit code is *not* an exception — callers inspect ``ToolResult.ok``.
    """
    argv = tuple(str(a) for a in args)
    log.debug("Running: %s", subprocess.list2cmdline(argv))
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_CREATION_FLAGS,
        )
    except OSError as exc:
        raise ExternalToolError(
            f"Cannot start {argv[0]}: {exc}",
            user_message=f"Could not start the program:\n{argv[0]}",
        ) from exc

    deadline = time.monotonic() + timeout
    while True:
        try:
            out, err = proc.communicate(timeout=_POLL_INTERVAL_S)
            break
        except subprocess.TimeoutExpired:
            if is_cancelled is not None and is_cancelled():
                _kill(proc)
                raise OperationCancelled(f"Cancelled: {argv[0]}")
            if time.monotonic() > deadline:
                _kill(proc)
                raise ExternalToolError(
                    f"{argv[0]} did not finish within {timeout:.0f} s",
                    user_message=f"The program took too long to respond:\n{argv[0]}",
                ) from None

    result = ToolResult(
        args=argv,
        returncode=proc.returncode,
        stdout=out.decode("utf-8", errors="replace"),
        stderr=err.decode("utf-8", errors="replace"),
    )
    if not result.ok:
        log.debug("%s exited with %s: %s", Path(argv[0]).name, result.returncode, result.stderr_tail(5))
    return result


def _kill(proc: subprocess.Popen[bytes]) -> None:
    proc.kill()
    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        log.warning("Process %s did not exit after kill", proc.pid)
