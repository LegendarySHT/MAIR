#!/usr/bin/env python3
"""Runtime detection regression for MAIR: does a MAIR=1 build still report?

compare-checks.sh counts the checks a build emits and forced-suite.sh runs
the whole lit suites; neither runs a program that reports. This script does:
every sample is compiled twice with the same flags, once with MAIR unset and
once with MAIR=1, then run in its clean mode (must stay quiet) and its failing
mode (must report the expected sanitizer class).

MAIR may widen the reported access (4 -> 12 bytes) and change stack frames; it
must not turn a report into silence or a clean run into a report.

Usage:
  test-e2e/regression/detection/run-detection.py [--build DIR] [--out DIR]
                                                 [--only NAME] [--verbose]
                                                 [--extra-flag FLAG ...]
                                                 [--self-test]

Exit codes: 0 all checks agree, 1 a mismatch, 2 missing compiler.
"""
import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
DEFAULT_BUILD = os.path.join(REPO, "build-llvm22")
DEFAULT_OUT = os.path.join(REPO, "test-e2e", "regression", "build", "detection")

# A sample is one source file plus the modes it is run in. A mode is
# (name, argv tail, expected sanitizer class or None for clean). Only the
# "Sanitizer: <class>" line is matched, so a missing report can never be
# confused with the report the sample expects.
SAMPLES = [
    dict(
        name="asan_struct",
        source="asan_struct.cpp",
        compiler="clang++",
        flags=["-asan", "-O1", "-g", "-mllvm", "-asan-opt=false"],
        modes=[
            ("ok", [], None),
            ("uaf", ["uaf"], "heap-use-after-free"),
            ("heap-read", ["heap-read"], "heap-buffer-overflow"),
            ("heap-write", ["heap-write"], "heap-buffer-overflow"),
            ("small-read", ["small-read"], "heap-buffer-overflow"),
        ],
        note="three adjacent 4-byte fields merge into one 12-byte check under "
        "MAIR=1; the class stays, the reported width grows 4 -> 12",
    ),
    dict(
        name="asan_stack",
        source="asan_stack.c",
        compiler="clang",
        flags=["-asan", "-O1", "-g", "-mllvm", "-asan-opt=false"],
        modes=[
            ("clean", [], None),
            ("overflow", ["overflow"], "heap-buffer-overflow"),
        ],
        note="single 4-byte load at the end of a 4-byte object; nothing to merge",
    ),
    dict(
        name="asan_aligned",
        source="asan_aligned.cpp",
        compiler="clang++",
        flags=["-asan", "-O1", "-g", "-mllvm", "-asan-opt=false"],
        modes=[
            ("ok", [], None),
            ("tail", ["tail"], None),
        ],
        note="an 8-aligned int followed by a 4-aligned int; under MAIR the pair "
        "is one 8-byte read at 4-byte alignment; both modes stay clean",
    ),
    dict(
        name="tsan_plain",
        source="tsan_plain.cpp",
        compiler="clang++",
        flags=["-tsan", "-O1", "-g", "-pthread"],
        modes=[
            ("ok", [], None),
            ("race", ["race"], "data race"),
        ],
        note="plain global write/write race between two threads",
    ),
    dict(
        name="tsan_range",
        source="tsan_range.cpp",
        compiler="clang++",
        flags=["-tsan", "-O1", "-g", "-pthread"],
        modes=[
            ("ok", [], None),
            ("race", ["race"], "data race"),
        ],
        note="the raced reads go through a merged MAIR range; the race must "
        "still be reported and the reader side widens 4 -> 8",
        # TSan prints one block per racing byte; the reader side shows as
        # "Previous read of size N" or "Read of size N". With MAIR the first
        # shadow granule of the merged read shows 8, a byte outside the check
        # shows 4. Which one comes first depends on the schedule, so width is
        # judged over several runs: base only ever 4, mair1 sees 8 at least
        # once. The plain TSan sample has no width rule.
        widths=dict(
            regex=r"(?:Previous r|^  R)ead of size (\d+)", other_ok="4", mair1_seen="8"
        ),
        repeats=4,
    ),
]


