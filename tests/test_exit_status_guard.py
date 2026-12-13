"""The CLI keeps its exit status when a reader of one stream has gone away.

CPython flushes ``sys.stdout`` and ``sys.stderr`` after every ``atexit``
callback. A reader that has disappeared — ``polythene ... | head -0`` — makes
that final flush fail, and the interpreter then exits 120 in place of whatever
status the application asked for. :func:`polythene.isolation.main` arms
Cuprum's guard at the entry point, and these tests hold it there.

The reader is closed with a real pipe descriptor handed to the child through
``StdioTarget.fd``; no shell is involved, so the status observed is exactly the
one the child exited with.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from cuprum import (
    ExecutionContext,
    Program,
    ProgramCatalogue,
    RunOutputOptions,
    StdioTarget,
    sh,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_with_a_closed_reader(stream: str) -> int:
    """Run one failing CLI invocation with ``stream``'s reader already gone."""
    read_fd, write_fd = os.pipe()
    os.close(read_fd)  # the reader leaves before the child writes anything
    dead = StdioTarget.fd(write_fd)
    live = StdioTarget.path(os.devnull)
    options = RunOutputOptions(
        capture=False,
        stdout=dead if stream == "stdout" else live,
        stderr=dead if stream == "stderr" else live,
    )

    python = Program(sys.executable)
    catalogue = ProgramCatalogue.from_programs(python, name="exit-status-probe")
    command = sh.make(python, catalogue=catalogue)(
        "-m", "polythene", "exec", "no-such-uuid", "--", "true"
    )
    try:
        result = command.run_sync(
            output=options,
            context=ExecutionContext(cwd=REPO_ROOT),
            timeout=60,
        )
    finally:
        os.close(write_fd)
    return result.exit_code


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_closed_reader_does_not_replace_the_exit_status(stream: str) -> None:
    """A missing rootfs still reports 1, not CPython's flush-failure 120."""
    assert _run_with_a_closed_reader(stream) == 1


def test_the_guard_is_idempotent() -> None:
    """Arming the guard twice is a no-op, so import order cannot double it."""
    from cuprum import install_exit_status_guard

    install_exit_status_guard()
    install_exit_status_guard()
