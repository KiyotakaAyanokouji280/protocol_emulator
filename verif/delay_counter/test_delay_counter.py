"""delay_counter block tests.

The DUT is driven exactly like the core drives it: en stays high until done,
then (optionally) drops. The number of cycles from the first en cycle to the
done cycle, inclusive, must be max(n, 2).
"""
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

from tbutil import param, seed_rng, start_clock, settle, tick, reset


async def setup(dut):
    await start_clock(dut)
    dut.en.value, dut.n.value = 0, 0
    dut.rst.value = 0
    await reset(dut)
    return param(dut, "W")


async def run_delay(dut, n, limit=10000):
    """Hold en high until done; return the number of cycles it took."""
    dut.en.value, dut.n.value = 1, n
    cycles = 0
    while True:
        await settle()
        cycles += 1
        done = int(dut.done.value)
        await tick(dut)
        if done:
            return cycles
        assert cycles < limit


@cocotb.test()
async def test_exact_lengths(dut):
    """n = 0,1,2,3,4,5,10,100,255 and the maximum take exactly max(n, 2) cycles."""
    w = await setup(dut)
    for n in sorted({n for n in (0, 1, 2, 3, 4, 5, 10, 100, 255) if n < (1 << w)} | {(1 << w) - 1}):
        got = await run_delay(dut, n)
        dut.en.value = 0
        await tick(dut)
        assert got == max(n, 2), f"DELAY {n}: {got} cycles"


@cocotb.test()
async def test_back_to_back(dut):
    """en never drops between delays: each one still has its exact length."""
    w = await setup(dut)
    rng = seed_rng("b2b")
    top = min(40, 1 << w)
    seq = [0, 1, 2, 3, 2, 7, 1, 1, 5] + [rng.randrange(top) for _ in range(50)]
    for n in seq:
        got = await run_delay(dut, n)
        assert got == max(n, 2), f"DELAY {n}: {got} cycles"


@cocotb.test()
async def test_done_only_when_enabled(dut):
    """done is never high while en is low."""
    w = await setup(dut)
    dut.en.value, dut.n.value = 0, 3
    for _ in range(10):
        await settle()
        assert int(dut.done.value) == 0
        await tick(dut)


@cocotb.test()
async def test_abort_restarts(dut):
    """Dropping en mid-count abandons it; the next DELAY starts from scratch."""
    w = await setup(dut)
    big = min(20, (1 << w) - 1)
    dut.en.value, dut.n.value = 1, big
    await tick(dut, big // 2)
    dut.en.value = 0
    await tick(dut)
    assert await run_delay(dut, big) == big
    dut.en.value = 0
    await tick(dut)
    # reset mid-count behaves the same way
    dut.en.value, dut.n.value = 1, 9
    await tick(dut, 4)
    dut.rst.value = 1
    await tick(dut)
    dut.rst.value = 0
    assert await run_delay(dut, 9) == 9
