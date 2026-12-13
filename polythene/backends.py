"""Execution backends for the ``polythene exec`` command."""

from __future__ import annotations

import dataclasses as dc
import errno
import os
import typing as typ
from pathlib import Path

from cuprum import CommandResult, SafeCmdBuilder

from .cmd_utils import CommandOutcome, fail_on_error, failure_detail, run_cmd
from .script_utils import ensure_directory, get_command

__all__ = [
    "Backend",
    "BackendContext",
    "BubblewrapUnavailable",
    "create_backends",
    "ensure_runtime_paths",
]


Logger = typ.Callable[[str], None]


@dc.dataclass(slots=True, frozen=True)
class BackendContext:
    """Configuration shared between backend probes and execution."""

    logger: Logger
    timeout: int | None
    container_tmp: Path


PrepareFn = typ.Callable[[SafeCmdBuilder, Path, str], list[str] | None]
PrepareFactory = typ.Callable[[BackendContext], PrepareFn]


class BubblewrapUnavailable(RuntimeError):  # noqa: N818 - aligns with CLI wording
    """Raised when the host kernel forbids bubblewrap user namespaces."""


_UNPRIVILEGED_USERNS_PATH = Path("/proc/sys/kernel/unprivileged_userns_clone")
_BWRAP_SYSCTL_DISABLED = (
    "bubblewrap requires unprivileged user namespaces; falling back to proot"
)
_BWRAP_PERMISSION_DENIED = "unprivileged user namespaces disabled"


def _is_privileged_user() -> bool:
    """Return ``True`` when the current process is allowed privileged actions."""
    # ``geteuid`` is not available on Windows, but Polythene only targets Linux.
    # Guard in case someone executes the tests elsewhere.
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    return geteuid() == 0


def _reports_permission_denied(outcome: CommandOutcome) -> bool:
    """Return ``True`` when ``outcome`` failed for lack of user namespaces.

    A kernel that forbids unprivileged user namespaces makes ``bwrap`` fail
    with ``EPERM`` and a "Permission denied" diagnostic. That is a host
    property rather than a fault in the probe, so it is recognised here and
    turns into a fallback instead of a logged failure.
    """
    if fail_on_error(outcome) == 0:
        return False
    # A pipeline never reaches this predicate, and a foreground run captures
    # nothing, so an absent stream is a legitimate "nothing to inspect" here
    # rather than a forgotten capture. ``require_captured()`` would raise for
    # the foreground case, which is why the stream is read directly.
    stderr = outcome.stderr if isinstance(outcome, CommandResult) else None
    return "Permission denied" in (stderr or "")


def _is_bwrap_perm_error(exc: Exception) -> bool:
    """Return ``True`` when ``exc`` indicates user namespace permissions."""
    if isinstance(exc, OSError):
        return exc.errno == errno.EPERM
    return False


@dc.dataclass(slots=True, frozen=True)
class Backend:
    """Descriptor for an execution backend."""

    name: str
    binary: str
    prepare_factory: PrepareFactory
    ensure_dirs: bool = True
    requires_root: bool = False

    def run(
        self,
        root: Path,
        inner_cmd: str,
        *,
        context: BackendContext,
    ) -> tuple[str, int] | None:
        """Probe and run the backend, returning the chosen name and exit status."""
        logger = context.logger
        timeout = context.timeout
        try:
            tool = get_command(self.binary)
        except SystemExit as exc:
            logger(f"{self.name} unavailable: {exc}")
            return None

        if self.ensure_dirs:
            ensure_runtime_paths(root)

        try:
            prepare = self.prepare_factory(context)
            args = prepare(tool, root, inner_cmd)
        except BubblewrapUnavailable as exc:
            logger(str(exc))
            return None

        if args is None:
            logger(f"{self.name} unavailable during preparation")
            return None

        logger(f"Executing via {self.name}")
        outcome = run_cmd(tool(*args), fg=True, timeout=timeout)
        return (self.name, fail_on_error(outcome))


def ensure_runtime_paths(root: Path) -> None:
    """Ensure directories required by execution backends exist."""
    for sub in ("dev", "tmp"):
        ensure_directory(root / sub)


def _probe_bwrap_userns(bwrap: SafeCmdBuilder, context: BackendContext) -> list[str]:
    """Return the user-namespace flags, [] if the probe fails, or raise if refused."""
    logger = context.logger
    timeout = context.timeout
    if not _is_privileged_user():
        try:
            value = _UNPRIVILEGED_USERNS_PATH.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger(f"Unable to read /proc/sys/kernel/unprivileged_userns_clone: {exc}")
        else:
            if value == "0":
                raise BubblewrapUnavailable(_BWRAP_SYSCTL_DISABLED)

    try:
        # Captured, not foreground: a kernel that forbids unprivileged user
        # namespaces explains itself on the child's stderr, and an inherited
        # descriptor would send that diagnosis to the terminal instead of to
        # the detection below and to ``failure_detail``.
        outcome = run_cmd(
            bwrap(
                "--unshare-user",
                "--uid",
                "0",
                "--gid",
                "0",
                "--bind",
                "/",
                "/",
                "true",
            ),
            timeout=timeout,
        )
    except OSError as exc:
        if _is_bwrap_perm_error(exc):
            raise BubblewrapUnavailable(_BWRAP_PERMISSION_DENIED) from exc
        logger(f"User namespace probe failed: {exc}")
        return []

    if _reports_permission_denied(outcome):
        raise BubblewrapUnavailable(_BWRAP_PERMISSION_DENIED)
    if fail_on_error(outcome) != 0:
        logger(f"User namespace probe failed: {failure_detail(outcome)}")
        return []

    return ["--unshare-user", "--uid", "0", "--gid", "0"]


