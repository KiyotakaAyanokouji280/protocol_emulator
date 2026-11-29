"""input_sync block tests.

Checks: reset value, exact STAGES-cycle latency on random data (inputs change
at random points inside the cycle, as a real async pin would), reset in the
middle of traffic, and that a pulse shorter than a cycle that misses the edge
never reaches the output.
"""
from collections import deque

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from tbutil import param, seed_rng, start_clock, CLK_NS


async def setup(dut):
    W = param(dut, "WIDTH")
    S = param(dut, "STAGES")
    R = param(dut, "RESET_VAL")
    await start_clock(dut)
    dut.async_in.value = 0
    dut.rst.value = 1
    for _ in range(S + 1):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    return W, S, R


@cocotb.test()
async def test_reset_value(dut):
    """During reset the output is RESET_VAL whatever the input does."""
    W, S, R = await setup(dut)
    rng = seed_rng("rv")
    for _ in range(10):
        dut.async_in.value = rng.getrandbits(W)
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        assert int(dut.sync_out.value) == R


@cocotb.test()
async def test_first_cycles_after_reset(dut):
    """For the first STAGES-1 cycles after release the output still shows RESET_VAL."""
    W, S, R = await setup(dut)
    val = (~R) & ((1 << W) - 1)
    dut.async_in.value = val
    dut.rst.value = 0
    outs = []
    for _ in range(S + 2):
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        outs.append(int(dut.sync_out.value))
    # edge 1 captures val into stage 0; it reaches the output after S edges
    assert outs[:S - 1] == [R] * (S - 1), outs
    assert outs[S - 1:] == [val] * (len(outs) - S + 1), outs


@cocotb.test()
async def test_latency_random(dut):
    """Output equals the input sampled exactly STAGES rising edges earlier."""
    W, S, R = await setup(dut)
    rng = seed_rng("lat")
    dut.rst.value = 0
    hist = deque([R] * S, maxlen=S)   # values captured at the last S edges
    for cyc in range(2000):
        # change the input at a random point in the cycle (not on an edge)
        await Timer(rng.randint(1, CLK_NS - 1), unit="ns")
        val = rng.getrandbits(W)
        dut.async_in.value = val
        await RisingEdge(dut.clk)
        hist.append(val)
        await Timer(1, unit="ns")
        assert int(dut.sync_out.value) == hist[0], f"cycle {cyc}"


@cocotb.test()
async def test_reset_mid_traffic(dut):
    """Asserting reset during traffic returns the output to RESET_VAL on the next edge."""
    W, S, R = await setup(dut)
    rng = seed_rng("mid")
    dut.rst.value = 0
    for _ in range(20):
        dut.async_in.value = rng.getrandbits(W)
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
    dut.rst.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    assert int(dut.sync_out.value) == R


@cocotb.test()
async def test_short_pulse_between_edges(dut):
    """A pulse that starts and ends between two edges is never seen."""
    W, S, R = await setup(dut)
    dut.rst.value = 0
    dut.async_in.value = 0
    for _ in range(S + 1):
        await RisingEdge(dut.clk)
    await Timer(2, unit="ns")
    dut.async_in.value = (1 << W) - 1
    await Timer(3, unit="ns")
    dut.async_in.value = 0
    for _ in range(S + 2):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        assert int(dut.sync_out.value) == 0