def report_class(stderr):
    """Return (class, width line) from sanitizer stderr, or ('', '')."""
    cls = ""
    width = ""
    for line in stderr.splitlines():
        if not cls and "AddressSanitizer: " in line:
            cls = line.split("AddressSanitizer: ", 1)[1].split(" on address", 1)[0]
        if not cls and "ThreadSanitizer: " in line:
            cls = line.split("(pid=", 1)[0].strip()
        if not width and " of size " in line:
            width = line.strip().split(" at 0x")[0]
    return cls.strip(), width


EXTRA_FLAGS = []


def read_widths(stderr, regex):
    """Distinct sizes matched by regex in stderr, sorted as strings."""
    return sorted(set(re.findall(regex, stderr, flags=re.M)))


def width_problem(rule, mair, seen):
    """Judge the read widths collected over all runs of one mode.

    seen holds one width list per run. The baseline may only show the
    baseline width; MAIR=1 may show that or the merged width, and must show
    the merged width at least once. Returns None when the runs are fine.
    """
    if not rule:
        return None
    allowed = set([rule["other_ok"], rule["mair1_seen"]])
    union = set()
    for sizes in seen:
        union.update(sizes)
    stray = sorted(union - allowed)
    if stray:
        return "unexpected read widths " + ",".join(stray)
    if not seen or not all(seen):
        return "no read width in report"
    if mair and rule["mair1_seen"] not in union:
        return "MAIR=1 never showed the %s-byte read" % rule["mair1_seen"]
    if not mair and rule["mair1_seen"] in union:
        return "baseline showed the %s-byte read" % rule["mair1_seen"]
    return None


def base_env():
    # Keep the sanitizer runtime out of the caller's environment (an ambient
    # ASAN_OPTIONS would otherwise be able to change the report format).
    return {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}


def compile_sample(sample, build_dir, out_dir, mair):
    compiler = os.path.join(
        build_dir, "xclang" if sample["compiler"] == "clang" else "xclang++"
    )
    exe = os.path.join(out_dir, "%s.%s" % (sample["name"], "mair1" if mair else "base"))
    env = base_env()
    if mair:
        env["MAIR"] = "1"
    cmd = (
        [compiler]
        + sample["flags"]
        + list(EXTRA_FLAGS)
        + [os.path.join(HERE, sample["source"]), "-o", exe]
    )
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if proc.returncode != 0 or not os.path.isfile(exe):
        return None, proc.stderr.decode("utf-8", "replace")
    return exe, ""


def run(exe, argv_tail, mair):
    env = base_env()
    if mair:
        env["MAIR"] = "1"
    proc = subprocess.run(
        [exe] + argv_tail,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=120,
    )
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    cls, width = report_class(err)
    return proc.returncode, out, err, cls, width


def judge(expect_class, code, cls):
    problems = []
    if expect_class is None:
        if cls:
            problems.append("unexpected report: %s" % cls)
        if code != 0:
            problems.append("clean run exited %d" % code)
    else:
        if not cls:
            problems.append("no report (exit %d)" % code)
        elif expect_class not in cls:
            problems.append("reported %r, wanted %r" % (cls, expect_class))
        if code == 0:
            problems.append("reported but exit status 0")
    return problems


