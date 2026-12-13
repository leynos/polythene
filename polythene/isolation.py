"""Core CLI and isolation logic for Polythene."""

from __future__ import annotations

import contextlib
import os
import shlex
import sys
import tempfile
import time
import typing as typ
from collections import abc as cabc
from pathlib import Path

import cyclopts
from cuprum import install_exit_status_guard
from cyclopts import App, Parameter
from uuid6 import uuid7

from .backends import Backend, BackendContext, create_backends, ensure_runtime_paths
from .cmd_utils import command_result, fail_on_error, failure_detail
from .script_utils import ensure_directory, get_command, run_cmd

if typ.TYPE_CHECKING:
    from cuprum import SafeCmdBuilder

# -------------------- Configuration --------------------

CONTAINER_TMP = Path(tempfile.gettempdir())
BACKENDS: tuple[Backend, ...] = create_backends()
_DEFAULT_STORE_FALLBACK = Path(tempfile.gettempdir()) / "polythene"
DEFAULT_STORE = Path(
    os.environ.get("POLYTHENE_STORE", str(_DEFAULT_STORE_FALLBACK))
).resolve()
VERBOSE = bool(os.environ.get("POLYTHENE_VERBOSE"))

IS_ROOT = os.geteuid() == 0

app = App()
app.help = "polythene — Temu podman for Codex"
app.config = (cyclopts.config.Env("POLYTHENE_", command=False),)
app.end_of_options_delimiter = "--"

ImageArgument = typ.Annotated[
    str,
    Parameter(
        help="Image reference, e.g. docker.io/library/busybox:latest",
    ),
]
UuidArgument = typ.Annotated[
    str, Parameter(help="UUID of the exported filesystem (from `polythene pull`)")
]
StoreOption = typ.Annotated[
    Path,
    Parameter(
        alias=["-s", "--store"],
        env_var="POLYTHENE_STORE",
        help="Directory to store UUID rootfs trees",
    ),
]
TimeoutOption = typ.Annotated[
    int | None,
    Parameter(alias=["-t", "--timeout"], help="Timeout in seconds to allow"),
]
CommandToken = typ.Annotated[
    str,
    Parameter(
        name="CMD",
        help="Command and arguments to execute inside the rootfs",
        allow_leading_hyphen=True,
    ),
]


def _coerce_command_tokens(
    candidates: cabc.Sequence[typ.Any],
) -> list[str]:
    """Return a list of string command tokens or raise ``TypeError``."""
    tokens: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, str):
            message = (
                "Command tokens must be strings; received "
                f"{candidate!r} (type {type(candidate).__name__})"
            )
            raise TypeError(message)
        tokens.append(candidate)
    return tokens


def _normalize_command_args(cmd: tuple[CommandToken, ...]) -> list[str]:
    """Flatten ``cmd`` so public callers can keep passing list arguments."""
    if len(cmd) == 1:
        (sole,) = cmd
        if isinstance(sole, cabc.Sequence) and not isinstance(sole, str | bytes):
            return _coerce_command_tokens(sole)
    return _coerce_command_tokens(cmd)


IsolationName = typ.Literal["bubblewrap", "proot", "chroot"]
ISOLATION_NAMES: tuple[IsolationName, ...] = typ.cast(
    "tuple[IsolationName, ...]", typ.get_args(IsolationName)
)
IsolationOption = typ.Annotated[
    IsolationName | None,
    Parameter(
        alias=["-i", "--isolation"],
        env_var="POLYTHENE_ISOLATION",
        help=(
            "Preferred isolation backend. When provided, the requested backend "
            "is probed first with the remaining fallbacks tried afterwards."
        ),
    ),
]


def _error(message: str) -> None:
    """Print ``message`` to stderr without additional formatting."""
    print(message, file=sys.stderr)


