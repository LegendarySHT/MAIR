// Runtime detection sample for ASan: a merged read whose alignment differs
// from the natural alignment of the merged width.
//
// `a` is 8-aligned and `b` is 4-aligned, so the two 4-byte loads merge into a
// single 8-byte read at 4-byte alignment (mair-merged-range-align.cpp pins the
// IR shape). The object is 16 bytes because of the alignment: "ok" stays
// inside it. "tail" reads only `a` and `b`, which the merged read at 4-byte
// alignment covers; that is the same 8 bytes either way and stays inside the
// allocation, so neither run may report.

#include <cstdio>
#include <cstdlib>
#include <cstring>

struct S {
  int a __attribute__((aligned(8)));
  int b;
  int c;
};

__attribute__((noinline)) int read_ab(S *s) { return s->a + s->b; }

int main(int argc, char **argv) {
  const char *mode = argc > 1 ? argv[1] : "ok";
  volatile int bytes = strcmp(mode, "tail") == 0 ? 12 : (int)sizeof(S);
  S *s = (S *)malloc(bytes);
  printf("%d\n", read_ab(s));
  free(s);
  return 0;
}
