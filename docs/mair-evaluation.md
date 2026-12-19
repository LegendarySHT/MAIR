# MAIR 评估与证据汇总

这一页把“MAIR 做了什么、怎么验证、效果多大、有哪些限制”放在一处。
所有数字都来自仓库里已提交的产物，并标注出处文件。

- 语义与设计：[`SPEC.md`](../SPEC.md)、[`docs/MAIR.md`](MAIR.md)、[`docs/mair-loops.md`](mair-loops.md)
- 度量数据：[`evaluation/results/summary.csv`](../evaluation/results/summary.csv)、
  [`test-e2e/re2/build/re2-e2e.log`](../test-e2e/re2/build/re2-e2e.log)
- 复现命令：[`evaluation/results/run-log.md`](../evaluation/results/run-log.md)

度量时间与代码版本：**2026-12-19，`mair-trunk` @ `934f1812`**
（`fix(tsan): keep memintrinsic interceptor path under MAIR`），
主机 WSL2 Ubuntu 20.04 / LLVM 22.1.8 / 24 核。

## 1. 验证矩阵

| 层 | 看什么 | 入口 | 结果 | 在 CI 里 |
|---|---|---|---|---|
| 单元测试 | 图模型、循环层次、六个 pass、物化、别名 | `ninja -C build check-mair-unit`（gtest） | **178 passed** | 是，LLVM 22 腿的 `check-mair` |
| 图 IR lit | `mair-opt` 的每个 pass 与流水线行为 | `check-mair` 的 lit 部分（`test/MAIR`） | **27 个文件，26 passed / 1 unsupported**（`optimization-stats.ll` 需要 `mair_stats`） | 是，同上 |
| 端到端 lit | ASan/TSan 后端在 `MAIR=1` 下发出的插桩 IR | `lit --filter mair-`（`test/asan`、`test/tsan`） | **24 个 `mair-*` 用例**，全部 pass | 是；`REQUIRES: mair`，LLVM 15 腿跳过 |
| 覆盖字节门禁 | `MAIR=1` 时被检查的字节不允许减少 | `test-e2e/regression/compare-checks.sh --suite all --fail-on-missing` | 23 个样本 / 29 行函数；`guarded_delta >= 0` 全部成立；11 行调用数合法下降，4 行覆盖字节上升 | 是，`build-test-on-pr.yml` 的 `gate-mair`（E8） |
| 全量 lit 强制 MAIR=1 | 整套 ASan/TSan 套件在 `MAIR=1` 下是否新增失败 | `test-e2e/regression/forced-suite.sh --suite all --compare` | ASan 538 个：343 pass / 194 unsupported / 1 xfail，**0 新增失败**；TSan 384 个：293 pass / 88 unsupported / 1 xfail / **2 fail（均在已知名单）** | 本地（约 1 分钟） |
| 运行期检测 | 合并后的检查在运行时是否仍会报错、类别是否一致 | `test-e2e/regression/detection/run-detection.py --build build-llvm22` | **26 次运行（13 个模式 × 基线 / MAIR=1）全部符合预期**，约 2 秒 | 本次新增的 `gate-detection` 步骤（见 §5） |
| 五包三档扫描 | 真实软件包上的检查点数、段大小、运行时间 | `evaluation/summarize.py --run --results results` | 15 组全部 `exit_status=0`，见 §2 | 否（完整重建约 8 分钟） |
| RE2 端到端 | 同一个真实项目在 ASan、TSan 下三档对比 | `test-e2e/re2/run.sh`（`RE2_E2E_REBUILD=1`） | 6 个二进制全部 `re2 e2e ok`，见 §3 | 否 |

“全量强制”的 2 条 TSan 失败逐条归类在 [`docs/mair-tsan-known-diffs.md`](mair-tsan-known-diffs.md)：
`TestCases/simple_stack.c` 与 `TestCases/simple_stack2.cpp`，都是合并后 `__tsan_read4`
携带的 debug location 列号从 20/22 变成 16，属于**报告形态差异**，检查仍在、没有漏检。
运行期检测的样例、判定与限制见 [`docs/mair-runtime-detection.md`](mair-runtime-detection.md)。

## 2. D5：五包三档（ASan）