def _local_image_exists(
    podman: SafeCmdBuilder,
    image: str,
    timeout: int | None,
) -> bool:
    """Report whether ``image`` is present in the active Podman store.

    Uses ``podman image exists`` so the probe never contacts a registry. The
    probe runs through the same resolved ``podman`` builder as container
    creation, so both see the caller's Podman store.

    Returns
    -------
    bool
        ``True`` when Podman reports the image as present, ``False`` when it
        reports absence.

    Raises
    ------
    SystemExit
        If the exit status is neither 0 nor 1. Status 125 means Podman could
        not read local storage, which is reported rather than read as absence
        so the failure is not mistaken for a missing image.

    """
    result = command_result(run_cmd(podman("image", "exists", image), timeout=timeout))
    if result.exit_code == 0:
        return True
    if result.exit_code == 1:
        return False
    # Captured, so both streams are text. ``require_captured()`` narrows the
    # result rather than coalescing a missing stream to ``""``, which would
    # turn a forgotten capture into an apparently empty diagnostic.
    stderr = result.require_captured().stderr
    _error(f"Failed to check for local image {image}: {stderr.strip()}")
    raise SystemExit(fail_on_error(result))


def log(msg: str) -> None:
    """Print ``msg`` to stderr with a timestamp when verbose mode is enabled."""
    if VERBOSE:
        ts = time.strftime("%H:%M:%S")
        print(f"[{ts}] {msg}", file=sys.stderr)


def store_path_for(uuid: str, store: Path) -> Path:
    """Return the absolute path for ``uuid`` under ``store``."""
    return (store / uuid).resolve()


def generate_uuid() -> str:
    """Generate a UUID for a new root filesystem."""
    return str(uuid7())


# -------------------- Image export (“pull”) --------------------


def export_rootfs(image: str, dest: Path, *, timeout: int | None = None) -> None:
    """Export a container image filesystem to dest/ via podman create+export.

    The image is pulled only when the probe reports it absent from the active
    Podman store; either way the container is created with ``--pull=never``
    against that same store, so ``exec`` stays offline afterwards.

    ``pull`` and ``rm`` report the image and container ID on stdout, so both
    run with stdout sunk to :data:`os.devnull`. That keeps the caller's stdout
    free for ``cmd_pull``'s single UUID line, which is the documented contract.
    Every other step here writes nothing to stdout and inherits the streams
    unchanged.
    """
    podman = get_command("podman")
    tar = get_command("tar")

    # Probe first: an image already in local storage is usable as-is, and
    # pulling it would make Podman treat a bare "localhost/..." reference as
    # a registry host and fail when no registry is listening there.
    if _local_image_exists(podman, image, timeout):
        _error(f"Using local image {image}")
    else:
        log(f"Pulling {image} …")
        pulled = run_cmd(
            podman("pull", image),
            fg=True,
            timeout=timeout,
            stdout=os.devnull,
        )
        if fail_on_error(pulled):
            _error(f"Failed to pull image {image}: {failure_detail(pulled)}")
            raise SystemExit(fail_on_error(pulled))

    ensure_directory(dest, exist_ok=False)

    # Create a stopped container, then export its rootfs
    created = command_result(
        run_cmd(podman("create", "--pull=never", image, "true"), timeout=timeout)
    )
    if not created.ok:
        _error(f"Failed to create container from {image}: {failure_detail(created)}")
        raise SystemExit(fail_on_error(created))
    cid = created.require_captured().stdout.strip()
    try:
        log(f"Exporting rootfs of {cid} → {dest}")
        # Cuprum streams a pipeline stage-by-stage without buffering the whole
        # archive, so `podman export` never has to fit in memory.
        exported = run_cmd(
            podman("export", cid) | tar("-C", str(dest), "-x"),
            fg=True,
            timeout=timeout,
        )
        if fail_on_error(exported):
            _error(f"Failed to export rootfs of {cid}: {failure_detail(exported)}")
            raise SystemExit(fail_on_error(exported))
    finally:
        # Removing the container is housekeeping; the export's outcome is the
        # one the caller needs to see, so a failed `rm` must not mask it. A
        # non-zero status is data and is only reported, but `run_cmd` can also
        # raise — a timeout or an unresolvable binary — while the export's
        # `SystemExit` is still in flight, and that exception would replace it.
        try:
            removed = run_cmd(
                podman("rm", cid),
                fg=True,
                timeout=timeout,
                stdout=os.devnull,
            )
        except OSError as exc:
            _error(f"Failed to remove container {cid}: {exc}")
        else:
            if fail_on_error(removed):
                _error(f"Failed to remove container {cid}: {failure_detail(removed)}")

    # Metadata (best-effort, does not affect functionality)
    meta = dest / ".polythene-meta"
    with contextlib.suppress(Exception):
        timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        meta.write_text(
            f"image={image}\ncreated={timestamp}\n",
            encoding="utf-8",
        )


