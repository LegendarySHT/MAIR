# MAIR 运行期检测回归

`compare-checks.sh` 数的是**编译后 IR 里发出的检查调用**，`forced-suite.sh`
比的是**整套 lit 的判定结果**。两者都不运行用户程序，所以还差一条直接的
证据：合并之后的检查在运行时**真的会报错**，而且和不开 MAIR 时报的是同一类
问题。`test-e2e/regression/detection/run-detection.py` 补的就是这一段：每个
样例用同一组编译参数编两遍（`MAIR` 未设置 / `MAIR=1`），再各自跑干净模式
（必须不报）和出错模式（必须报出指定的 sanitizer 类别）。

```bash
# 全部样例，约 2 秒
test-e2e/regression/detection/run-detection.py --build build-llvm22

# 只验分类器本身（不调用编译器）
test-e2e/regression/detection/run-detection.py --self-test
```

`MAIR` 是**编译期**环境变量：两遍编译分别以 `env -u MAIR` 和 `env MAIR=1`
调用 `build-llvm22/xclang` 或 `xclang++`，运行的二进制里不需要再设它。
ASan 侧带 `-mllvm -asan-opt=false`，与 `mair-*` lit 用例一致；TSan 侧带
`-pthread`。脚本只认 sanitizer 报出的类别行（ASan 的 `heap-buffer-overflow`
等、TSan 的 `WARNING: ThreadSanitizer: data race`），不比对地址、PID、栈帧，
因为那些每次运行本来就会变。

## 样例与判定

| 样例 | 源文件 | 模式 | 基线（`MAIR` 未设置） | `MAIR=1` |
|---|---|---|---|---|
| `asan_struct` | `asan_struct.cpp` | `ok` | 不报，退出 0 | 不报，退出 0 |
| | | `uaf` | `heap-use-after-free`，写 4 字节 | 同类，写 **12** 字节 |
| | | `heap-read` | `heap-buffer-overflow`，读 4 字节 | 同类，读 **12** 字节 |
| | | `heap-write` | `heap-buffer-overflow`，写 4 字节 | 同类，写 **12** 字节 |
| | | `small-read` | `heap-buffer-overflow`，读 4 字节 | 同类，读 **12** 字节 |
| `asan_stack` | `asan_stack.c` | `clean` | 不报 | 不报 |
| | | `overflow` | `heap-buffer-overflow`，读 4 字节 | 同样读 4 字节（无可合并对象） |
| `asan_aligned` | `asan_aligned.cpp` | `ok` | 不报 | 不报 |
| | | `tail` | 不报 | 不报（4 字节对齐的 8 字节读仍在 12 字节对象内） |
| `tsan_plain` | `tsan_plain.cpp` | `ok` | 不报 | 不报 |
| | | `race` | `data race`（4 字节写） | 同样 `data race` |
| `tsan_range` | `tsan_range.cpp` | `ok` | 不报 | 不报 |
| | | `race` | `data race`（4 字节写对 4 字节读） | 同样 `data race`；读方多次运行中见到 **8** 字节 |

实测（2026-12-19，`mair-trunk` 在 `4494afb5`，`build-llvm22/`，LLVM 22.1.8，
Ubuntu 20.04 WSL，`-O1`）：**26 次运行（13 个模式 × 基线 / MAIR=1）全部符合预期，退出码 0**；
`--self-test` 通过。

“全绿 / 报红”的对照：真实构建树 `build-llvm22` 26 次全过，退出 0（连续 6 次如此）；
负对照包装树故意丢掉 `MAIR=1` 的插桩，7 次出错模式漏报，退出 1。
上文表格里的宽度来自 `--verbose` 输出；脚本对 ASan 与普通 TSan 只看退出码和报错类别，
对 `tsan_range/race` 另看读方宽度（见限制表）。

## 每条样例在说什么

- **`asan_struct`** 是主样例。`read3` 的三个相邻 4 字节读合并成一条 12 字节观测，
  `write3` 的三个写同理；12 不是 2 的幂，ASan 探首尾两个字节、报
  `__asan_report_load_n(addr, 12)` 或 `__asan_report_store_n(addr, 12)`
  （A1/A5、C6）。所以出错的**类别不变、报告宽度从 4 变成 12**：合并的收益
  （检查更少）和代价（一次报告覆盖更宽的区间）摆在同一张表里。四个出错模式里，`uaf`
  的对象是完整的 12 字节，`heap-read` / `heap-write` 只分配 8 字节，
  `small-read` 只分配 4 字节（`S` 实际 12 字节）；被访问的三个字段都越过了红区。
- **`asan_stack`** 只跑 C 前端，且没有可合并对象：单个 4 字节读越界，两种
  构建都报 4 字节。它说明 `MAIR=1` 没有改变“不能合并就按原样插桩”的行为。
