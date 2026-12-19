# Detection-capability regression (`compare-checks.sh`)

`compare-checks.sh` answers one question about the MAIR backend:

> Does a build with `MAIR=1` ever emit fewer sanitizer checks than a build
> without MAIR?

It is deliberately **not** a performance, size or runtime benchmark, and it does
not run `check-asan`/`check-tsan`. Each sample is compiled twice (`MAIR` unset
and `MAIR=1`) to LLVM IR, the emitted check calls are counted per function, and
the two sides are diffed. That keeps the check fast and stable enough to gate
backend changes (A/B cards, D2/D3 ablations) without touching the big suites.

## Usage

```bash
# Compare the ASan samples, print the table.
test-e2e/regression/compare-checks.sh --suite asan

# Write the table to a file, then gate on it.
test-e2e/regression/compare-checks.sh --suite all --out /tmp/checks.tsv --fail-on-missing

# Reuse a specific build tree (default: build-llvm22, then build).
test-e2e/regression/compare-checks.sh --suite tsan --build build-C2
```

| Option | Meaning |
|---|---|
| `--suite asan\|tsan\|all` | Which sample set to compare (default `asan`). |
| `--out FILE` | Write the TSV to `FILE` instead of stdout. |
| `--build DIR` | Build tree providing `xclang`/`xclang++`. Defaults to `build-llvm22`, then `build`; `MAIR_BUILD` is the environment equivalent. |
| `--fail-on-missing` | Exit 1 when a function is covered by fewer **bytes** under MAIR. This is the gate meant for other cards. |
| `--fail-on-call-count` | Exit 1 when a function emits fewer **calls** under MAIR. Kept for the literal "count calls" check; see below for why it is not the default gate. |

Samples are `test/asan/TestCases/mair-*.cpp` and `test/tsan/TestCases/mair-*.c`,
`mair-*.cpp`: the accent of MAIR-specific shapes that already live in the lit
suite. Compile flags mirror the lit tests (`-asan`/`-tsan`, `-O1`; ASan also
gets `-mllvm -asan-opt=false` on both sides so native ASan optimization cannot
skew one side only). `MAIR` is disabled with `env -u MAIR` rather than an
empty value: since the three-level knob (`getMAIRLevel()`) an empty value also
means off, but `-u` stays correct on a tree built before it, and it cannot be
mistaken for a variable that was set and ignored.

## Output

```
file  func  sanitizer  count_baseline  count_mair  delta
      guarded_baseline  guarded_mair  guarded_delta
```

* `count_*` — number of `__asan_report_*` / `__tsan_{read,write,...}` calls
  inside the function.
* `guarded_*` — bytes covered by those checks. Constant-width checks use their
  width (`__asan_report_load4` → 4). Variable forms use the size operand
  (`__asan_report_load_n(ptr, i64 12)` → 12; `__tsan_read_range(ptr, i64 12)`
  → 12; for ASan's `..._range(addr, size, exp)` the first numeric operand is the
  size). A symbolic size is credited as one byte, which can only make the gate
  stricter. Only the widest check on each **address** counts, and two checks on
  the same address count once; see below.
* `delta` / `guarded_delta` — MAIR minus baseline. `guarded_delta >= 0` means
  nothing is left unguarded.

Functions are matched by name across the two compilations; a function present on
one side only is compared against zero. Compiler-generated stubs
(`asan.module_ctor`) with no checks on either side are omitted. `mair-ignore.c`
is an LLVM IR snippet (`-x ir` in its RUN line), not C, and is skipped.

To compare addresses instead of SSA names, the script follows two definition
shapes inside each function: `%N = ptrtoint ptr %base` and
`%N = getelementptr i8, ptr %base, i64 K`. So `%0`, `%14` and
`%mair.observation.gep` all canonicalize to `%base+0` when they derive from the
same pointer, and `*p = *p + 1` (load plus store to one location) counts its
4 bytes once instead of twice. Addresses whose provenance cannot be resolved
stay separate, which only makes the gate stricter.

