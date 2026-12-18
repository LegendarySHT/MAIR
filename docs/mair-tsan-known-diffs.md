# TSan known differences under forced `MAIR=1`

`docs/MAIR.md` says that forcing `MAIR=1` on the **whole** TSan lit suite
leaves exactly 8 known failures and that ASan stays clean. This page is the
per-test accounting behind that number: what each of the 8 tests expects,
what it gets under `MAIR=1`, and why. The list is the source the
`forced-suite.sh --compare` gate checks against.

Re-run it with:

```bash
test-e2e/regression/forced-suite.sh --suite all --compare
```

## Measured result

Environment: `mair-trunk` at `ad4dd7b2`, `build-llvm22/`, Ubuntu 20.04 WSL,
LLVM 22, `-O1` (the lit `RUN` lines as committed), 2026-12-18.

| Suite | Tests | Baseline (`MAIR` unset) | Forced `MAIR=1` |
|---|---|---|---|
| ASan (`X86_64LinuxConfig`) | 538 | PASS 343, UNSUPPORTED 194, XFAIL 1 | PASS 343, UNSUPPORTED 194, XFAIL 1 (0 failures) |
| TSan (`X86_64Config`) | 384 | PASS 295, UNSUPPORTED 88, XFAIL 1 | PASS 287, **FAIL 8**, UNSUPPORTED 88, XFAIL 1 |

`forced-suite.sh --suite all --compare` exits 0: the 8 TSan failures are
exactly the names below, and ASan has no failure that MAIR introduces.

UNSUPPORTED tests are platform/platform-feature exclusions reported by lit
on this host, and the single XFAIL is an expected failure on both tiers; none
of them is MAIR related. The comparison is made inside one run, so a test
that is UNRESOLVED on this host without MAIR as well is not counted as a MAIR
difference (for example `TestCases/on_initialize_finalize_hooks.cpp` is
UNRESOLVED on some runs of either tier).

## What all 8 have in common

With `MAIR=1`, `XsanThreadSanitizer::sanitizeFunctionViaMAIR` replaces the
plain load/store checks of a function with the checks of its MAIR
observations (`src/instrumentation/llvm23/ThreadSanitizer.cpp`,
`instrumentMAIRObservation`). For a memory intrinsic such as
`memset`/`memcpy`/`memmove`, the observation is lowered to a single
`__tsan_write_range`/`__tsan_read_range` call (or one of each for a
transfer) placed before the (now un-intercepted) `llvm.memcpy` /
`llvm.memset`. The xclang wrapper also passes
`-ts-instrument-memintrinsics=0` (`src/compiler/clang_wrapper.c`), so the
background instrumentation does not add a second, memory-intrinsic check.

Without MAIR, TSan instruments those calls through its runtime interceptors
`__tsan_memset`, `__tsan_memcpy`, `__tsan_memmove`: the report gets a frame
named after the libc function (from the interceptor), and that frame is
what several of these tests looks for. Under MAIR the same race is still
checked, but the report is attributed to the calling frame directly
(`MemSetThread`, `Thread2`, ...). That is a change in report shape, which
the tests compare literally. Items 1-5 still print `WARNING:
ThreadSanitizer: data race`; items 6-7 (plain load) keep the check and
change only the debug column. None of the seven stops reporting the race.

The exception is item 8, the signal test, which does not look at a race
report at all: the MAIR build fails to receive its own signal within the
1024 x 1 ms window (see the detail below).

## The 8 tests

Paths are relative to `test/tsan/`. All are `ThreadSanitizer-x86_64` tests
unless stated.

