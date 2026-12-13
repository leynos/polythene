# Raw measurements: Cuprum beta2 → beta3

This is the raw record behind the summary in
[the adoption plan](issue-213-adopt-cuprum-v0-2-0-beta3.md#measurements-beta2--beta3)
and
[the postmortem](../postmortems/cuprum-v0-2-0-beta3-adoption.md#performance).
It exists so a reader can recompute the medians and judge the variance the
summary warns about.

## Environment

- Host: 6-core-class allocation, 125 GB RAM, 94 GB in use during measurement;
  shared compiler-admission pool, so the host was busy throughout.
- beta2 checkout: a detached Git worktree of this repository at
  `8766639` (`main`).
- beta3 checkout: this branch at the commit that added this file.
- Both checkouts: `uv sync --group dev` into their own `.venv`, on CPython
  **3.15.2 free-threading**, which has **no** Cuprum Rust wheel. The pipeline
  pump is therefore pure Python unless a run sets `CUPRUM_STREAM_BACKEND`.
- The separate beta2/beta3 package comparison uses throwaway Python **3.13**
  venvs (`uv venv --python 3.13`; `uv pip install cuprum==0.2.0b2` /
  `cuprum==0.2.0b3`), which **do** have the Rust wheel.

Numbers are wall-clock seconds unless stated. Each command below is the exact
one run; `$CO` stands for a checkout root.

## Module count (`import cuprum`)

```shell
for CO in /var/tmp/poly-base "$PWD"; do
  "$CO/.venv/bin/python" -c \
    "import sys,cuprum; print(len([m for m in sys.modules if m.startswith('cuprum')]))"
done
```

Output: `159` (beta2), `221` (beta3). Reproducible.

## Import wall time (not reproducible)

```shell
python -c "import time;t=time.monotonic();import cuprum;print('%.6f'%(time.monotonic()-t))"
```

Twenty runs per checkout per batch. Three batches, sorted minima / medians:

| Batch | beta2 min | beta2 median | beta3 min | beta3 median | beta3 max |
| ----- | --------- | ------------ | --------- | ------------ | --------- |
| 1     | 0.342     | 0.996        | 0.195     | 0.891        | 1.707     |
| 2     | 0.493     | 1.022        | 0.183     | 0.422        | 14.711    |
| 3     | 0.301     | 0.601        | 0.169     | 0.270        | 0.479     |

An earlier hyperfine batch over `import cuprum` gave beta2 236 ms (mean, σ 87)
and beta3 284 ms (mean, σ 64). The direction is not stable across batches and
one outlier reached 14.7 s. **No import-time regression is demonstrated.**

## `polythene pull` (python:3.12-slim, local image)

```shell
POLYTHENE_STORE=$STORE NO_COLOR=1 "$CO/.venv/bin/polythene" pull \
    docker.io/library/python:3.12-slim
```

Seven alternating runs per checkout; store removed before each.

- beta2: 7.107, 4.883, 4.233, 4.515, 4.955, 4.459, 3.651 s.
- beta3: 5.097, 4.776, 5.237, 7.573, 4.561, 4.245, 3.502 s.

Root filesystem: 146,384,709 bytes, 4,581 files, in both.

## `polythene exec … true`

```shell
POLYTHENE_STORE=$STORE NO_COLOR=1 "$CO/.venv/bin/polythene" exec "$UID" -- true
```

Twenty alternating runs per checkout against a pre-pulled rootfs.

- beta2: 0.572, 0.571, 0.506, 0.491, 0.560, 0.552, 0.640, 0.757, 0.567, 0.683,
  0.579, 0.618, 0.553, 0.513, 0.527, 0.518, 0.443, 0.510, 0.582, 0.510 s.
- beta3: 0.596, 0.579, 0.514, 0.578, 0.571, 0.572, 0.686, 0.628, 0.642, 0.502,
  0.594, 0.594, 0.598, 0.569, 0.522, 0.430, 0.493, 0.480, 0.706, 0.761 s.

## 8 MiB, 3-stage pipeline (pure-Python pump)

Producer writes 8 MiB, middle stage upper-cases it, last stage prints the
length, all captured. In-process, ten runs, `CUPRUM_STREAM_BACKEND=python`.

- beta2 min 0.1176 s; samples 0.2867, 0.1802, 0.1896, 0.2023, 0.1579, 0.1376,
  0.1474, 0.1404, 0.1204, 0.1176.
- beta3 min 0.1115 s; samples 0.1481, 0.1448, 0.1568, 0.1115, 0.1150, 0.1249,
  0.1358, 0.1774, 0.1395, 0.1431.

## 8 MiB, 3-stage pipeline (Rust pump, Python 3.13)

Same shape, three runs, `CUPRUM_STREAM_BACKEND=rust`:

- beta2 min 0.1688 s.
- beta3 min 0.2568 s.

Repeated batches gave ratios from 0.65× to 1.52× in both directions; this is
**not** a demonstrated regression.

## Parent peak RSS

`resource.getrusage(RUSAGE_SELF).ru_maxrss`, one sample each:

- Single captured command: beta2 35.3 MB, beta3 39.0 MB.
- 64 MiB producer into a counting consumer: beta2 37.8 MB, beta3 41.2 MB.