## Why the gate uses guarded bytes, not call counts

Merging is a real MAIR feature now (A2/C6 for ASan, B2 for TSan), so the number
of check **calls** legitimately goes down:

```
mair-merged-range.cpp   baseline 3 x __asan_report_load4             (12 bytes)
                        MAIR     2 x __asan_report_load_n(, i64 12)  (24 bytes)
```

The three 4-byte loads become one 12-byte observation; the range is not a power
of two, so it is probed at its first and last byte (two calls, both
`i64 12`). The two probes sit on different address expressions, so the script
credits 24 bytes for a 12-byte range: it over-credits, never under-credits, so a
merge cannot fake a pass. Call counts drop by one or more while the covered
bytes stay the same or grow. Gating on call counts would flag every merged
sample as a regression and hide the real signal. `--fail-on-call-count` exists
only to demonstrate that mechanism and is expected to return non-zero on the
merged samples; `--fail-on-missing` is the gate to use.

Consequently the baseline currently does contain negative `delta` rows while
every `guarded_delta` is `>= 0`. If a run ever shows `guarded_delta < 0`, MAIR is
dropping a check and that is the finding to chase. As a sanity check of the
gate itself, compiling the MAIR side with `-mllvm -asan-instrument-writes=false`
makes it report the missing store checks and exit 1.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Comparison finished; requested gate passed (or no gate was requested). |
| `1` | Gate failed, or every sample failed to compile. |
| `2` | Usage error, missing compiler, or no samples for the requested suite. |

A sample that fails to compile is reported on stderr and skipped; a summary
line with the sample/row count and the gate result goes to stderr.

## Gate in CI

The gate runs on every pull request against the LLVM 22 leg of
`build-test-on-pr.yml` (step `gate-mair`, right after `check-mair`; the
LLVM 15 leg has no MAIR and skips it):

```bash
test-e2e/regression/compare-checks.sh --suite all --build build --fail-on-missing
```

CI builds the tree at `build/`, so `--build build` there is the same tree the
rest of the job just built. The step takes about a second: every `mair-*`
sample is compiled twice to IR and the emitted checks are counted, so it
catches a pass that drops guarded bytes before any benchmark has to be
rerun. Local expectation for the samples on `mair-trunk` (2026-12-19,
`build-llvm22`): 23 samples, 31 function rows, 20 ASan + 11 TSan, gate OK,
zero rows with `guarded_delta < 0`. Eleven rows do have `delta < 0` (call
counts legitimately drop when MAIR merges three loads into one range check)
and four have `delta > 0, guarded_delta > 0` (the code covers more bytes
under MAIR); that is why the gate is on guarded bytes.

## Forced-MAIR whole-suite regression (`forced-suite.sh`)

`compare-checks.sh` compiles the `mair-*` samples and counts checks. The
question this second script answers is broader:

> With `MAIR=1` forced on for the **whole** ASan and TSan lit suites, which
> tests change from passing to failing, and are those changes the ones we
> already accounted for?

It runs each suite twice against the same build tree -- once with `MAIR`
unset, once with `MAIR=1` in every test's environment -- and diffs the two
runs test by test. It is a regression gate for the claim in `docs/MAIR.md`
that ASan stays clean and TSan shows only 2 known debug-location differences.

### Usage

```bash
# Both suites, baseline + MAIR=1, diff against the known list; ~1 minute.
test-e2e/regression/forced-suite.sh --suite all --compare

# One suite or one build tree.
test-e2e/regression/forced-suite.sh --suite tsan --jobs 16
test-e2e/regression/forced-suite.sh --suite asan --build build-llvm22 --lit /usr/lib/llvm-22/bin/lit
```

