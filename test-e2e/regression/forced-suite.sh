#!/bin/bash
# Forced-MAIR whole-suite regression.
#
# Runs the full ASan and TSan lit suites twice: once with MAIR left unset
# (baseline) and once with MAIR=1 added to every test's environment, then
# compares the two runs test by test.
#
#   forced-suite.sh [--suite asan|tsan|all] [--build DIR] [--out DIR]
#                   [--jobs N] [--lit PATH] [--compare]
#
# Why this exists: docs/MAIR.md says forcing MAIR=1 over the whole TSan suite
# leaves 8 known report-shape differences and nothing else, and that ASan is
# clean. `compare-checks.sh` only looks at the mair-* samples, and
# check-asan/check-tsan never set MAIR, so nothing checked that claim across
# the whole suite before.
#
# How MAIR=1 reaches the compiler: lit builds each test's environment from
# config.environment (lit/TestingConfig.py) and does not pass MAIR through,
# so `MAIR=1 lit ...` on the command line is dropped before the test shell
# runs. The variable has to be added to the generated lit.site.cfg.py of the
# suite. Those files are build artifacts, not sources: this script saves the
# exact original bytes, appends the line, and restores the original from a
# trap, so the build tree is left as it was found.
#
# A test that sets `env -u MAIR` or `env MAIR=1` on its own RUN line keeps
# doing so; the line only changes the inherited environment.
#
# Output: one JSON report per (suite, tier) under --out, and a summary table
# on stdout. The comparison is between the two reports of the same run, so a
# test this host cannot run shows as unresolved on both sides and is not
# reported as a MAIR difference.
#
# Known differences under MAIR=1 (see docs/mair-tsan-known-diffs.md):
#   ThreadSanitizer-x86_64 :: TestCases/Linux/double_race.cpp
#   ThreadSanitizer-x86_64 :: TestCases/inlined_memcpy_race.cpp
#   ThreadSanitizer-x86_64 :: TestCases/inlined_memcpy_race2.cpp
#   ThreadSanitizer-x86_64 :: TestCases/memcmp_race.cpp
#   ThreadSanitizer-x86_64 :: TestCases/memcpy_race.cpp
#   ThreadSanitizer-x86_64 :: TestCases/signal_thread_sigctx_race.cpp
#   ThreadSanitizer-x86_64 :: TestCases/simple_stack.c
#   ThreadSanitizer-x86_64 :: TestCases/simple_stack2.cpp
#
# Exit status: 0 when the run completed and, with --compare, every failure
# under MAIR=1 is in the known list; 1 when --compare finds anything else;
# 2 on usage error, missing tools, or a build tree without the suites.
#
set -euo pipefail
shopt -s nullglob

SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
REPO_DIR=$(cd -- "$SCRIPT_DIR/../.." && pwd)

SUITE=all
BUILD_DIR=${MAIR_BUILD:-}
OUT_DIR=
JOBS=$(nproc 2>/dev/null || echo 8)
LIT_BIN=${LIT:-}
COMPARE=0

usage() {
  sed -n '8,12p' "$0" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --suite) SUITE=${2:-}; shift 2 || usage ;;
    --build) BUILD_DIR=${2:-}; shift 2 || usage ;;
    --out) OUT_DIR=${2:-}; shift 2 || usage ;;
    --jobs) JOBS=${2:-}; shift 2 || usage ;;
    --lit) LIT_BIN=${2:-}; shift 2 || usage ;;
    --compare) COMPARE=1; shift ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $1" >&2; usage ;;
  esac
done

case "$SUITE" in
  asan|tsan|all) ;;
  *) echo "unknown suite: $SUITE (expected asan, tsan or all)" >&2; exit 2 ;;
esac

if [[ -z "$BUILD_DIR" ]]; then
  for candidate in build-llvm22 build; do
    if [[ -x "$REPO_DIR/$candidate/xclang++" ]]; then
      BUILD_DIR=$REPO_DIR/$candidate
      break
    fi
  done
fi
if [[ ! -x "$BUILD_DIR/xclang++" ]]; then
  echo "xclang++ not found under '$BUILD_DIR'; pass --build DIR or set MAIR_BUILD" >&2
  exit 2
fi
BUILD_DIR=$(cd -- "$BUILD_DIR" && pwd)

if [[ -z "$LIT_BIN" ]]; then
  for candidate in "$BUILD_DIR/src/runtime/bin/llvm-lit" /usr/lib/llvm-22/bin/lit \
                   "$(command -v lit 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      LIT_BIN=$candidate
      break
    fi
  done
fi
if [[ -z "$LIT_BIN" || ! -x "$LIT_BIN" ]]; then
  echo "no lit found; pass --lit PATH" >&2
  exit 2
fi

if [[ -z "$OUT_DIR" ]]; then
  OUT_DIR=$BUILD_DIR/forced-mair
fi
mkdir -p "$OUT_DIR"
OUT_DIR=$(cd -- "$OUT_DIR" && pwd)

# Suite -> build-tree test root. The names differ per sanitizer (see
# docs/MAIR.md section 5): asan is X86_64LinuxConfig, tsan is X86_64Config.
suite_root() { # $1: suite
  case "$1" in
    asan) echo "$BUILD_DIR/test/asan/X86_64LinuxConfig" ;;
    tsan) echo "$BUILD_DIR/test/tsan/X86_64Config" ;;
  esac
}

