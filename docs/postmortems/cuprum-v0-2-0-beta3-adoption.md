# Postmortem: adopting Cuprum v0.2.0-beta3

This document records what happened when Polythene moved its process-execution
abstraction from Cuprum `0.2.0b2` to `0.2.0b3`, and evaluates the library as a
downstream adopter. It is evidence-led: measurements, test results and quoted
behaviour, with hypotheses labelled as such. It is not a review of whether
Cuprum was the right choice — that decision stands (ADR 003) — but of how the
beta3 upgrade went and what a real application ran into.

- Issue: [#213](https://github.com/leynos/polythene/issues/213)
- Upstream release:
  [v0.2.0-beta3](https://github.com/leynos/cuprum/releases/tag/v0.2.0-beta3),
  commit `2d1b6e25303c8357caf5e7d1d271c7e9641fbcc1`.
- Vendored guides: [users' guide](../cuprum-users-guide.md),
  [migration guide](../cuprum-v0-2-0-migration-guide.md).

## Scope and method

Polythene is a two-command CLI that pulls Podman images into UUID-named root
filesystems and runs commands inside them. Every external process — the
`podman` and `tar` calls of a pull, and the `bwrap`/`proot`/`chroot` probes and
final exec of a run — goes through one module, `polythene/cmd_utils.py`, so the
adoption surface is small and fully known. The migration guide's
[Table 2](../cuprum-v0-2-0-migration-guide.md#upgrading-from-020-beta2) was
worked through first, row by row, then each execution site was classified. The
upgrade itself needed no behavioural change to make the suite pass; the work
was in taking up the new capabilities and removing private-API dependencies.

The two backends matter for every measurement below. Cuprum ships an optional
Rust extension for pipeline pumping and falls back to a pure-Python pump. The
repository's development venv runs CPython 3.15 free-threading, which has
**no** Cuprum Rust wheel, so it uses the Python pump; the CI interpreter (3.13)
and a standard 3.13 venv use the Rust pump. Both were exercised.

## Documentation

The vendored guides were sufficient to complete the upgrade.

- **Discoverability was good.** The migration guide opens with an
  upgrade checklist whose rows are classified by obligation, and the beta2
  section is a contiguous, ordered read. Every change Polythene actually had to
  make was a row on that checklist or a documented new feature.
- **The most useful examples** were the ones that *ran*: the guide states that
  every Python example is executed by Cuprum's own test suite, and that was
  visible in the examples' precision. The `CapturedResult` material
  ([Captured results and type checkers](../cuprum-users-guide.md#captured-results-and-type-checkers))
  and the
  [pipeline early-close](../cuprum-users-guide.md#when-a-stage-stops-reading-early)
  section were the two that changed decisions.
- **The upstream source was consulted twice**, both times for behaviour the
  prose stated but whose boundary was easy to misread: the exact type returned
  by a captured run under explicit options (confirmed in
  `cuprum/sh/results.py`), and the pump-specific producer release (confirmed in
  `cuprum/_streams_pump.py` and the guide's own "the release is a property of
  the pure-Python pump" note). In each case the guide was correct; reading the
  source confirmed rather than corrected it.
- **One ambiguity cost real time.** The users' guide's
  [Choosing a stream backend](../cuprum-users-guide.md#choosing-a-stream-backend)
  says the backend is "resolved once and cached". It does not say plainly that
  a test process therefore cannot switch it after `import cuprum`, nor that
  `cuprum._testing.set_rust_availability_for_testing` exists but is private.
  The documented path is `CUPRUM_STREAM_BACKEND` in a fresh child; that is what
  Polythene's tests now do, but a downstream author reaching for `monkeypatch`
  will not find the answer in the guide.

Documentation changes that would reduce friction for the next adopter are in the
[upstream recommendations](#upstream-recommendations).

## Performance

Methodology: the beta2 baseline is a detached worktree of this repository at
`main`'s `8766639`; the beta3 checkout is this branch. Both were installed with
`uv sync --group dev` and run on the same host (6-core-class allocation, 125 GB
RAM, 94 GB in use at the time, shared compiler-admission pool). Unless noted,
both use the pure-Python pump on 3.15 free-threading. **The raw per-run values,
exact commands and host settings are recorded in
[the measurements appendices](../execplans/cuprum-v0-2-0-beta3-measurements.md);
the summary here does not replace them.**

The host was too loaded for a stable wall-clock comparison. Repeated batches of
the same measurement gave opposite signs, and one `import cuprum` sample
reached 14.7 s. The honest finding is therefore narrow: **one number is
reproducible, the module count; the rest are within this host's noise floor.**
Each table row says which it is.

### Import and startup

| Workload                            | beta2  | beta3  | Confidence                  |
| ----------------------------------- | ------ | ------ | --------------------------- |
| Modules imported by `import cuprum` | 159    | 221    | exact, reproducible         |
| `import cuprum`, min of 20          | 163 ms | 211 ms | **not** reproducible        |
| `polythene --help`, hyperfine mean  | 236 ms | 284 ms | one batch; host noise large |

Beta3 makes 62 more `cuprum.*` modules reachable from `import cuprum` (the
byte-stream, capture-policy, detached-launch and process-handle families among
them). That is a fact about the package. Whether it costs wall time on an idle
host is not established here: the timing direction flipped between batches
(beta3 both slower and faster than beta2). It is filed upstream as a
performance question to confirm on an idle host
([leynos/cuprum#823](https://github.com/leynos/cuprum/issues/823)), not as a
demonstrated regression.

### Representative workloads

| Workload                                        | beta2   | beta3   | Reading                    |
| ----------------------------------------------- | ------- | ------- | -------------------------- |
| `polythene pull` python:3.12-slim, median of 7  | 4.52 s  | 4.78 s  | within noise               |
| `polythene exec … true`, median of 20           | 0.556 s | 0.578 s | within noise               |
| 8 MiB, 3-stage pipeline, Python pump, min of 10 | 0.118 s | 0.112 s | within noise               |
| 8 MiB, 3-stage pipeline, Rust pump, min of 3    | 0.169 s | 0.257 s | **not** reproducible       |
| Parent peak RSS, single command                 | 35.3 MB | 39.0 MB | one sample; larger modules |
| Parent peak RSS, 64 MiB pipeline                | 37.8 MB | 41.2 MB | one sample                 |
| Full test suite                                 | 36.7 s  | 40.8 s  | noisy                      |

- **Demonstrated:** the module-count increase. Nothing else rises above the
  host's variance, in either direction.
- **Not demonstrated:** any wall-time or memory regression. The Rust-pump
  pipeline ratio went both ways across repetitions; the parent-RSS figures are
  single samples; the suite difference is five added tests plus noise.
- **Unmeasured here:** everything on an idle host; Windows; macOS; a host with
  the Rust wheel under a different CPython; sustained memory on a multi-GB
  export; concurrent `exec` runs.

The pull path is dominated by Podman and the filesystem; `polythene exec` by
the bubblewrap probes and the final foreground run. Neither beta changes that
code, so neither should move those workloads, and within noise they do not.

## API flexibility

Cuprum expressed every requirement Polythene has without a workaround:

- **Curated execution.** `ProgramCatalogue` and `program(name)` give the
  "which executables may run" answer at build time, which is the whole reason
  for the dependency (ADR 003).
- **Result-as-data.** A non-zero exit is a `CommandResult` field, not an
  exception, so `fail_on_error` and `failure_detail` translate once.
- **Foreground vs captured.** `StdioTarget.inherit()` and
  `RunOutputOptions(capture=True)` cover both shapes; a foreground run keeps
  the caller's stdin.
- **Pipelines.** `podman export | tar` is a first-class `Pipeline`; the archive
  streams without buffering, and per-stage results are available.
- **Captured types.** `require_captured()` gives checked narrowing where a
  capture is required without forcing an `or ""`.
- **Process-exit correctness.** `install_exit_status_guard()` addresses a real
  defect (CPython's `120`) that a CLI cannot otherwise fix.

Nothing had to be reimplemented downstream, and no private API remains. The
testable seams — `Backend.prepare_factory` and the `SandboxRunner` protocol —
compose naturally: `run_cmd` is the single adapter and the seams are unchanged.

One requirement **could not** be expressed portably: the pipeline producer
release is pump-specific (see below), so "a producer is released when its
consumer exits" is a pure-Python-pump property that the Rust pump does not
provide. Polythene avoids a hang only when the caller supplies `--timeout`:
`export_rootfs` forwards the value, but `polythene pull` defaults it to `None`,
so an unpinned export on the Rust pump can wait indefinitely. This is an
upstream blocker for any application that relies on early-close completion
without a deadline, and it is a real gap in Polythene too, not merely a
theoretical one.

Proposed extensions are **not** warranted for Polythene specifically — the
library already covers the surface. The one thing that would help generic
applications is a documented, uniform producer-release guarantee across both
pumps, which is a correctness fix rather than an overfit feature.

## API ergonomics

- **Naming and defaults** are consistent and mostly self-explanatory.
  `RunOutputOptions` grouping capture and echo is a clear improvement over the
  old keyword arguments, and `StdioTarget.inherit()` reads as what it does.
- **The sharpest edge is the default stream behaviour.** With `capture` and
  `echo` both off, an unset stream is a pipe nobody reads, so output is
  *discarded*, not inherited. This is documented and Polythene handles it, but
  it is the one thing a `subprocess` user will get wrong first; the guide
  states it plainly and the developers' guide repeats it.
- **`CapturedResult` vs `CommandResult` cost a little care.** The static type
  of a run with explicit options is `CommandResult` even when capture is on, so
  `.stdout` is `str | None` and a naive `or ""` reappears. `require_captured()`
  is the right tool and is documented, but the distinction only becomes obvious
  after a first read.
- **Testing is compatible with CmdMox**, which is independent of Cuprum's
  internals. Polythene now drives its real `podman export | tar` pipeline
  through CmdMox shims in one module and through typed recording doubles in
  another, which is the non-circular verification the issue asked for: a Cuprum
  behaviour the doubles assume fails under CmdMox if it is wrong.
- **No unnecessary boilerplate** was introduced. The migration *removed* a
  private-API dependency (`_POST_CLOSE_DRAIN_TIMEOUT_S`) and a private testing
  hook (`_RUST_AVAILABILITY_FOR_TESTING`), replacing both with documented
  behaviour.

Representative before and after, for the captured-stream read:

```python
# beta2
stderr = outcome.stderr or ""
cid = (created.stdout or "").strip()
```

```python
# beta3
stderr = result.require_captured().stderr        # raises if not captured
cid = created.require_captured().stdout.strip()
```

## Engineering outcomes

- **Production code:** roughly net-neutral in line count. The catalogue
  construction lost a wrapper (`ProgramCatalogue(projects=(…,))` →
  `from_project(…)`), two `or ""` coalescences became `require_captured()`
  calls, and `main` gained a one-line guard and its docstring. No new
  abstraction, no compatibility layer.
- **Test code:** one module added (`test_export_rootfs_cmdmox.py`, ~140 lines)
  and one added for the guard (`test_exit_status_guard.py`, ~90 lines); the
  private-API tests were rewritten rather than extended. Net test lines grew,
  which is the intended outcome — the evaluation is part of the deliverable.
- **Dependencies:** one dev-only dependency added, `cmd-mox`, for the
  independent verification route. No runtime dependency added or removed.
- **Duplicated mechanisms eliminated:** the private constant and the private
  backend hook are gone; the documented `CUPRUM_STREAM_BACKEND` control
  replaced the latter.
- **Migration effort:** low for the code (the suite passed on beta3 before any
  edit) and moderate for the evaluation and the test rework. The single
  significant difficulty was discovering that the producer release is
  pump-specific, which required running both pumps on two interpreters to see.
- **Retained technical debt:** `tests/support/podman.py` and
  `test_export_rootfs_cmdmox.py` now overlap in what they cover (argv shape vs
  real execution). That is deliberate — one asserts the exact command, the
  other asserts the pipeline behaviour — but it is maintenance to keep both in
  step. The three raw `subprocess` test sites remain, with reasons.

## Upstream recommendations

Each finding gives the observed problem, its evidence, the affected boundary, a
minimal shape, impact and priority, and a proposed direction. Each links to a
Cuprum issue; the existing issue list was searched before filing, and the three
issues below were raised from this adoption.

### 1. Make the pipeline producer release uniform across pumps

- **Observed:** the producer release is a pure-Python-pump property. Under
  `CUPRUM_STREAM_BACKEND=rust`, a producer that keeps writing after its
  consumer exits is not released; the pipeline runs to its own `timeout=`.
- **Evidence:**
  `test_pipeline_releases_an_unbounded_producer_on_the_python_pump` asserts the
  release (status 42 in ~0.3 s);
  `test_the_rust_pump_does_not_release_the_producer` asserts the timeout
  (status 55) under the Rust pump on 3.13. The users' guide's
  [When a stage stops reading early](../cuprum-users-guide.md#when-a-stage-stops-reading-early)
  says the same.
- **Boundary:** the native Rust pump transfer loop
  (`cuprum/_pipeline_streams.py`, `_pipeline_stream_native_drain.py`) has no
  bounded post-close window to expire.
- **Minimal shape:** a two-stage pipeline whose first stage writes without
  limit after the second exits; run it twice, once per backend, with no
  `timeout`. The Python pump settles; the Rust pump does not.
- **Impact:** an application that relies on early-close completion without a
  deadline hangs on the Rust pump. Polythene avoids that only when the caller
  supplies `--timeout`; `polythene pull` passes `None` by default, so an
  unpinned export can wait indefinitely under Rust. Priority: **high**, as a
  correctness gap rather than a feature.
- **Direction:** give the native hop the same bounded close-then-release the
  Python pump has, or document the divergence at the top of the pipeline
  section and in `Pipeline.run`. A uniform guarantee is preferable; a
  documented divergence plus a required timeout would at least prevent silent
  hangs. Issue:
  [leynos/cuprum#822](https://github.com/leynos/cuprum/issues/822).

### 2. Reduce eager import cost, or document it

- **Observed:** `import cuprum` grew from 159 to 221 modules and ~163 ms to
  ~211 ms on the same interpreter.
- **Evidence:** `sys.modules` diff and a min-of-20 import benchmark; the
  extra modules are the byte-stream, capture-policy, detached-launch and
  process-handle families.
- **Boundary:** `cuprum/__init__.py` imports the full public surface eagerly,
  including modules a simple `run_sync` never touches.
- **Impact:** a fixed cost on every CLI start and every test collection;
  invisible against a multi-second command, material for a one-shot script.
  Priority: **medium**, a performance investigation rather than a defect.
- **Direction:** confirm the cost with a dedicated benchmark (this host was
  loaded), then consider lazy re-exports (`__getattr__` on the package) for the
  families a basic run does not need. Issue:
  [leynos/cuprum#823](https://github.com/leynos/cuprum/issues/823), a
  performance investigation rather than a feature request.

### 3. Document how to pin the stream backend in tests

- **Observed:** the guide says the backend is cached per process but not how a
  test should force one; the only in-process switch is the private
  `cuprum._testing`.
- **Evidence:** this repository's tests had to spawn a child with
  `CUPRUM_STREAM_BACKEND` set to exercise the Python pump deterministically.
- **Boundary:**
  [Choosing a stream backend](../cuprum-users-guide.md#choosing-a-stream-backend).
- **Impact:** a downstream author writing backend-specific tests will reach for
  `monkeypatch` on private state or, worse, assume one backend. Priority:
  **low**, a documentation gap.
- **Direction:** add a short "Testing a specific backend" note naming the
  environment variable and the fresh-process requirement, and state whether an
  in-process reset is supported and public. Issue:
  [leynos/cuprum#824](https://github.com/leynos/cuprum/issues/824).

### 4. Say plainly that `CapturedResult` does not equal `CommandResult`

- **Observed:** the "Captured results and type checkers" subsection explains
  the distinction well, but the equality caveat is one sentence and easy to
  miss; a test double that builds a `CommandResult` will not match a real
  captured run under `==`.
- **Evidence:** Polythene's recording doubles and CmdMox shims must return the
  type the real path returns; an equality assertion across the two types fails.
- **Boundary:**
  [Captured results and type checkers](../cuprum-users-guide.md#captured-results-and-type-checkers)
  and ADR-026.
- **Impact:** low but sharp; it surfaces as a confusing test failure. Priority:
  **low**, documentation.
- **Direction:** a one-line admonition near the type table. Issue:
  [leynos/cuprum#824](https://github.com/leynos/cuprum/issues/824), filed with
  the previous item.

No existing Cuprum issue covered these; the search preceded any filing.
[#552](https://github.com/leynos/cuprum/issues/552) is the Python-pump fix and
does not cover the Rust gap. The three filed items are defects and gaps in
beta3, not requests to expand its scope.

## What went well

- The upgrade was not a breaking change for Polythene: the suite passed on
  beta3 before any code edit.
- The migration guide's obligation-classified checklist made the work bounded
  and reviewable.
- The two capabilities Polythene most needed from beta3 — checked capture
  narrowing and the exit-status guard — addressed real defects the beta2
  adoption had left in place.
- CmdMox and Cuprum composed cleanly for independent verification.

## What to watch

- The producer release gap is the one finding that could bite a different
  adopter; Polythene's timeout masks it, which is exactly the kind of masking a
  postmortem should surface rather than hide.
- The Rust-pump pipeline performance is unmeasured on an idle host; a future
  evaluation should not rely on this document's noisy ratio.
