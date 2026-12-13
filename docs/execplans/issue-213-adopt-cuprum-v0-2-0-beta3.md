# Adopt Cuprum v0.2.0-beta3 (issue #213)

This ExecPlan is a living document. Update it as work proceeds; do not leave it
until the end. It is self-contained: a reader with only this file and the
repository should be able to continue the work.

## Purpose and big picture

Polythene already runs every production command through Cuprum, pinned to
`0.2.0b2` (ADR 003). Issue #213 upgrades the pin across the beta2 → beta3
boundary, adopts the capabilities beta3 makes available, and produces the
evaluation and postmortem the original adoption did not include.

Success means:

- the pin is `0.2.0b3` in `pyproject.toml`, `uv.lock`, and the two PEP 723
  examples in `docs/scripting-standards.md`, held by the pin contract tests;
- both upstream guides are vendored verbatim from the release tag commit,
  with provenance, and are reproducible;
- every execution site is inventoried and classified (migrated, adapted,
  retained, or blocked), with retained sites justified;
- existing behavioural invariants still hold, verified by the repository's own
  gates;
- representative performance numbers are recorded with limitations disclosed;
- `docs/postmortems/cuprum-v0-2-0-beta3-adoption.md` records the evidence-led
  evaluation, with upstream findings linked to Cuprum issues.

## Constraints

- Use public, documented Cuprum APIs. No private-API dependency, no
  downstream reimplementation of upstream functionality.
- Preserve the application-domain boundaries: `Backend.prepare_factory` and the
  `SandboxRunner` protocol remain the seams.
- Scope exclusions: `scripts/release_*.py` (standard-library only by ADR 002),
  `PolytheneSession` (builds an argv, delegates to an injected runner), and
  platforms other than Linux.
- Pin the published distribution; do not substitute a checkout.

## Verified prerequisites

- PyPI publishes `cuprum 0.2.0b3` (2026-12-13). sdist sha256
  `6fd58a9d70ec2c946d10a402fa9ff525056e503a908dbcb7cb4e2ec9cae28241`, matching
  the release asset.
