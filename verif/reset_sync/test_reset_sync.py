"""reset_sync block tests.

Checks: asynchronous assertion (no clock edge needed), synchronous release
after exactly STAGES edges, release only ever on a rising edge, and a short
glitch on rst_n still gives a full-length reset.
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from tbutil import param, CLK_NS


async def count_release(dut):
    """rst_n has just gone high. Count rising edges until rst falls; check it
    only changes right after an edge."""
    edges = 0
    while True:
        await RisingEdge(dut.clk)
        edges += 1
        before = int(dut.rst.value)
        await Timer(1, unit="ns")
        after = int(dut.rst.value)
        # stays stable between edges
        await Timer(CLK_NS // 2, unit="ns")
        assert int(dut.rst.value) == after, "rst changed between edges"
        if after == 0:
            return edges
        assert edges < 20, "reset never released"


@cocotb.test()
async def test_async_assert_without_clock(dut):
    """rst rises as soon as rst_n falls, even with no clock running."""
    dut.clk.value = 0
    dut.rst_n_async.value = 1
    await Timer(5, unit="ns")
    dut.rst_n_async.value = 0
    await Timer(1, unit="ns")
    assert int(dut.rst.value) == 1


@cocotb.test()
async def test_sync_release(dut):
    """rst is released on exactly the STAGES-th rising edge after rst_n rises."""
    S = param(dut, "STAGES")
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst_n_async.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    assert int(dut.rst.value) == 1
    dut.rst_n_async.value = 1
    assert await count_release(dut) == S


@cocotb.test()
async def test_assert_mid_cycle(dut):
    """Asserting mid-cycle while running takes effect before the next edge."""
    S = param(dut, "STAGES")
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst_n_async.value = 1
    for _ in range(S + 3):
        await RisingEdge(dut.clk)
    assert int(dut.rst.value) == 0
    await Timer(3, unit="ns")
    dut.rst_n_async.value = 0
    await Timer(1, unit="ns")
    assert int(dut.rst.value) == 1


@cocotb.test()
async def test_glitch_gives_full_reset(dut):
    """A 2 ns low glitch on rst_n still produces a reset of STAGES edges."""
    S = param(dut, "STAGES")
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst_n_async.value = 1
    for _ in range(S + 3):
        await RisingEdge(dut.clk)
    await Timer(2, unit="ns")
    dut.rst_n_async.value = 0
    await Timer(2, unit="ns")
    assert int(dut.rst.value) == 1
    dut.rst_n_async.value = 1
    assert await count_release(dut) == S
