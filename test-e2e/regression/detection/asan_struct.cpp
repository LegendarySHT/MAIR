// Runtime detection samples for the ASan side of MAIR.
//
// One program, selected by argv[1]. "ok" is the clean path: the three loads
// and three stores of an S go through a merged 12-byte observation and must
// not report. The other modes must keep reporting the same sanitizer error
// class with and without MAIR; MAIR only changes the checked width from 4 to
// the merged 12 bytes.
//
// Build (see test-e2e/regression/detection/run-detection.py):
//   xclang++ -asan -O1 -g -mllvm -asan-opt=false asan_struct.cpp -o asan_struct

#include <cstdio>
#include <cstdlib>
#include <cstring>

struct S {
  int a, b, c;
};

static S *volatile leaked;

__attribute__((noinline)) int read3(S *s) { return s->a + s->b + s->c; }

__attribute__((noinline)) void write3(S *s) {
  s->a = 1;
  s->b = 2;
  s->c = 3;
}

int main(int argc, char **argv) {
  const char *mode = argc > 1 ? argv[1] : "ok";
  if (strcmp(mode, "uaf") == 0) {
    S *s = (S *)malloc(sizeof(S));
    leaked = s;
    free(s);
    write3(leaked);
    printf("%d\n", leaked->a);
    return 0;
  }
  if (strcmp(mode, "heap-read") == 0) {
    S *s = (S *)malloc(8);
    printf("%d\n", read3(s));
    free(s);
    return 0;
  }
  if (strcmp(mode, "small-read") == 0) {
    S *s = (S *)malloc(4);
    int r = s->a + s->b + s->c;
    printf("%d\n", r);
    free(s);
    return 0;
  }
  if (strcmp(mode, "heap-write") == 0) {
    S *s = (S *)malloc(8);
    write3(s);
    printf("%d\n", s->c);
    free(s);
    return 0;
  }
  S *s = (S *)malloc(sizeof(S));
  printf("%d\n", read3(s));
  write3(s);
  free(s);
  return 0;
}
