#!/usr/bin/env python3
"""Regression: every block testbench x every parameter set, plus the chip
tests in ../test.

    python3 verif/run_all.py        # full regression (~2.5 min, parallel)
    python3 verif/run_all.py --full       # also the slow 434-cycles-per-bit UART runs
    python3 verif/run_all.py fifo bb_core # only these blocks
    python3 verif/run_all.py --netlist    # also the chip tests on the synthesized netlist
    BB_SEED=7 python3 verif/run_all.py    # different random stream
    -j N                            # parallel jobs (default: CPU count)

Each (block, params) run gets its own build directory and results file, so
runs can go in parallel. Exit status is non-zero if anything fails.
"""
import argparse
import hashlib
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.abspath(__file__))          # verif/
TB = ROOT
REPO = os.path.dirname(ROOT)
CHIP_TEST_DIR = os.path.join(REPO, "test")

# block -> list of PARAMS strings (first is the default configuration)
MATRIX = {
    "input_sync":    ["WIDTH=8 STAGES=2 RESET_VAL=165", "WIDTH=1 STAGES=3 RESET_VAL=1", "WIDTH=7 STAGES=2 RESET_VAL=0"],
    "reset_sync":    ["STAGES=2", "STAGES=3"],
    "host_uart_rx":  ["CLKS_PER_BIT=16", "CLKS_PER_BIT=15", "CLKS_PER_BIT=7"],
    "host_uart_tx":  ["CLKS_PER_BIT=16", "CLKS_PER_BIT=7"],
    "fifo":          ["DEPTH_LOG2=3 WIDTH=8 TXN=1", "DEPTH_LOG2=3 WIDTH=8 TXN=0",
                      "DEPTH_LOG2=1 WIDTH=8 TXN=1", "DEPTH_LOG2=4 WIDTH=5 TXN=0",
                      "DEPTH_LOG2=4 WIDTH=8 TXN=1"],
    "imem":          ["DEPTH=64 WIDTH=16", "DEPTH=32 WIDTH=16"],
    "gpr_file":      ["NUM_REGS=16 WIDTH=8", "NUM_REGS=4 WIDTH=8"],
    "delay_counter": ["W=12", "W=4"],
    "shift_reg":     ["W=8", "W=4"],
    "pin_io":        ["N_BIDIR=8 N_OUT=7 N_IN=7", "N_BIDIR=4 N_OUT=3 N_IN=2"],
    "config_regs":   ["N_BIDIR=8 N_OUT=7 PROG_DEPTH=64", "N_BIDIR=4 N_OUT=3 PROG_DEPTH=32"],
    "frame_rx":      ["TIMEOUT_CYCLES=64", "TIMEOUT_CYCLES=200"],
    "frame_tx":      [""],
    "cmd_ctrl":      ["PROG_DEPTH=64 FIFO_LOG2=3", "PROG_DEPTH=32 FIFO_LOG2=2"],
    "bb_core":       ["PROG_DEPTH=64 NUM_REGS=16 FIFO_LOG2=3",
                      "PROG_DEPTH=32 NUM_REGS=4 FIFO_LOG2=2"],
    # chip level (tt_um_kiyotakaayanokouji280_protocol_emulator through its pins)
    "top":           ["CLKS_PER_BIT=8 TIMEOUT_CYCLES=2000",
                      "CLKS_PER_BIT=13 TIMEOUT_CYCLES=3000"],
}
FULL_ONLY = {
    "host_uart_rx": ["CLKS_PER_BIT=434"],
    "host_uart_tx": ["CLKS_PER_BIT=434"],
}


def run_one(block, params, extra=()):
    tag = hashlib.md5((params + " ".join(extra)).encode()).hexdigest()[:8]
    results = f"results_{tag}.xml"
    cmd = ["make", "-s", f"PARAMS={params}", f"SIM_BUILD=sim_build/{tag}",
           f"COCOTB_RESULTS_FILE={results}", *extra]
    t0 = time.time()
    cwd = CHIP_TEST_DIR if block == "top" else os.path.join(TB, block)
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    dt = time.time() - t0
    path = os.path.join(cwd, results)
    tests, fails = 0, []
    if os.path.exists(path):
        for tc in ET.parse(path).getroot().iter("testcase"):
            tests += 1
            if tc.find("failure") is not None or tc.find("error") is not None:
                fails.append(tc.get("name"))
        os.remove(path)
    ok = tests > 0 and not fails
    log = None
    if not ok:
        log = os.path.join(cwd, f"fail_{tag}.log")
        with open(log, "w") as f:
            f.write(p.stdout + p.stderr)
    label = params + (" [netlist]" if extra else "")
    return block, label, tests, fails, dt, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("blocks", nargs="*")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--netlist", action="store_true")
    ap.add_argument("-j", type=int, default=os.cpu_count() or 4)
    a = ap.parse_args()
    jobs = []
    for b, plist in MATRIX.items():
        if a.blocks and b not in a.blocks:
            continue
        for p in plist + (FULL_ONLY.get(b, []) if a.full else []):
            jobs.append((b, p, ()))
    if a.netlist and (not a.blocks or "top" in a.blocks):
        subprocess.run([os.path.join(REPO, "synth", "netlist.sh"), "8", "2000"], check=True)
        jobs.append(("top", "CLKS_PER_BIT=8 TIMEOUT_CYCLES=2000", ("NETLIST=1",)))
    t0 = time.time()
    with ThreadPoolExecutor(a.j) as ex:
        # longest jobs first so the wall time is bounded by the chip tests
        order = sorted(jobs, key=lambda j: j[0] != "top")
        res = list(ex.map(lambda j: run_one(*j), order))
    total = passed = 0
    bad = []
    print(f"\n{'block':<15} {'params':<46} {'tests':>5}  result   time")
    print("-" * 80)
    for b, p, n, fails, dt, log in res:
        total += n
        passed += n - len(fails)
        ok = n > 0 and not fails
        status = "PASS" if ok else ("NO RUN" if n == 0 else f"FAIL {len(fails)}")
        print(f"{b:<15} {p or '(defaults)':<46} {n:>5}  {status:<8} {dt:5.1f}s")
        if not ok:
            bad.append((b, p, fails, log))
    print("-" * 80)
    print(f"{len(jobs)} configurations, {total} test runs, {passed} passed, "
          f"{total - passed} failed, {time.time() - t0:.0f}s wall "
          f"(seed {os.environ.get('BB_SEED', '12345')})")
    for b, p, fails, log in bad:
        print(f"  FAILED {b} [{p}]: {fails or 'build/run error'} -> {log}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