- `git ls-remote` and the local checkout both resolve `v0.2.0-beta3` to
  `2d1b6e25303c8357caf5e7d1d271c7e9641fbcc1` (commit message "Prepare the
  0.2.0-beta3 release (#814)").
- The published sdist contains the same `cuprum` package tree as the tag; the
  documented guides used for vendoring were exported from the tag commit.

## Verified baseline (main @ 8766639)

- `uv run pytest`: 315 passed in 2 m 53 s (dev venv, Python 3.15.2
  free-threading).
- Host: podman 5.8.2 (rootless, overlay), bubblewrap 0.10.0, chroot, tar
  available; **proot is not installed**, so proot paths can only be exercised
  through doubles.

## Execution-site inventory and classification

| Site                              | Requirement                                                        | Classification                                                                            |
| --------------------------------- | ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------- |
| `cmd_utils.run_cmd`               | one echo + run entry point, foreground/captured/pipeline, timeouts | migrated (already Cuprum) — **adapted** for beta3 `CapturedResult` and post-exit timeouts |
| `cmd_utils.program`               | curated allowlist, build-time rejection                            | retained; switch to `ProgramCatalogue.from_project`                                       |
| `script_utils.get_command`        | 127 on missing binary via `shutil.which`                           | retained (documented contract)                                                            |
| `backends.Backend.run` and probes | foreground exec, captured probe, timeouts                          | retained; no beta3 change required                                                        |
| `isolation.export_rootfs`         | `podman export \| tar` streaming pipeline, stdout sinking          | retained; verify beta3 early-close and timeout semantics                                  |
| `tests/support/process.py`        | real child processes for CLI/entry-point tests                     | retained (real-process evidence)                                                          |
| three `subprocess` test sites     | fixed argv, no shell, testing external gate scripts                | intentionally retained (`noqa` with reasons)                                              |
| `scripts/release_*.py`            | stdlib-only by ADR 002                                             | intentionally retained                                                                    |
| `PolytheneSession`                | argv builder + injected runner                                     | intentionally retained                                                                    |

## Beta3 changes that bear on this code

1. **Captured results are `CapturedResult`** — `stdout`/`stderr` are always
   `str` on a captured single command. `result.stderr or ""` should become
   `result.require_captured().stderr` where the value is trusted to be present,
   so a forgotten capture raises rather than reading as empty.
2. **Configured timeouts include post-exit work** — a `timeout=` now bounds
   `rm`, the export pipeline drain, and probe cleanup. Behaviour preserved;
   document it.
3. **An early-closing pipeline stage releases its producer** — the
   `podman export | tar` pipeline can now settle with the producer as the
   failing stage where beta2 would hang. This is an improvement; verify and
   document.
4. **Scope managers derive policy on entry** — no current effect (we use the
   default context), but the postmortem should note it.
5. **`ProgramCatalogue.from_project`** — simplifies the catalogue construction.

## Milestones

1. Vendor the guides from the tag (done).
2. Pin `0.2.0b3` and relock (done).
3. Add the exit-status guard at the CLI entry point; verify `--help` and
   diagnostics keep their status through a closed pipe.
4. Adapt `run_cmd`/`failure_detail`/`export_rootfs` to `require_captured()`.
5. Replace the private-API test dependency (`_POST_CLOSE_DRAIN_TIMEOUT_S`,
   `_RUST_AVAILABILITY_FOR_TESTING`) with documented behaviour and the public
   testing hook.
6. Add CmdMox-based unit tests for the execution sites; keep real-process
   tests.
7. Update ADR 003, the developers' guide, the scripting standards, and add a
   contents index.
8. Benchmark representative workloads before and after.
9. Write the postmortem and raise/link upstream issues.

## Progress log

- Vendored both guides from `2d1b6e2`; reproducibility confirmed (identical
  sha256 on a second run into a scratch directory). Committed `e2d4ed4`.
- Pinned `0.2.0b3`; `uv.lock` resolves it. Committed `c313f77`.
- Baseline test suite green on beta3 without code edits (315 passed, ~29 s
  warm), confirming the upgrade is not a hard break.
- Measured the exit-status defect: `polythene --help` with a closed stdout
  reports 1, but a diagnostic path with a closed stderr reports **120**; the
  documented `polythene pull | head -0` idiom is unaffected because the UUID
  write succeeds into the pipe buffer. The guard is still worth adopting for
  the diagnostic paths.

## Progress log (continued)

- Added `install_exit_status_guard()` to `main`. Verified with real pipes that
  a closed stderr on a diagnostic path now reports the requested status (1)
  rather than CPython's flush-failure 120, for both `bogus` and a missing UUID.
- Switched `POLYTHENE_CATALOGUE` to `ProgramCatalogue.from_project`, and the
  two captured-stream reads in `isolation.py` to `require_captured()`.
- Replaced the `_POST_CLOSE_DRAIN_TIMEOUT_S` private-API dependency with a
  black-box test of beta3's documented producer release.
- Replaced the private `_backend` monkeypatching with the documented
  `CUPRUM_STREAM_BACKEND` control, run in a child interpreter.
- Added `tests/test_export_rootfs_cmdmox.py` (real pipeline through CmdMox
  shims) and `tests/test_exit_status_guard.py` (real pipe descriptors).
- Added `cmd-mox` to the dev dependency group and wired its plugin in
  `tests/conftest.py`.
- Gates green: check-fmt, lint (including interrogate), typecheck, test
  (321 passed, 1 skipped on the 3.15t/pure-Python pump; 322 passed on the
  3.13/Rust pump), markdownlint, spelling, nixie, yamllint, actionlint.

## Lessons

- The dev venv runs CPython 3.15.2 free-threading, which has no Cuprum Rust
  wheel, so the pipeline uses the pure-Python pump there. CI uses 3.13, which
  has the Rust wheel. Rebuilding the venv with
  `uv venv --clear --python .venv/bin/python` silently reuses 3.13;
  `rm -rf .venv && uv sync` restores the default 3.15t. This mattered: the
  producer-release behaviour differs between pumps.
- **The producer release is a pure-Python-pump property.** Under
  `CUPRUM_STREAM_BACKEND=rust`, a producer that writes without limit is *not*
  released once its consumer exits; the pipeline runs until its own `timeout=`.
  The users' guide says so ("a successful native Rust hand-off … has no bounded
  post-close window to expire"), but it is easy to assume the release applies
  everywhere. `export_rootfs` forwards a timeout, but `polythene pull` defaults
  it to `None`, so an export is protected only when the caller supplies
  `--timeout`; without one it can hang on the Rust pump. This is the headline
  upstream finding.
- `CapturedResult` is what a captured single command returns; `.stdout` and
  `.stderr` are always `str`, so `result.stderr or ""` is now a smell. Use
  `require_captured()` where the stream must have been captured, and read the
  optional field directly where a foreground run legitimately has none.
- A guard is needed in *any* child that writes to a possibly-closed pipe, not
  just the CLI: a pipeline producer that writes a traceback to a broken stderr
  exits 120 without it. The guard belongs at every entry point that owns its
  exit status.
- A stale `/tmp/pyproject.toml` from another session makes pytest's rootdir
  search reach `/tmp` and attempt to load a `descriptor_guard` plugin. Keep
  scratch prototypes out of `/tmp` (use `/var/tmp`).
- CmdMox registers one double per program name: a second `mock("podman")`
  replaces the first, and a double's expectation is a single one. Several
  invocations of one program are expressed with a spy (or stub) whose `runs`
  handler branches on `invocation.args`, not with several mocks.
- First-run CmdMox hangs were all one bug in the prototype: `Invocation` has
  `args`, not `argv`. Once corrected it settles in about a second.

## Measurements (beta2 → beta3)

Both checkouts run the same Python 3.15.2 free-threading interpreter with no
Cuprum Rust wheel, so the pipeline uses the pure-Python pump in both. The beta2
baseline is a detached worktree at `8766639`. The host is heavily loaded (94 GB
of 125 GB RAM in use, shared compiler pool), so **wall times vary by several
times between runs** and only the qualitative shape is trustworthy. The raw
per-run values, the exact commands, and the host settings are recorded in
[cuprum-v0-2-0-beta3-measurements.md](cuprum-v0-2-0-beta3-measurements.md); the
table below summarizes it and does not replace it.

| Workload                                            | beta2   | beta3   | Confidence                     |
| --------------------------------------------------- | ------- | ------- | ------------------------------ |
| Modules imported by `import cuprum`                 | 159     | 221     | exact, reproducible            |
| `import cuprum` (min of 20)                         | 163 ms  | 211 ms  | **not** reproducible; see note |
| `polythene pull` python:3.12-slim (median of 5)     | 3.96 s  | 3.89 s  | within noise                   |
| `polythene exec … true` (median of 15)              | 0.552 s | 0.668 s | within noise                   |
| 8 MiB, 3-stage pipeline (min of 10, Python pump)    | 0.118 s | 0.112 s | within noise                   |
| 8 MiB, 3-stage pipeline (min of 3, Rust pump, 3.13) | 0.169 s | 0.257 s | **not** reproducible           |
| parent peak RSS, single command                     | 35.3 MB | 39.0 MB | single sample                  |
| parent peak RSS, 64 MiB pipeline                    | 37.8 MB | 41.2 MB | single sample                  |
| full test suite                                     | 36.7 s  | 40.8 s  | noisy                          |

Interpretation, carried into the postmortem:

- **The only reproducible number is the module count**: 159 → 221 modules
  reachable from `import cuprum`. The wall-time version of the same measurement
  is not stable on this host: repeated batches gave beta3 as both slower (0.21
  s vs 0.16 s) and faster (0.17 s vs 0.30 s) than beta2, and one sample reached
  14.7 s. The regression, if any, is below the noise floor here and is filed
  upstream ([leynos/cuprum#823](https://github.com/leynos/cuprum/issues/823))
  as something to confirm on an idle host, not as a proven cost.
- The Rust-pump pipeline ratio was likewise noisy in both directions across
  repetitions; it is not a demonstrated regression.
- Memory differences (+3.7 MB) are a single sample each and consistent with the
  larger module set; they are not a measured distribution.
- **`polythene pull` and `polythene exec` are unchanged within noise.** Their
  cost is dominated by Podman, the filesystem, and the bubblewrap probes, none
  of which beta3 touches.
- No regression was concealed behind these aggregates: the honest summary is
  that this host cannot resolve a performance difference of tens of
  milliseconds, and the deliverable is the method and the raw record, not a
  verdict.

## Completion status

1. Postmortem written:
   [cuprum-v0-2-0-beta3-adoption.md](../postmortems/cuprum-v0-2-0-beta3-adoption.md).
2. ADR 003 amended; developers' guide, scripting standards and `AGENTS.md`
   updated; `docs/contents.md` added.
3. Raw measurements published:
   [cuprum-v0-2-0-beta3-measurements.md](cuprum-v0-2-0-beta3-measurements.md).
4. Upstream issues raised from the postmortem and linked:
   [#822](https://github.com/leynos/cuprum/issues/822) (producer release is
   Rust-pump-specific), [#823](https://github.com/leynos/cuprum/issues/823)
   (import-time module growth),
   [#824](https://github.com/leynos/cuprum/issues/824) (backend pinning in
   tests, `CapturedResult` equality, and a `stdout=None` migration-table
   correction).
5. Three CodeRabbit passes run and their findings addressed; the vendored-guide
   row is reported upstream rather than hand-edited.

Remaining before merge: the CodeRabbit rate limit clears, one more review pass,
then merge.
