"""gpr_file block tests: reset to zero, write/read each register, read-before-write
(DEC semantics), out-of-range registers read 0 and ignore writes, random traffic."""
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

from tbutil import param, seed_rng, start_clock, settle, tick, reset


async def setup(dut):
    await start_clock(dut)
    dut.we.value, dut.addr.value, dut.wdata.value = 0, 0, 0
    dut.rst.value = 0
    await reset(dut)
    return param(dut, "NUM_REGS"), param(dut, "WIDTH")


def flat(dut, n, w):
    v = int(dut.regs_flat.value)
    return [(v >> (i * w)) & ((1 << w) - 1) for i in range(n)]


@cocotb.test()
async def test_reset_zero(dut):
    n, w = await setup(dut)
    for a in range(16):
        dut.addr.value = a
        await settle()
        assert int(dut.rdata.value) == 0
    assert flat(dut, n, w) == [0] * n


@cocotb.test()
async def test_each_register(dut):
    n, w = await setup(dut)
    for a in range(n):
        dut.addr.value, dut.we.value, dut.wdata.value = a, 1, (a * 37 + 5) & ((1 << w) - 1)
        await tick(dut)
    dut.we.value = 0
    assert flat(dut, n, w) == [(a * 37 + 5) & ((1 << w) - 1) for a in range(n)]


@cocotb.test()
async def test_read_before_write(dut):
    """rdata shows the old value in the write cycle: r <= r - 1 works."""
    n, w = await setup(dut)
    dut.addr.value, dut.we.value, dut.wdata.value = 3, 1, 10
    await tick(dut)
    for exp in range(10, 0, -1):
        await settle()
        assert int(dut.rdata.value) == exp
        dut.wdata.value = int(dut.rdata.value) - 1
        await tick(dut)
    dut.we.value = 0
    await settle()
    assert int(dut.rdata.value) == 0


@cocotb.test()
async def test_out_of_range(dut):
    """With NUM_REGS < 16, registers above the top read 0 and ignore writes."""
    n, w = await setup(dut)
    for a in range(n, 16):
        dut.addr.value, dut.we.value, dut.wdata.value = a, 1, 0x5A & ((1 << w) - 1)
        await tick(dut)
        dut.we.value = 0
        await settle()
        assert int(dut.rdata.value) == 0
    assert flat(dut, n, w) == [0] * n


@cocotb.test()
async def test_random(dut):
    n, w = await setup(dut)
    rng = seed_rng("gpr")
    model = [0] * n
    for _ in range(5000):
        a = rng.randrange(16)
        we = rng.random() < 0.5
        d = rng.getrandbits(w)
        dut.addr.value, dut.we.value, dut.wdata.value = a, int(we), d
        await settle()
        assert int(dut.rdata.value) == (model[a] if a < n else 0)
        if we and a < n:
            model[a] = d
        if rng.random() < 0.002:
            dut.rst.value = 1
            model = [0] * n
        await tick(dut)
        dut.rst.value = 0
    assert flat(dut, n, w) == model