SITE_FILES=()
restore_site_files() {
  local saved="$1"
  local i
  for ((i = 0; i < ${#SITE_FILES[@]}; i++)); do
    if [[ -f "$saved/site.$i.orig" ]]; then
      cp -p "$saved/site.$i.orig" "${SITE_FILES[$i]}"
    fi
  done
}
cleanup() {
  restore_site_files "$OUT_DIR/.saved" || true
  rm -rf "$OUT_DIR/.saved"
}
trap cleanup EXIT INT TERM

# Snapshot every site config this run may touch before anything changes.
mkdir -p "$OUT_DIR/.saved"
for s in asan tsan; do
  r=$(suite_root "$s")
  if [[ -f "$r/lit.site.cfg.py" ]]; then
    cp -p "$r/lit.site.cfg.py" "$OUT_DIR/.saved/site.${#SITE_FILES[@]}.orig"
    SITE_FILES+=("$r/lit.site.cfg.py")
  fi
done

has_mair_line() { # $1: site cfg
  grep -q '^config\.environment\["MAIR"\] = "1"$' "$1"
}

set_mair_line() { # $1: site cfg, $2: 1|0
  local cfg=$1 on=$2
  if [[ "$on" == 1 ]]; then
    if ! has_mair_line "$cfg"; then
      printf '\nconfig.environment["MAIR"] = "1"\n' >> "$cfg"
    fi
  else
    if has_mair_line "$cfg"; then
      sed -i '/^config\.environment\["MAIR"\] = "1"$/d' "$cfg"
    fi
  fi
}

# Run one suite at one tier. $1: suite, $2: base|mair1
run_tier() {
  local suite=$1 tier=$2
  local root cfg
  root=$(suite_root "$suite")
  cfg="$root/lit.site.cfg.py"
  if [[ ! -f "$cfg" ]]; then
    echo "missing $cfg" >&2
    return 2
  fi
  if [[ "$tier" == mair1 ]]; then
    set_mair_line "$cfg" 1
  else
    set_mair_line "$cfg" 0
  fi
  local json="$OUT_DIR/${suite}-${tier}.json"
  local log="$OUT_DIR/${suite}-${tier}.log"
  # -q: the summary and failures are what matters; the per-test commands stay
  # in the JSON report's output field.
  "$LIT_BIN" -q --no-progress-bar -j "$JOBS" -o "$json" "$root" \
    >"$log" 2>&1 || true
  set_mair_line "$cfg" 0
}

SUITES=()
case "$SUITE" in
  all) SUITES=(asan tsan) ;;
  *) SUITES=("$SUITE") ;;
esac

for s in "${SUITES[@]}"; do
  for t in base mair1; do
    echo "running $s/$t ..." >&2
    run_tier "$s" "$t" || exit 2
  done
done

# Summarise and compare. The JSON report is lit's own -o format:
# ~/.py {"tests": [{"name", "code", "output", ...}]}.
PYTHON=${PYTHON:-$(command -v python3 || true)}
if [[ -z "$PYTHON" ]]; then
  echo "python3 not found; set PYTHON" >&2
  exit 2
fi

"$PYTHON" - "$OUT_DIR" "$COMPARE" "${SUITES[@]}" <<'PYEOF'
import json
import os
import sys

out_dir = sys.argv[1]
compare = sys.argv[2] == "1"
suites = sys.argv[3:]

KNOWN_TSAN = {
    "ThreadSanitizer-x86_64 :: TestCases/Linux/double_race.cpp",
    "ThreadSanitizer-x86_64 :: TestCases/inlined_memcpy_race.cpp",
    "ThreadSanitizer-x86_64 :: TestCases/inlined_memcpy_race2.cpp",
    "ThreadSanitizer-x86_64 :: TestCases/memcmp_race.cpp",
    "ThreadSanitizer-x86_64 :: TestCases/memcpy_race.cpp",
    "ThreadSanitizer-x86_64 :: TestCases/signal_thread_sigctx_race.cpp",
    "ThreadSanitizer-x86_64 :: TestCases/simple_stack.c",
    "ThreadSanitizer-x86_64 :: TestCases/simple_stack2.cpp",
}

FAILING = {"FAIL", "XPASS", "TIMEOUT", "UNRESOLVED"}

def load(suite, tier):
    path = os.path.join(out_dir, "%s-%s.json" % (suite, tier))
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {t["name"]: t for t in data["tests"]}

def counts(tests):
    c = {}
    for t in tests.values():
        c[t["code"]] = c.get(t["code"], 0) + 1
    return c

unexpected_any = False
for suite in suites:
    base = load(suite, "base")
    mair = load(suite, "mair1")
    cb, cm = counts(base), counts(mair)
    print("%s: %d tests  base=%s  mair1=%s" % (
        suite, len(base),
        " ".join("%s:%d" % kv for kv in sorted(cb.items())),
        " ".join("%s:%d" % kv for kv in sorted(cm.items()))))
    # A test is a MAIR difference when it fails under MAIR=1 and did not fail
    # under the baseline of the same run. Tests that already fail without MAIR
    # on this host are reported for information, not counted.
    base_fail = {n for n, t in base.items() if t["code"] in FAILING}
    mair_fail = {n for n, t in mair.items() if t["code"] in FAILING}
    new = sorted(mair_fail - base_fail)
    known = KNOWN_TSAN if suite == "tsan" else set()
    unexpected = [n for n in new if n not in known]
    if new:
        print("  new failures under MAIR=1 (%d):" % len(new))
        for n in new:
            print("    %s%s" % (n, "" if n in known else "   <-- UNEXPECTED"))
    else:
        print("  no new failures under MAIR=1")
    if base_fail:
        print("  already failing without MAIR on this host: %s" % ", ".join(sorted(base_fail)))
    if compare and unexpected:
        unexpected_any = True
        print("  %s: %d unexpected failure(s)" % (suite, len(unexpected)))
    elif compare:
        print("  %s: matches the known list" % suite)

sys.exit(1 if unexpected_any else 0)
PYEOF