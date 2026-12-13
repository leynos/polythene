"""CmdMox coverage of :func:`polythene.export_rootfs` at the process boundary.

The recording doubles in :mod:`tests.support.podman` replace ``run_cmd``
itself, so they assert the argv Polythene builds without ever starting a
process. These tests take the complementary route: they let ``run_cmd`` start
the real ``podman`` and ``tar`` names, and CmdMox's shims answer them. Nothing
contacts a container runtime, but the whole path — catalogues, echo, capture,
the ``podman export | tar`` pipeline, and exit-status handling — runs as
written.

This is deliberate non-circular verification: Cuprum and CmdMox are independent
implementations, so a Cuprum behaviour the doubles merely assume would fail
here. Real operating-system behaviour is still covered by
``tests/support/process.py`` callers and the real-process CLI tests; CmdMox
stands in only for tools this host cannot or should not start.
"""

from __future__ import annotations

import typing as typ

import pytest

import polythene.isolation as isolation

if typ.TYPE_CHECKING:
    from pathlib import Path

    from cmd_mox import CmdMox, CommandDouble
    from cmd_mox.ipc import Invocation

IMAGE = "localhost/example:latest"
CONTAINER_ID = "0123456789abcdef"


def _podman_handler(invocation: Invocation) -> tuple[str, str, int]:
    """Answer a ``podman`` invocation the way the real tool would.

    ``podman image exists`` reports presence, ``create`` prints a container
    identifier that the export step consumes, and ``export`` writes a short
    archive body the ``tar`` shim then receives through a real pipe.
    """
    match invocation.args:
        case ("image", "exists", _):
            return ("", "", 0)
        case ("create", *_):
            return (f"{CONTAINER_ID}\n", "", 0)
        case ("export", _):
            return ("archive-body", "", 0)
        case ("pull", _) | ("rm", _):
            return ("ignored\n", "", 0)
        case _:
            return ("", f"unexpected podman call: {invocation.args}", 2)


#: What the ``tar`` shim received on stdin, captured so a test can prove the
#: pipeline really carried the producer's bytes through a pipe.
_TAR_STDIN: list[str] = []


def _tar_handler(invocation: Invocation) -> tuple[str, str, int]:
    """Record the piped archive body and report success."""
    _TAR_STDIN.append(invocation.stdin)
    return ("", "", 0)


def _record_podman(cmd_mox: CmdMox) -> CommandDouble:
    """Register the ``podman`` spy and return it for assertion."""
    return cmd_mox.spy("podman").runs(_podman_handler)


def test_export_rootfs_runs_the_real_pipeline_through_shims(
    cmd_mox: CmdMox,
    tmp_path: Path,
) -> None:
    """A local image is exported by a real ``podman export | tar`` pipeline."""
    _TAR_STDIN.clear()
    podman = _record_podman(cmd_mox)
    tar = cmd_mox.spy("tar").runs(_tar_handler)

    dest = tmp_path / "rootfs"
    isolation.export_rootfs(IMAGE, dest)

    assert [tuple(inv.args) for inv in podman.invocations] == [
        ("image", "exists", IMAGE),
        ("create", "--pull=never", IMAGE, "true"),
        ("export", CONTAINER_ID),
        ("rm", CONTAINER_ID),
    ]
    assert [tuple(inv.args) for inv in tar.invocations] == [
        ("-C", str(dest), "-x"),
    ]
    assert _TAR_STDIN == ["archive-body"], "the archive crossed a real pipe"
    assert dest.is_dir()


def test_export_rootfs_pulls_only_when_the_probe_reports_absence(
    cmd_mox: CmdMox,
    tmp_path: Path,
) -> None:
    """An absent image adds one ``podman pull`` before the container is made."""
    calls: list[tuple[str, ...]] = []

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Report absence once, then behave as the happy path."""
        args = tuple(invocation.args)
        calls.append(args)
        if args[:2] == ("image", "exists"):
            return ("", "", 1)
        return _podman_handler(invocation)

    cmd_mox.spy("podman").runs(handler)
    cmd_mox.spy("tar").runs(_tar_handler)

    isolation.export_rootfs(IMAGE, tmp_path / "rootfs")

    assert calls == [
        ("image", "exists", IMAGE),
        ("pull", IMAGE),
        ("create", "--pull=never", IMAGE, "true"),
        ("export", CONTAINER_ID),
        ("rm", CONTAINER_ID),
    ]


def test_export_rootfs_reports_a_storage_failure_from_the_probe(
    cmd_mox: CmdMox,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A probe status outside 0/1 is fatal and names its stderr diagnostic."""

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Fail the existence probe with Podman's storage-error status."""
        return ("", "cannot read storage\n", 125)

    cmd_mox.spy("podman").runs(handler)
    # `export_rootfs` resolves both commands before probing, so a host without
    # `tar` would fail with 127 from `get_command` before the probe runs. The
    # spy keeps resolution succeeding; the export must never reach it.
    tar = cmd_mox.spy("tar").runs(_tar_handler)

    with pytest.raises(SystemExit) as excinfo:
        isolation.export_rootfs(IMAGE, tmp_path / "rootfs")

    assert excinfo.value.code == 125
    assert "cannot read storage" in capsys.readouterr().err
    assert not (tmp_path / "rootfs").exists()
    assert tar.call_count == 0, "the probe failure should stop before export"
