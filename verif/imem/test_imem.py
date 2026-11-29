"""imem block tests: write/read every word, write enable, read is combinational,
read-during-write returns the old word until the edge, random traffic."""
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

from tbutil import param, seed_rng, start_clock, settle, tick


async def setup(dut):
    await start_clock(dut)
    dut.we.value = 0
    dut.waddr.value = 0
    dut.wdata.value = 0
    dut.raddr.value = 0
    await FallingEdge(dut.clk)
    return param(dut, "DEPTH"), param(dut, "WIDTH")


async def write(dut, a, d):
    dut.we.value, dut.waddr.value, dut.wdata.value = 1, a, d
    await tick(dut)
    dut.we.value = 0


@cocotb.test()
async def test_write_read_all(dut):
    """Write a unique pattern to every word, read all back."""
    depth, w = await setup(dut)
    pat = [(a * 0x9E37 + 0x1234) & ((1 << w) - 1) for a in range(depth)]
    for a in range(depth):
        await write(dut, a, pat[a])
    for a in range(depth):
        dut.raddr.value = a
        await settle()
        assert int(dut.rdata.value) == pat[a], f"addr {a}"


@cocotb.test()
async def test_we_low_does_not_write(dut):
    depth, w = await setup(dut)
    await write(dut, 5, 0x1111)
    dut.we.value, dut.waddr.value, dut.wdata.value = 0, 5, 0x2222
    await tick(dut)
    dut.raddr.value = 5
    await settle()
    assert int(dut.rdata.value) == 0x1111


@cocotb.test()
async def test_read_is_combinational(dut):
    """Changing raddr changes rdata in the same cycle (no clock edge)."""
    depth, w = await setup(dut)
    await write(dut, 1, 0xAAAA)
    await write(dut, 2, 0x5555)
    for a, exp in ((1, 0xAAAA), (2, 0x5555), (1, 0xAAAA)):
        dut.raddr.value = a
        await settle()
        assert int(dut.rdata.value) == exp


@cocotb.test()
async def test_read_during_write(dut):
    """Reading the address being written shows the old value until the edge."""
    depth, w = await setup(dut)
    await write(dut, 7, 0x0F0F)
    dut.raddr.value = 7
    dut.we.value, dut.waddr.value, dut.wdata.value = 1, 7, 0xF0F0
    await settle()
    assert int(dut.rdata.value) == 0x0F0F
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.we.value = 0
    assert int(dut.rdata.value) == 0xF0F0


@cocotb.test()
async def test_random(dut):
    depth, w = await setup(dut)
    rng = seed_rng("imem")
    model = {}
    for a in range(depth):
        model[a] = rng.getrandbits(w)
        await write(dut, a, model[a])
    for _ in range(3000):
        we = rng.random() < 0.5
        wa, wd, ra = rng.randrange(depth), rng.getrandbits(w), rng.randrange(depth)
        dut.we.value, dut.waddr.value, dut.wdata.value, dut.raddr.value = int(we), wa, wd, ra
        await settle()
        assert int(dut.rdata.value) == model[ra]
        if we:
            model[wa] = wd
        await tick(dut)
