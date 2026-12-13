"""The CLI keeps its exit status when a reader of one stream has gone away.

CPython flushes ``sys.stdout`` and ``sys.stderr`` after every ``atexit``
callback. A reader that has disappeared — ``polythene ... | head -0`` — makes
that final flush fail, and the interpreter then exits 120 in place of whatever
status the application asked for. :func:`polythene.isolation.main` arms
Cuprum's guard at the entry point, and these tests hold it there.

Each test closes a real pipe descriptor in the child, through
``StdioTarget.fd``; no shell is involved, so the status observed is exactly the
one the child exited with.
"""

from __future__ import annotations

import os
import sys
import typing as typ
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

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_with_a_closed_reader(argv: cabc.Sequence[str], stream: str) -> int:
    """Run ``argv`` with ``stream``'s reader already gone and return its status."""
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
    command = sh.make(python, catalogue=catalogue)(*argv)
    try:
        result = command.run_sync(
            output=options,
            context=ExecutionContext(cwd=REPO_ROOT),
            timeout=60,
        )
    finally:
        os.close(write_fd)
    return result.exit_code


def test_the_cli_keeps_its_status_when_the_stderr_reader_is_gone() -> None:
    """``polythene exec`` on a missing rootfs reports 1, not CPython's 120.

    The diagnostic path writes only to stderr, so stderr is the stream whose
    closed reader this exercises: without the guard armed in ``main`` the
    child would exit 120 here.
    """
    status = _run_with_a_closed_reader(
        ["-m", "polythene", "exec", "no-such-uuid", "--", "true"], "stderr"
    )

    assert status == 1


#: A child that writes one line to the stream named by ``sys.argv[1]`` and then
#: exits 1. The guard is armed only when ``sys.argv[2] == "guarded"``, so the
#: same source proves both that the closed reader breaks the status and that
#: the guard repairs it.
_REPORTER = """
import sys
import cuprum

if sys.argv[2] == "guarded":
    cuprum.install_exit_status_guard()
stream = sys.stdout if sys.argv[1] == "stdout" else sys.stderr
stream.write("report\\n")
raise SystemExit(1)
"""


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_the_guard_repairs_a_closed_reader_on_either_stream(stream: str) -> None:
    """Without the guard the status is 120; with it, the requested 1 survives.

    Both halves are asserted, so neither case can pass vacuously: the unguarded
    run proves the closed reader really reaches the final flush on this stream,
    and the guarded run proves the guard handles it. The child holds the guard
    itself, so this is independent of ``polythene`` — it pins Cuprum's
    behaviour, which is what the CLI relies on.
    """
    unguarded = _run_with_a_closed_reader(["-c", _REPORTER, stream, "plain"], stream)
    guarded = _run_with_a_closed_reader(["-c", _REPORTER, stream, "guarded"], stream)

    assert unguarded == 120, "the closed reader did not reach CPython's flush"
    assert guarded == 1


def test_the_guard_is_idempotent() -> None:
    """Arming the guard twice is a no-op, so import order cannot double it."""
    from cuprum import install_exit_status_guard

    install_exit_status_guard()
    install_exit_status_guard()