`evaluation/results/summary.csv`，每个包 × 三档各 `repeats=3`。
`baseline` = `MAIR` 未设置（`asan-new`），`build` = `MAIR=build`（`asan-mair-build`，只构图物化），
`opt` = `MAIR=1`（`asan-mair-opt`，完整流水线）。

| 包 | 检查点数 baseline | build | opt | opt 相对 baseline |
|---|---|---|---|---|
| re2 | 26,825 | 28,179 | 22,630 | **−15.6%** |
| sqlite3 | 36,512 | 37,812 | 35,085 | **−3.9%** |
| zlib | 4,114 | 4,806 | 3,602 | **−12.4%** |
| lua | 9,784 | 10,645 | 9,235 | **−5.6%** |
| libpng | 6,796 | 7,334 | 6,146 | **−9.6%** |
| **合计** | **84,031** | **88,776（+5.6%）** | **76,698** | **−8.7%** |

同一张表里的其他列（合计）：`text_bytes` 14,516,587 → 14,704,505（+1.3%）→ 14,340,989（**−1.2%**）；
`binary_bytes` 40,170,008 → 40,430,944（+0.65%）→ 39,678,736（**−1.2%**）。
每个包的逐字节数字见 CSV。

![五包三档检查点数](figures/d5-five-package.svg)

**怎么读这张表**

- `build` 档比 baseline **高**：构图与物化本身有成本（ASan 侧 +4%～+17%，合计 +5.6%）。
  这正是三档开关存在的意义：把框架成本（build）与优化收益（opt）分开。
- `opt` 档五个包全部低于 baseline，合计 −8.7%，同时 text 与二进制都略小。
  合并、提升、消除省下的检查既减少了检查点，也减少了它们携带的指令。
- **运行时间没有可报告的加速**：`runtime_seconds` 这次为 0.060–0.110 s（上次 0.037–0.047 s），
  `run-log.md` 已写明这是单进程启动（ASan 初始化）主导、不是负载耗时；`max_rss_kb` 波动在 488 KB 内。
  本机 `perf_event_paranoid=2`，没有硬件计数器。这套数据能支持的说法是
  “**插桩检查点更少、代码略小**”，不是“程序跑得更快”。

## 3. D4：RE2 端到端（ASan 与 TSan）

`test-e2e/re2/build/re2-e2e.log`，`RE2_E2E_REBUILD=1`，`RUNS=1000`，`repeats=5`。
同一个 RE2（+Abseil）源树分别用 ASan、TSan 的 `-O2 -g` 编出 baseline / `MAIR=build` / `MAIR=1` 六个二进制。

| 指标 | ASan baseline | ASan build | ASan opt | TSan baseline | TSan build | TSan opt |
|---|---|---|---|---|---|---|
| instrumented check sites | 32,941 | 34,432 (+4.5%) | 30,077 (**−8.7%**) | 36,498 | 37,659 (+3.2%) | 31,095 (**−14.8%**) |
| text bytes | 5,374,749 | 5,422,161 | 5,333,313 | 4,045,752 | 4,053,208 | 4,014,608 |
| binary bytes | 19,081,464 | 19,152,648 | 18,902,152 | 16,483,088 | 16,518,904 | 16,449,448 |
| 运行时间 (s) | 0.428 | 0.399 | 0.330 | 1.334 | 1.343 | 1.377 |
| perf 硬件计数器 | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported |

![RE2 端到端检查点数](figures/d4-re2-e2e.svg)

说明：运行时间是 5 次重复的平均墙钟时间，差异在噪声范围内（TSan 的 opt 甚至略慢），
不作为收益证据；perf 计数器在这台机器上读不到。TSan 的检查点降幅（−14.8%）比 ASan（−8.7%）
更大，是因为 TSan 侧允许合并后的区间用一次 `__tsan_read_range` / `__tsan_write_range` 覆盖（B2），
而 ASan 侧 12 字节这类非 2 的幂区间要探首尾两次调用（A1/A5）。

## 4. 与旧数据的差异

2026-10-31 在 `20d059cb` 上测过一次（旧表见 `git show ad4dd7b2:evaluation/results/summary.csv`）。
在最终主干 `934f1812` 上重跑后：