def _probe_bwrap_proc(
    bwrap: SafeCmdBuilder,
    base_flags: list[str],
    root: Path,
    *,
    timeout: int | None,
) -> list[str]:
    """Return the flags that mount /proc, or an empty list if the probe fails."""
    probe = [
        *base_flags,
        "--bind",
        str(root),
        "/",
        "--proc",
        "/proc",
        "true",
    ]
    try:
        outcome = run_cmd(bwrap(*probe), fg=True, timeout=timeout)
    except (FileNotFoundError, SystemExit, OSError):
        return []
    if fail_on_error(outcome) != 0:
        return []
    return ["--proc", "/proc"]


def make_prepare_bwrap(context: BackendContext) -> PrepareFn:
    """Build the bubblewrap preparation function for a backend context."""
    timeout = context.timeout
    container_tmp = context.container_tmp

    def _prepare_bwrap(
        bwrap: SafeCmdBuilder,
        root: Path,
        inner_cmd: str,
    ) -> list[str] | None:
        """Probe bubblewrap: return its arguments, None if unusable, or raise."""
        base_flags = _probe_bwrap_userns(bwrap, context)
        base_flags.extend(["--unshare-pid", "--unshare-ipc", "--unshare-uts"])
        proc_flags = _probe_bwrap_proc(
            bwrap,
            base_flags,
            root,
            timeout=timeout,
        )
        probe_args = [
            *base_flags,
            "--bind",
            str(root),
            "/",
            "--dev-bind",
            "/dev",
            "/dev",
            *proc_flags,
            "--tmpfs",
            str(container_tmp),
            "--chdir",
            "/",
            "/bin/sh",
            "-c",
            "true",
        ]
        try:
            outcome = run_cmd(bwrap(*probe_args), fg=True, timeout=timeout)
        except (FileNotFoundError, SystemExit, OSError):
            return None
        if fail_on_error(outcome) != 0:
            return None

        return [
            *base_flags,
            "--bind",
            str(root),
            "/",
            "--dev-bind",
            "/dev",
            "/dev",
            *proc_flags,
            "--tmpfs",
            str(container_tmp),
            "--chdir",
            "/",
            "/bin/sh",
            "-c",
            inner_cmd,
        ]

    return _prepare_bwrap


def make_prepare_proot(context: BackendContext) -> PrepareFn:
    """Build the proot preparation function for a backend context."""
    timeout = context.timeout

    def _prepare_proot(
        proot: SafeCmdBuilder,
        root: Path,
        inner_cmd: str,
    ) -> list[str] | None:
        """Probe proot and return its command arguments, or None if it is unusable."""
        probe_args = ["-R", str(root), "-0", "/bin/sh", "-c", "true"]
        try:
            outcome = run_cmd(proot(*probe_args), fg=True, timeout=timeout)
        except (FileNotFoundError, SystemExit, OSError):
            return None
        if fail_on_error(outcome) != 0:
            return None
        return ["-R", str(root), "-0", "/bin/sh", "-c", inner_cmd]

    return _prepare_proot


def make_prepare_chroot(context: BackendContext) -> PrepareFn:
    """Build the chroot preparation function for a backend context."""
    timeout = context.timeout

    def _prepare_chroot(
        chroot: SafeCmdBuilder,
        root: Path,
        inner_cmd: str,
    ) -> list[str] | None:
        """Probe chroot and return its command arguments, or None if it is unusable."""
        probe_args = [str(root), "/bin/sh", "-c", "true"]
        try:
            outcome = run_cmd(chroot(*probe_args), fg=True, timeout=timeout)
        except (FileNotFoundError, SystemExit, OSError):
            return None
        if fail_on_error(outcome) != 0:
            return None
        return [
            str(root),
            "/bin/sh",
            "-lc",
            f"export PATH=/bin:/sbin:/usr/bin:/usr/sbin; {inner_cmd}",
        ]

    return _prepare_chroot


def create_backends() -> tuple[Backend, ...]:
    """Return the supported execution backends in priority order."""
    return (
        Backend(
            name="bubblewrap",
            binary="bwrap",
            prepare_factory=make_prepare_bwrap,
        ),
        Backend(
            name="proot",
            binary="proot",
            prepare_factory=make_prepare_proot,
        ),
        Backend(
            name="chroot",
            binary="chroot",
            prepare_factory=make_prepare_chroot,
            ensure_dirs=False,
            requires_root=True,
        ),
    )