- **`asan_aligned`** 对应 `test/asan/TestCases/mair-merged-range-align.cpp`：
  `a` 是 8 对齐、`b` 是 4 对齐，合并成 4 字节对齐的 8 字节读。干净模式用完整
  的 `sizeof(S)`，`tail` 只用 12 字节（`a` 与 `b` 仍在这 12 字节内），两种构建
  都不报错：跨影子粒度的合法形状不应误报。
- **`tsan_plain`** 是两个线程写同一个全局变量，走普通的按宽度检查。干净模式
  只起一个线程，所以没有竞争。
- **`tsan_range`** 的读侧经 `noinline` 的 `read3` 合并成 12 字节观测
  （`__tsan_read_range`），另一个线程逐字段写；竞争报告仍在。报告逐字节给出，
  读方落在合并区间首粒度时显示 `Previous read of size 8 at`，落在区间外时仍显示 4，
  先报哪一个取决于调度；脚本看多次运行里是否出现 8 字节读（见限制表）。

## 限制（照实写）

| 项 | 说明 |
|---|---|
| 信号类 TSan 差异 | `tsan_range` 覆盖“合并读仍报竞争”。先前 `signal_thread_sigctx_race.cpp` 在 `MAIR=1` 下收不到信号的行为差异已由 T8 修复：默认 XSan pass 保留 memintrinsic runtime interceptor。当前 forced suite 只剩 2 条 debug location 差异 |
| 只覆盖直接形态 | 5 个样例是手写的最小形状：相邻 4 字节字段、单字段越界、8/4 对齐混合读、普通竞争、合并读竞争。真实程序里的间接别名、条件分支、循环等形状由 `mair-*` lit 用例和五包扫描覆盖。 |
| 编译期开关 | `--extra-flag` 可给两遍编译追加参数。实测在脚本外用 `-mllvm -asan-instrument-writes=false` 试编 `asan_struct` 时，`heap-write` 在两边都报“读 4 字节红区”：关闭写插桩后写操作仍会读入值，属于该选项本身的语义，不是 `MAIR` 的回归；本回归因此只用默认参数看结果，`--extra-flag` 只用于试编。加 `--verbose` 或失败时会把 stderr 留在 `--out`。 |
| TSan 读方宽度 | `tsan_range/race` 的竞争逐字节报告。读方落在合并区间首粒度时显示 `Previous read of size 8 at`，落在检查区间之外时显示 `4 at`，谁先报告取决于线程调度。脚本把 `race` 重跑 4 次，要求 `MAIR` 未设置时读方不出现 8，`MAIR=1` 时读方只出现 4 或 8 且至少一次出现 8；多了或少了一次运行以致上面的条件不成立都会判失败。整份脚本连续跑 6 次都通过；每次 `race` 的额外运行只判读方宽度，不改变上面按 13 个模式计数的 26 次。 |
| 负对照 | 用一个临时包装编译器做了“`MAIR=1` 时漏检”的反例：包装脚本在 `MAIR=1` 时把 `-asan` / `-tsan` 换成 `-fno-sanitize=all`，基线照常调用真实 `build-llvm22/xclang(++)`。脚本报 `FAILED (8 of 26 runs disagree)` 并退出 1：7 个出错模式的 `mair` 侧全部漏报（`asan_struct` 的 `uaf` / `heap-read` / `heap-write` / `small-read`、`asan_stack/overflow`、`tsan_plain/race`、`tsan_range/race`），其中 `tsan_range/race` 因为没有报告再判一次“读方宽度缺失”，其余 18 次仍为 ok。包装脚本只用于这一次验证，不在仓库里。 |
| 平台 | 脚本按 Linux x86_64 编写，`--build` 指向带 `xclang`/`xclang++` 的 LLVM 22+ 构建树即可换树。 |

## 与其他回归的分工

| 脚本 | 看什么 | 运行 |
|---|---|---|
| `test-e2e/regression/compare-checks.sh --fail-on-missing` | 编译后 IR 里检查覆盖的字节不减少 | 只编译，不运行 |
| `test-e2e/regression/forced-suite.sh --compare` | 整套 ASan/TSan lit 在 `MAIR=1` 下没有新增失败 | 运行 lit |
| `test-e2e/regression/detection/run-detection.py` | 运行期：出错仍报、干净仍静默、类别一致 | 编译并运行程序 |

其中 `compare-checks.sh --fail-on-missing` 不只在本机手动跑：它已经作为
`build-test-on-pr.yml` 的 `gate-mair` 步骤接到每个 PR 的 LLVM 22 那一腿
（紧跟 `check-mair` 之后），每次 PR 都会挡一次“覆盖字节变少”的改动。
