"""host_uart_tx block tests.

tx is sampled every cycle and compared against the exact expected waveform
(CLKS_PER_BIT cycles per bit), so timing errors of a single cycle fail.
"""
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from tbutil import param, seed_rng, start_clock, reset, tick
from uart_model import decode_trace


def frame_wave(byte, cpb):
    bits = [0] + [(byte >> i) & 1 for i in range(8)] + [1]
    return [b for b in bits for _ in range(cpb)]


async def setup(dut):
    cpb = param(dut, "CLKS_PER_BIT")
    await start_clock(dut)
    dut.in_valid.value = 0
    dut.in_data.value = 0
    dut.rst.value = 0
    await reset(dut)
    return cpb


async def send_and_trace(dut, byte, cycles):
    """Present one byte (one-cycle valid), return tx/in_ready per cycle after the edge."""
    assert int(dut.in_ready.value) == 1
    dut.in_valid.value = 1
    dut.in_data.value = byte
    tx, rdy = [], []
    for k in range(cycles):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        tx.append(int(dut.tx.value))
        rdy.append(int(dut.in_ready.value))
        if k == 0:
            dut.in_valid.value = 0
    await FallingEdge(dut.clk)
    return tx, rdy


@cocotb.test()
async def test_idle_after_reset(dut):
    """tx idles high and in_ready is high after reset."""
    await setup(dut)
    for _ in range(5):
        assert int(dut.tx.value) == 1 and int(dut.in_ready.value) == 1
        await tick(dut)


@cocotb.test()
async def test_exact_waveform(dut):
    """Bit timing is exact and in_ready returns exactly at the end of the stop bit."""
    cpb = await setup(dut)
    for byte in (0x00, 0xFF, 0x55, 0xA5, 0x01, 0x80):
        tx, rdy = await send_and_trace(dut, byte, 10 * cpb + 3)
        assert tx[:10 * cpb] == frame_wave(byte, cpb), f"byte {byte:#04x}"
        assert tx[10 * cpb:] == [1, 1, 1]
        assert rdy[:10 * cpb - 1] == [0] * (10 * cpb - 1)
        assert rdy[10 * cpb - 1] == 1, "ready must rise at the end of the stop bit"


@cocotb.test()
async def test_all_bytes_back_to_back(dut):
    """in_valid held high: 256 bytes stream with no idle gap between frames."""
    cpb = await setup(dut)
    data = list(range(256))
    sent = []
    trace = []

    async def feeder():
        idx = 0
        while idx < len(data):
            dut.in_valid.value = 1
            dut.in_data.value = data[idx]
            await RisingEdge(dut.clk)
            if int(dut.in_ready.value) == 1:   # sampled at the edge: accepted
                sent.append(data[idx])
                idx += 1
            await FallingEdge(dut.clk)
        dut.in_valid.value = 0

    cocotb.start_soon(feeder())
    for _ in range(256 * 10 * cpb + 4 * cpb):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        trace.append(int(dut.tx.value))
    frames = decode_trace(trace, cpb)
    assert [f[1] for f in frames] == data
    assert all(f[2] for f in frames)
    starts = [f[0] for f in frames]
    gaps = {b - a for a, b in zip(starts, starts[1:])}
    assert gaps == {10 * cpb}, f"frame spacing {gaps}"


@cocotb.test()
async def test_valid_ignored_while_busy(dut):
    """New data offered while busy is not latched and does not corrupt the frame."""
    cpb = await setup(dut)
    rng = seed_rng("busy")
    dut.in_valid.value = 1
    dut.in_data.value = 0x3C
    await tick(dut)
    trace = []
    for _ in range(10 * cpb - 1):
        dut.in_data.value = rng.getrandbits(8)     # valid stays high? no: drop it
        dut.in_valid.value = 0 if int(dut.in_ready.value) else 1
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        trace.append(int(dut.tx.value))
        await FallingEdge(dut.clk)
    dut.in_valid.value = 0
    frames = decode_trace([0] + trace, cpb)
    assert frames[0][1] == 0x3C


@cocotb.test()
async def test_reset_mid_frame(dut):
    """Reset during a frame forces tx high and in_ready high on the next edge."""
    cpb = await setup(dut)
    dut.in_valid.value = 1
    dut.in_data.value = 0x00
    await tick(dut)
    dut.in_valid.value = 0
    await tick(dut, 3 * cpb)
    assert int(dut.tx.value) == 0
    await reset(dut, cycles=1)
    assert int(dut.tx.value) == 1 and int(dut.in_ready.value) == 1


@cocotb.test()
async def test_random_bytes_and_gaps(dut):
    """Random bytes with random idle gaps decode correctly."""
    cpb = await setup(dut)
    rng = seed_rng("rnd")
    for _ in range(40):
        b = rng.getrandbits(8)
        tx, _ = await send_and_trace(dut, b, 10 * cpb)
        assert tx == frame_wave(b, cpb)
        await tick(dut, rng.randint(0, 2 * cpb))
