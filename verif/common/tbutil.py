"""Small helpers shared by every block testbench.

Timing convention used everywhere:
  * Inputs are driven just after a falling edge.
  * Combinational outputs are checked just before the next rising edge
    (after `settle()`), registered outputs after that rising edge.
This keeps every check free of delta-cycle races.
"""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

CLK_NS = 10


def param(dut, name, default=None):
    """Read a Verilog parameter from the DUT, falling back to an env var / default."""
    env = os.environ.get(f"P_{name}")
    if env is not None:
        return int(env, 0)
    try:
        return int(getattr(dut, name).value)
    except Exception:  # noqa: BLE001 - simulator may not expose parameters
        if default is None:
            raise
        return default


def seed_rng(tag=""):
    """Deterministic per-test RNG. Set BB_SEED=<n> to run a different random
    stream (cocotb reserves RANDOM_SEED for itself)."""
    seed = int(os.environ.get("BB_SEED", "12345"))
    rng = random.Random(f"{seed}-{tag}")
    return rng


async def start_clock(dut, period_ns=CLK_NS):
    cocotb.start_soon(Clock(dut.clk, period_ns, unit="ns").start())
    await Timer(1, unit="ns")


async def settle():
    """Let combinational logic settle after driving inputs (mid low phase)."""
    await Timer(1, unit="ns")


async def tick(dut, n=1):
    """Advance n full cycles, ending at a falling edge (the drive point)."""
    for _ in range(n):
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)


async def reset(dut, cycles=2, name="rst"):
    """Synchronous active-high reset for `cycles` rising edges. Ends at a falling edge."""
    sig = getattr(dut, name)
    await FallingEdge(dut.clk)
    sig.value = 1
    for _ in range(cycles):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    sig.value = 0


def v(sig):
    """Integer value of a signal (raises if it has X/Z)."""
    return int(sig.value)


def bits_resolvable(sig):
    return sig.value.is_resolvable