# -------------------- CLI commands --------------------


@app.command(name="pull")
def cmd_pull(
    image: ImageArgument,
    *,
    store: StoreOption = DEFAULT_STORE,
    timeout: TimeoutOption = None,
) -> None:
    """Pull IMAGE, export it into STORE/UUID, and print the UUID."""
    ensure_directory(store)
    uid = generate_uuid()
    root = store_path_for(uid, store)
    try:
        export_rootfs(image, root, timeout=timeout)
    except FileExistsError:
        # Incredibly unlikely with v7; regenerate once
        uid = generate_uuid()
        root = store_path_for(uid, store)
        export_rootfs(image, root, timeout=timeout)

    # Ensure minimal dirs for later exec
    ensure_runtime_paths(root)

    print(uid)


@app.command(name="exec")
def cmd_exec(
    uuid: UuidArgument,
    *cmd: CommandToken,
    store: StoreOption = DEFAULT_STORE,
    timeout: TimeoutOption = None,
    isolation: IsolationOption = None,
) -> None:
    """Run ``CMD`` inside the UUID's rootfs with configurable backend priority."""
    if not cmd:
        _error("No command provided")
        raise SystemExit(2)

    root = store_path_for(uuid, store)
    if not root.is_dir():
        _error(f"No such UUID rootfs: {uuid} ({root})")
        raise SystemExit(1)

    tokens = _normalize_command_args(cmd)
    inner_cmd = " ".join(shlex.quote(x) for x in tokens)

    selected_backends = BACKENDS
    if isolation is not None:
        backends_by_name = {backend.name: backend for backend in BACKENDS}
        try:
            preferred = backends_by_name[isolation]
        except KeyError:
            _error(f"Unsupported isolation backend requested: {isolation}")
            raise SystemExit(2) from None
        remaining = [backend for backend in BACKENDS if backend is not preferred]
        selected_backends = (preferred, *remaining)

    def _next_available_backend(start: int) -> Backend | None:
        """Return the first backend from the index whose root need is met, or None."""
        for candidate in selected_backends[start:]:
            if candidate.requires_root and not IS_ROOT:
                continue
            return candidate
        return None

    current_isolation = isolation

    context = BackendContext(
        logger=log,
        timeout=timeout,
        container_tmp=CONTAINER_TMP,
    )

    for index, backend in enumerate(selected_backends):
        if backend.requires_root and not IS_ROOT:
            continue
        outcome = backend.run(
            root,
            inner_cmd,
            context=context,
        )
        if outcome is None:
            next_backend = _next_available_backend(index + 1)
            if next_backend is not None:
                source = current_isolation or backend.name
                log(f"{source} unavailable: falling back to {next_backend.name}")
                current_isolation = next_backend.name
            else:
                log(f"{backend.name} unavailable and no further backends remain")
            continue

        name, rc = outcome
        current_isolation = name
        if rc is not None:
            if rc == 0:
                return
            raise SystemExit(rc)

    _error("All isolation modes unavailable (bwrap/proot/chroot).")
    raise SystemExit(126)


def main(argv: typ.Sequence[str] | None = None) -> None:
    """Invoke the Cyclopts CLI entry point.

    The exit-status guard is armed before the app writes anything. CPython
    flushes the standard streams after every ``atexit`` callback, so a reader
    that has gone away — ``polythene ... | head -0`` — would otherwise replace
    our status with ``120``. Cuprum's guard redirects only the stream whose
    flush finds ``BrokenPipeError``, so a diagnostic still reaches a live
    reader intact.
    """
    install_exit_status_guard()
    if argv is None:
        argv = sys.argv[1:]
    app(list(argv))


__all__ = (
    "BACKENDS",
    "CONTAINER_TMP",
    "DEFAULT_STORE",
    "ISOLATION_NAMES",
    "IS_ROOT",
    "VERBOSE",
    "IsolationName",
    "app",
    "cmd_exec",
    "cmd_pull",
    "export_rootfs",
    "generate_uuid",
    "log",
    "main",
    "store_path_for",
)
