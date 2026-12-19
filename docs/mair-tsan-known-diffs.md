# TSan known differences under forced MAIR=1

docs/MAIR.md says that forcing `MAIR=1` on the whole TSan lit suite leaves
exactly 2 known failures and that ASan stays clean. This page is the
per-test accounting behind that number and the list checked by
`test-e2e/regression/forced-suite.sh --compare`.

Re-run it with:

```bash
cd /home/sht/mair
ninja -C build-llvm22 TSanInstPass.so
test-e2e/regression/forced-suite.sh --suite all --build build-llvm22 --compare
```

## Measured result

Environment: `mair-trunk` at `5c559f9b` plus the memintrinsic-interceptor fix,
`build-llvm22/`, Ubuntu 20.04 WSL, LLVM 22, 2026-12-19.

| Suite | Tests | Baseline (MAIR unset) | Forced MAIR=1 |
|---|---|---|---|
| ASan (X86_64LinuxConfig) | 538 | PASS 343, UNSUPPORTED 194, XFAIL 1 | PASS 343, UNSUPPORTED 194, XFAIL 1 (0 failures) |
| TSan (X86_64Config) | 384 | PASS 295, UNSUPPORTED 88, XFAIL 1 | PASS 293, FAIL 2, UNSUPPORTED 88, XFAIL 1 |

The 2 TSan failures are `TestCases/simple_stack.c` and
`TestCases/simple_stack2.cpp`. Both look at the debug column of a plain load
check. Under MAIR the `__tsan_read4` call emitted for the observation is
placed after the load and carries the following volatile store's debug
location, so the report column changes from 20/22 to 16. The check is still
a `__tsan_read4` on the same address; no race is missed and no byte is left
unguarded.

## Former differences now fixed

The previous 8-item list also included five memintrinsic report-shape tests
and `signal_thread_sigctx_race.cpp`. Those came from MAIR lowering `memcpy`,
`memset` and `memmove` to inline range checks while leaving the `llvm.mem*`
intrinsics in place. That took the access away from the runtime
interceptors, which are needed for the expected report frame and for the
signal test's `select()` timeout copy.

`src/instrumentation/llvm23/ThreadSanitizer.cpp` now keeps memintrinsic
observations on the legacy runtime-intercept path whenever that path is
enabled (the default XSan pass setting). The MAIR range lowering remains
available when the legacy path is explicitly disabled. `mair-memrange.cpp`
and `mair-tail.cpp` pin both states; the forced whole-suite run now reports
only the two debug-location cases above.

## Not MAIR related

- `TestCases/on_initialize_finalize_hooks.cpp` can finish `UNRESOLVED` on
  both tiers on some hosts; the comparison ignores failures already present
  in the baseline.
- Host/platform exclusions (`UNSUPPORTED`, one `XFAIL`) exist on both tiers.
