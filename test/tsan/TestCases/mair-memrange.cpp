// RUN: env -u MAIR %clangxx_tsan -O0 -S -emit-llvm %s -o - | FileCheck %s --check-prefix=LEGACY
// RUN: env MAIR=1 %clangxx_tsan -O0 -S -emit-llvm %s -o - | FileCheck %s --check-prefix=MAIR
// RUN: env MAIR=1 %clangxx_tsan -O0 -S -emit-llvm -mllvm -ts-instrument-memintrinsics=1 %s -o - | FileCheck %s --check-prefix=LEGACY

void copy(char *dst, char *src, long n) { __builtin_memcpy(dst, src, n); }

void set(char *dst, long n) { __builtin_memset(dst, 0, n); }

// LEGACY-LABEL: define {{.*}} @_Z4copyPcS_l
// LEGACY: call ptr @__tsan_memcpy
// LEGACY-LABEL: define {{.*}} @_Z3setPcl
// LEGACY: call ptr @__tsan_memset

// MAIR-LABEL: define {{.*}} @_Z4copyPcS_l
// MAIR: call ptr @__tsan_memcpy
// MAIR-LABEL: define {{.*}} @_Z3setPcl
// MAIR: call ptr @__tsan_memset

// MAIR needs the LLVM 22+ backend; the "mair" feature is set in lit.cfg.py.
// REQUIRES: mair