| Option | Meaning |
|---|---|
| `--suite asan\|tsan\|all` | Which lit suite(s) to run. Default `all`. |
| `--out DIR` | Where the per-tier JSON reports and `.log` files go. Default `<build>/forced-mair`, which `build*/` already gitignores. |
| `--build DIR` | Build tree providing `xclang++` and the suites. Default `build-llvm22`, then `build`; `MAIR_BUILD` is the environment equivalent. |
| `--jobs N` | lit parallelism (default `nproc`). |
| `--lit PATH` | lit binary to use. Default: the in-tree `llvm-lit`, then `/usr/lib/llvm-22/bin/lit`, then `lit` on `PATH`. |
| `--compare` | Gate: exit 1 if MAIR=1 produces a new failure that is not on the known list. |

`MAIR=1` has to be passed through the suite's generated `lit.site.cfg.py`
(`config.environment["MAIR"] = "1"`): lit rebuilds every test's environment
from `config.environment`, so `MAIR=1 lit ...` on the command line is dropped
before the test shell runs. Those site configs are build artifacts, so the
script snapshots their exact bytes, appends the line only for the `MAIR=1`
tier, and restores them from an `EXIT`/`INT`/`TERM` trap. The build tree is
left as it was found. A test whose own `RUN` line does `env -u MAIR` or
`env MAIR=1` keeps doing so; the added line only changes the inherited
environment.

### Output and exit codes

stdout gets one summary line per suite plus the new-failure list:

```
asan: 538 tests  base=PASS:343 UNSUPPORTED:194 XFAIL:1  mair1=PASS:343 UNSUPPORTED:194 XFAIL:1
tsan: 384 tests  base=PASS:295 UNSUPPORTED:88 XFAIL:1  mair1=FAIL:2 PASS:293 UNSUPPORTED:88 XFAIL:1
```

A test counts as a MAIR difference only when it fails under `MAIR=1` and
passed (or did not fail) in the baseline of the **same run**, so a test this
host cannot run does not turn into a false difference. `--compare` prints
`matches the known list` per suite when nothing unexpected is left. The known
differences, with the failure of each one and its cause, are listed in
[`docs/mair-tsan-known-diffs.md`](../../docs/mair-tsan-known-diffs.md).

| Code | Meaning |
|---|---|
| `0` | Run finished; with `--compare`, no unexpected failure. |
| `1` | `--compare` found a failure that is not in the known list. |
| `2` | Usage error, missing `xclang++`/lit/python3, or a build tree without the suites. |

Reports are kept as `<suite>-base.json` / `<suite>-mair1.json` (lit `-o`
format) and `.log` (plain lit output) under `--out`, so a failure can be
inspected after the run. Both are inside `build*/` by default and are not
committed.

## Runtime detection regression (`detection/run-detection.py`)

`compare-checks.sh` counts emitted checks; `forced-suite.sh` compares lit
verdicts. `detection/run-detection.py` runs the programs: every sample is
compiled twice with the same flags (`MAIR` unset and `MAIR=1`) and then run in
a clean mode (must stay silent) and a failing mode (must report the expected
sanitizer class). `MAIR=1` may widen a report from 4 to 12 bytes; it must not
silence one.

```bash
# all samples, about 2 seconds
test-e2e/regression/detection/run-detection.py --build build-llvm22

# classifier only, no compiler needed
test-e2e/regression/detection/run-detection.py --self-test
```

| Option | Meaning |
|---|---|
| `--build DIR` | Build tree with `xclang`/`xclang++` (default `build-llvm22`). |
| `--out DIR` | Where binaries and (with `--verbose`, or on failure) stderr files go; default `test-e2e/regression/build/detection`, gitignored. |
| `--only NAME` | One sample only. |
| `--extra-flag FLAG` | Repeatable; appended to both compilations. |
| `--verbose` | Keep every stderr file. |

Exit codes: `0` all runs agree, `1` a run reported something it should not have,
stayed silent when it should report, exited non-zero cleanly, or exited 0 after
reporting; `2` no `xclang++` under `--build`. The samples, the measured table
and the limits are in [`docs/mair-runtime-detection.md`](../../docs/mair-runtime-detection.md).