| # | Test | FileCheck CHECK that fails | What the report has under MAIR=1 | Cause |
|---|---|---|---|---|
| 1 | `TestCases/Linux/double_race.cpp` | `#0 {{.*}}memset` (line 47) | `#0 Thread(void*) ...:31:3` | `memset(buf, 1, 16)` no longer goes through `__tsan_memset`; the write is `__tsan_write_range(@buf, i64 16)` inlined in `Thread`. |
| 2 | `TestCases/inlined_memcpy_race.cpp` | `#0 {{.*}}memset` (line 32) | `#0 MemSetThread(void*) ...:15:3` | Same: the inlined `memset` is a range write, so no `memset` interceptor frame; the memcpy side is also a range read/write now. |
| 3 | `TestCases/inlined_memcpy_race2.cpp` | `#0 {{.*}}memset` (line 33) | `#0 MemSetThread(void*) ...:15:3` | Same as #2 (memmove side likewise: `MemMoveThread` at `#0`, then the caller). |
| 4 | `TestCases/memcmp_race.cpp` | `#0 {{.*mem(cpy|move)}}` (line 38) | `#0 Thread2(void*) ...:20:3` then `#1 ...` | `memcpy(data0+5, data2, 4)` is a range write in `Thread2`; the report's first frame is `Thread2`, with no `__tsan_memcpy` interceptor frame. The `memcmp` side still comes from its interceptor. |
| 5 | `TestCases/memcpy_race.cpp` | `#{{[12]}} Thread2` (line 40) | `#0 Thread2(void*) ...:19:3` (no `#1` copy frame) | `memcpy(data+3, data2, 4)` is a range write inlined in `Thread2`; with the interceptor frame gone the only frame is `#0 Thread2`. The other side (`#0 memcpy`, `#1 Thread1`) still matches. |
| 6 | `TestCases/simple_stack.c` | `#0 foo2{{.*}} simple_stack.c:15{{(:20)?}}` (line 65) | `#0 foo2 ...:15:16` | Not a memintrinsic: the observation's `__tsan_read4(ptr @Global)` is now emitted after the load, and the check takes the following volatile store's debug location (15:16); TSan's report uses the check's location, so the frame says column 16 instead of 20. |
| 7 | `TestCases/simple_stack2.cpp` | `#0 foo2{{.*}} simple_stack2.cpp:18{{(:22)?}}` (line 51) | `#0 foo2 ...:18:16` | Same as #6. |
| 8 | `TestCases/signal_thread_sigctx_race.cpp` | `CHECK: DONE` (line 83); output is only `Failed to receive signal` | Program exits 1 after `Failed to receive signal` | See below. |

### Details for 1-5 (memintrinsic report shape)

Instruction-level evidence from `xclang++ -S -emit-llvm` on the same file
with `MAIR` unset and `MAIR=1`:

- `double_race.cpp`: baseline has `__tsan_memset`; MAIR has
  `call void @__tsan_write_range(ptr @buf, i64 16)` plus
  `call void @llvm.memset...`, and the stack is `#0 Thread`, `#1 main`.
- `memcpy_race.cpp`: baseline `Thread2` has `call i64 @__tsan_memcpy(...)`;
  MAIR `Thread2` has `call void @__tsan_write_range(ptr %mair.observation.gep, i64 %conv)`
  followed by `tail call void @llvm.memcpy.p0.p0.i64(...)`, and its report
  goes straight to `#0 Thread2`.
- `inlined_memcpy_race(2).cpp`: baseline prints `#0 __tsan_memset`,
  `#1 MemSetThread` (and `#0 __tsan_memcpy`/`#0 __tsan_memmove`,
  `#1 MemCpyThread`/`#1 MemMoveThread` for the other access). Under MAIR both
  accesses are range checks inlined at the source, so the report is
  `#0 MemSetThread` and `#0 MemCpyThread` (or `#0 MemMoveThread`): the
  interceptor frame is gone on both sides and the first CHECK (`memset`)
  fails.

Under baseline all five pass with a `memset`/`memcpy`/`memmove` frame from the
runtime. Neither build reports fewer bytes: `compare-checks.sh --suite all
--fail-on-missing` covers the sample set, and the source of the range call
is the whole `memcpy`/`memset` region (16 bytes for `double_race`, 4 bytes for
`memcpy_race`), so a `WARNING: ThreadSanitizer: data race` is still produced.

### Details for 6-7 (line/column of a plain load)

`foo2` reads `Global`, a plain 4-byte load. With `MAIR` off, the check is
emitted *before* the load and both carry the location of the read
(`line 15, column 20` in `simple_stack.c`; `line 18, column 22` in
`simple_stack2.cpp`):

```llvm
call void @__tsan_read4(ptr @Global), !dbg !80
%1 = load i32, ptr @Global, align 4, !dbg !80, !tbaa !10
; !80 = !DILocation(line: 15, column: 20, ...)
```