- `instrumented_mops` **15 行逐行相同**，五包合计仍是 84,031 → 88,776 → 76,698；
- baseline 与 build 档的 text/binary 字节数完全相同，opt 档最多变动 352 字节 text、3.5 KB 二进制；
- D4 的 ASan 检查点数不变；TSan 因任务 8 的 memintrinsic interceptor 修复从 38,120 / 31,561 变为
  37,659 / 31,095，即 TSan 降幅从 −13.5% 更新为 **−14.8%**；
- 编译阶段 `-ftime-trace` 墙钟时间整体约为上次的 1.3–1.4 倍，属于这次机器更忙的环境差异。

## 5. CI 里跑了什么

`.github/workflows/build-test-on-pr.yml`（每次 PR，LLVM 15 与 22 两条腿）：

| 步骤 | LLVM 15 | LLVM 22 |
|---|---|---|
| `check-asan` / `check-tsan` / `check-msan` / `check-ubsan-only` / `check-xsan` | 跑 | 跑 |
| `check-mair`（178 gtest + 26 lit） | 跳过 | **跑** |
| `gate-mair`（`compare-checks.sh --fail-on-missing`） | 跳过 | **跑**（E8） |
| `gate-detection`（`run-detection.py`，26 次运行） | 跳过 | **跑**（本次新增） |

`forced-suite.sh`（整套 lit × 2，约 1 分钟）留在本地手动运行：它要跑完整的两套 lit，
对每个 PR 的预算不划算，且已知名单目前硬编码在脚本里。需要时手动执行
`test-e2e/regression/forced-suite.sh --suite all --build build-llvm22 --compare`。

另外，E6 修了两个此前从未运行过的 workflow（代码格式检查与发布），现在每个 PR 还会跑
`Check code formatting`。

## 6. 复现

```bash
cd ~/mair

# 1) 单测 + 图 IR lit + mair-* 端到端 lit
ninja -C build-llvm22 check-mair

# 2) 覆盖字节门禁（约 1.3 秒）
test-e2e/regression/compare-checks.sh --suite all --build build-llvm22 --fail-on-missing

# 3) 运行期检测（约 2 秒）
test-e2e/regression/detection/run-detection.py --build build-llvm22

# 4) 整套 ASan/TSan lit 强制 MAIR=1（约 1 分钟）
test-e2e/regression/forced-suite.sh --suite all --build build-llvm22 --compare

# 5) 五包三档扫描（重建约 8 分钟），结果写回 evaluation/results/
cd evaluation && python3 summarize.py --run --results results

# 6) RE2 端到端（ASan/TSan × 三档，约 1 分钟）
cd .. && RE2_E2E_REBUILD=1 \
  RE2_E2E_CC=$PWD/build-llvm22/xclang RE2_E2E_CXX=$PWD/build-llvm22/xclang++ \
  test-e2e/re2/run.sh
```

图表由 `docs/figures/gen_figures.py` 从 `summary.csv` 和 `re2-e2e.log` 生成（纯标准库，不需要 matplotlib）。

## 7. 限制（截至 `934f1812`）

| 限制 | 说明 |
|---|---|
| 只在 ASan / TSan 的 `llvm23` 后端 | LLVM 22+ 才编译 MAIR；MSan / UBSan 未接入；LLVM 15 腿不含 MAIR |
| 合并范围保守 | 只合并连续、可确定区间的观测；别名只认 MustAlias；不可归约环跳过整个函数；volatile / call-like / 原子性按配置回退传统插桩 |
| TSan 报告形态 | 强制 `MAIR=1` 下全库只剩 2 条 debug 列号差异（见 §1）；memintrinsic 保留 runtime interceptor，不再走 MAIR 合并，所以 `MAIR=1` 对 memcpy/memset 类访问的收益有限 |
| 合并后的源码位置 | 一次合并只有一个 `!dbg`，其余贡献位置只在图侧 dump（C5） |
| 评测口径 | 五包三档只做了 ASan；运行时间由进程启动主导、无 PMU；libc++ 缺失时用默认标准库链接；libpng 用本地 stand-in harness；libAFL 驱动由源码重建 |
| 并行测量噪声 | 墙钟时间类指标（运行时间、`-ftime-trace`）在同一台机器上波动可达 1.3 倍以上，只能看同一批运行内的档位对比；检查点数与字节数是确定性的 |
| 未证明 | `SPEC.md` 给出语义模型与每条变换的正确性义务，但不宣称已形式化证明；正确性证据是测试、门禁与运行期检测 |