def self_test(samples):
    """The classifier itself must fail closed when a report is missing or wrong."""
    cases = [
        (
            "clean run that reported",
            (
                None,
                None,
                1,
                "ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\nREAD of size 4 at 0x1\n",
            ),
            True,
        ),
        ("clean run that exited non-zero", (None, None, 2, ""), True),
        ("error with empty stderr", ("heap-buffer-overflow", None, 1, ""), True),
        (
            "error with wrong class",
            (
                "heap-buffer-overflow",
                None,
                1,
                "ERROR: AddressSanitizer: stack-buffer-overflow on address 0x1\n",
            ),
            True,
        ),
        (
            "error reported but exit 0",
            (
                "heap-buffer-overflow",
                None,
                0,
                "ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\n",
            ),
            True,
        ),
        (
            "error as expected",
            (
                "heap-buffer-overflow",
                None,
                1,
                "ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\n",
            ),
            False,
        ),
    ]
    bad = 0
    for name, (expect, _, code, err), want in cases:
        cls, _ = report_class(err)
        got = bool(judge(expect, code, cls))
        if got != want:
            bad += 1
            print("self-test %s: got %s, wanted %s" % (name, got, want))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--build", default=DEFAULT_BUILD)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--only", default=None)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="only exercise the report classifier on canned outputs",
    )
    ap.add_argument(
        "--extra-flag",
        action="append",
        default=[],
        metavar="FLAG",
        help="extra compiler flag appended to both builds, e.g. "
        "-mllvm -asan-instrument-writes=false for a negative control",
    )
    args = ap.parse_args(argv)

    EXTRA_FLAGS[:] = args.extra_flag
    build_dir = os.path.abspath(args.build)
    if not os.path.isfile(os.path.join(build_dir, "xclang++")):
        print("xclang++ not found under %s" % build_dir, file=sys.stderr)
        return 2
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    failures = 0
    checked = 0
    if args.self_test:
        failures += self_test(SAMPLES)
        print("classifier self-test: %s" % ("ok" if not failures else "FAILED"))
        return 1 if failures else 0
    for sample in SAMPLES:
        if args.only and sample["name"] != args.only:
            continue
        print("==", sample["name"], "--", sample["note"])
        exes = {}
        for mair in (False, True):
            exe, err = compile_sample(sample, build_dir, out_dir, mair)
            label = "MAIR=1" if mair else "baseline"
            if exe is None:
                print(
                    "  %-7s FAIL: compile failed\n%s"
                    % (label, "\n".join(err.splitlines()[:12]))
                )
                failures += 1
            exes[mair] = exe
        if None in exes.values():
            continue
        for name, argv_tail, expect in sample["modes"]:
            columns = []
            seen = {}
            for mair in (False, True):
                code, out, err, cls, width = run(exes[mair], argv_tail, mair)
                problems = judge(expect, code, cls)
                rule = sample.get("widths")
                sizes = read_widths(err, rule["regex"]) if rule and cls else []
                if sizes:
                    seen.setdefault(mair, []).append(sizes)
                if args.verbose or problems:
                    with open(
                        os.path.join(
                            out_dir,
                            "%s.%s.%s.txt"
                            % (sample["name"], name, "mair1" if mair else "base"),
                        ),
                        "w",
                    ) as fh:
                        fh.write(err)
                if cls:
                    shown = cls if len(cls) < 90 else cls[:90]
                    detail = shown
                else:
                    detail = "clean, exit %d" % code
                if width:
                    detail += " | " + width
                if sizes:
                    detail += " | read widths " + ",".join(sizes)
                if problems:
                    detail += " | " + "; ".join(problems)
                columns.append(("ok" if not problems else "FAIL", detail))
                failures += bool(problems)
                checked += 1
            if expect is not None and sample.get("widths") and all(columns):
                # extra runs: which read width comes first depends on the
                # thread schedule
                rule = sample["widths"]
                for mair in (False, True):
                    for _ in range(sample["repeats"] - 1):
                        code, out, err, cls, width = run(exes[mair], argv_tail, mair)
                        if cls:
                            seen.setdefault(mair, []).append(
                                read_widths(err, rule["regex"])
                            )
                for mair in (False, True):
                    wp = width_problem(rule, mair, seen.get(mair, []))
                    if wp:
                        col = columns[1 if mair else 0]
                        columns[1 if mair else 0] = (col[0], col[1] + " | " + wp)
                        failures += 1
            print("  %-11s base: %-4s %s" % (name, columns[0][0], columns[0][1]))
            print("  %-11s mair: %-4s %s" % (name, columns[1][0], columns[1][1]))
    print()
    if failures:
        print("detection gate: FAILED (%d of %d runs disagree)" % (failures, checked))
        return 1
    print("detection gate: passed (%d runs)" % checked)
    return 0


if __name__ == "__main__":
    sys.exit(main())