With `MAIR=1`, the load keeps its own debug location (column 20) but moves
in front of the check, and the `__tsan_read4` call emitted for the
observation is placed after it with the location of the `store volatile`
that follows (`line 15, column 16`). The `store` is the second instruction
of the same statement, so this location is attached to the load as well:

```llvm
%1 = load i32, ptr @Global, align 4, !dbg !76, !tbaa !10
; !76 = !DILocation(line: 15, column: 20, ...)
call void @__tsan_read4(ptr @Global), !dbg !77, !nosanitize !17
call void @__tsan_write4(ptr %v), !dbg !77
store volatile i32 %1, ptr %v, align 4, !dbg !77, !tbaa !10
; !77 = !DILocation(line: 15, column: 16, ...)
```

The check is still a `__tsan_read4` on `@Global`; no memintrinsic is
involved. It is now attached to the following store's location, which the
report shows as `#0 foo2 ...:15:16` where the test accepts `:15:20`
(`simple_stack2.cpp` accepts `:18:22`, gets `:18:16`). The write side
(`foo1`) is unchanged and still matches. This is a debug-location difference
of the materialized check, not a missing check.

### Detail for 8 (`signal_thread_sigctx_race.cpp`)

This is a functional difference; the test never looks at a race report.
`main` creates a thread, sends it `SIGUSR1`, and the thread expects its own
handler to write to a self-pipe, which `select(..., 1 ms)` in a 1024-turn
loop should notice:

```cpp
static void handler(int sig) { write(pipes[1], "x", 1); }   // plain write, no observation
...
for (int i = 0; i < 1024; i++) {
  if (do_select() > 0) { success = 1; break; }   // select(..., 1 ms)
}
if (!success) { fprintf(stderr, "Failed to receive signal\n"); exit(1); }
// CHECK: DONE
```

Observed on this machine (repeated lit test runs and standalone binaries
built with the test's own flags):

- `MAIR` unset: PASS / `DONE` (exit 0), every run, at `-O0` and `-O1`.
- `MAIR=1`: FAIL / `Failed to receive signal` (exit 1), every run, at `-O0`
  and `-O1`; the loop exhausts its 1024 x 1 ms budget without the pipe ever
  becoming readable.

What is known about the generated code:

- `handler(int)` is byte-identical in both builds. Its `write(pipes[1], ...)`
  is call-like, not a MAIR observation, and is emitted in the legacy path.
- In `thr()`, the 16-byte copy of the constant `struct timeval` into the
  stack that `do_select()` performs is, under `MAIR=1`,
  `__tsan_read_range(const, 16)` + `__tsan_write_range(stack, 16)` +
  `call void @llvm.memcpy...` inlined in the loop, instead of a runtime
  `__tsan_memcpy` call. The frame also grows by 16 bytes at `-O1`.
- Compiling the same test without MAIR already reproduces the failure with
  `-mllvm -ts-instrument-memintrinsics=0` (the xclang wrapper's default
  setting), while `-ts-instrument-memintrinsics=1` passes. The flag is only
  one knob: turning off TSan's atomic, C++ exception or volatile handling
  does not change the `MAIR=1` result, and `-fno-exceptions` does not
  either.

So the failure appears when the `memset`/`memcpy`-style call shape in
`thr()`'s loop is replaced by the inlined range checks, and the thread ends
up not seeing its signal in time. I could not reduce it further to which of
the two range calls or the stack-layout change is responsible; the list
entry records what reproduces, not a root cause. The program is still
instrumented (its `read4` on `pipes` is present), and no race is reported
because the test does not create one. This is a real behaviour difference of
the forced-MAIR build and should be fixed (e.g. keep the intrinsic intercept
for this narrow periodic copy) or accepted explicitly; it is not "all green
under MAIR=1".

## Not MAIR related

- `TestCases/on_initialize_finalize_hooks.cpp`: in some full-suite runs it
  finishes UNRESOLVED on both tiers (or flips between PASS and UNRESOLVED
  across runs), independent of `MAIR`. Because `forced-suite.sh` compares
  the baseline and the MAIR=1 run of the same invocation, this does not
  count as a MAIR difference.
- Host/platform exclusions (`UNSUPPORTED`, one `XFAIL`) exist on both
  tiers and are reported separately by the script.
