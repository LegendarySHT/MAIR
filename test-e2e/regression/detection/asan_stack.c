/* Runtime detection sample for ASan: heap buffer overflow on a single load.
 *
 * Kept as C to exercise the C front end, and deliberately outside the
 * contiguous-same-width shape of asan_struct.cpp: one 4-byte load past the end
 * of the object has nothing to merge with, so the check width stays 4 with and
 * without MAIR. The clean run and the failing run must both behave as in the
 * baseline.
 *
 * Build:
 *   xclang -asan -O1 -g -mllvm -asan-opt=false asan_stack.c -o asan_stack
 */
#include <stdio.h>
#include <stdlib.h>

volatile int sink;

int main(int argc, char **argv) {
  int *p = (int *)malloc(4);
  sink = p[0];
  if (argc > 1)
    sink = p[1]; /* heap-buffer-overflow, READ of size 4 */
  free(p);
  return 0;
}
