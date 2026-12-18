// Runtime detection sample for the TSan side of MAIR: two threads write the
// same global without synchronization. "ok" runs one thread only and must not
// report; "race" starts the second writer.
//
// Build:
//   xclang++ -tsan -O1 -g -pthread tsan_plain.cpp -o tsan_plain

#include <atomic>
#include <cstdio>
#include <cstring>
#include <thread>

int shared_counter;
std::atomic<int> go;

void writer(int value) {
  for (int i = 0; i < 100000; i++)
    if (go.load(std::memory_order_relaxed))
      shared_counter = value;
}

int main(int argc, char **argv) {
  if (argc == 1) {
    std::thread a(writer, 1);
    a.join();
  } else {
    go = 1;
    std::thread a(writer, 1), b(writer, 2);
    a.join();
    b.join();
  }
  printf("done %d\n", shared_counter);
  return 0;
}
