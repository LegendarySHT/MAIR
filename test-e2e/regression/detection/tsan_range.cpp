// Runtime detection sample for the TSan side of MAIR with a merged read:
// three adjacent 4-byte loads become one 12-byte range check
// (__tsan_read_range). One thread reads the object while another writes the
// same object; the race must still be reported with MAIR on. "ok" starts one
// reader only and must not report.
//
// Build:
//   xclang++ -tsan -O1 -g -pthread tsan_range.cpp -o tsan_range

#include <atomic>
#include <cstdio>
#include <cstring>
#include <thread>

struct S {
  int a, b, c;
};

S shared;
std::atomic<int> go;

__attribute__((noinline)) int read3(S *s) { return s->a + s->b + s->c; }

void reader() {
  for (int i = 0; i < 200000; i++) {
    if (go.load(std::memory_order_relaxed)) {
      volatile int r = read3(&shared);
      (void)r;
    }
  }
}

void writer() {
  for (int i = 0; i < 200000; i++) {
    if (go.load(std::memory_order_relaxed)) {
      shared.a = i;
      shared.b = i;
      shared.c = i;
    }
  }
}

int main(int argc, char **argv) {
  if (argc == 1) {
    std::thread r(reader);
    r.join();
  } else {
    std::thread r(reader), w(writer);
    go = 1;
    r.join();
    w.join();
  }
  printf("done %d\n", read3(&shared));
  return 0;
}
