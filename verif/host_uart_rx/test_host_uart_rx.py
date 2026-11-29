"""host_uart_rx block tests.

A background monitor records every data_valid / frame_err pulse and checks
each pulse lasts exactly one cycle. Stimulus is driven in real time (ps
resolution) so baud-rate error can be modelled.
"""
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from tbutil import param, seed_rng, start_clock, reset, tick, CLK_NS
from uart_model import uart_send


class Mon:
    def __init__(self, dut):
        self.dut = dut
        self.bytes = []
        self.errs = 0
        cocotb.start_soon(self.run())

    async def run(self):
        prev_v = prev_e = 0
        while True:
            await RisingEdge(self.dut.clk)
            await Timer(1, unit="ns")
            dv = int(self.dut.data_valid.value)
            fe = int(self.dut.frame_err.value)
            assert not (dv and prev_v), "data_valid longer than one cycle"
            assert not (fe and prev_e), "frame_err longer than one cycle"
            assert not (dv and fe)
            if dv:
                self.bytes.append(int(self.dut.data_out.value))
            if fe:
                self.errs += 1
            prev_v, prev_e = dv, fe


async def setup(dut):
    cpb = param(dut, "CLKS_PER_BIT")
    await start_clock(dut)
    dut.rx.value = 1
    dut.rst.value = 0
    await reset(dut)
    await tick(dut, 3)
    return cpb, cpb * CLK_NS, Mon(dut)


@cocotb.test()
async def test_all_byte_values(dut):
    """Every byte value 0..255 is received correctly, back to back."""
    cpb, bit, mon = await setup(dut)
    for b in range(256):
        await uart_send(dut.rx, b, bit)
    await tick(dut, 2 * cpb)
    assert mon.bytes == list(range(256))
    assert mon.errs == 0


@cocotb.test()
async def test_baud_error(dut):
    """Host clock off by -4%..+4% still decodes (centre sampling margin)."""
    cpb, bit, mon = await setup(dut)
    rng = seed_rng("baud")
    sent = []
    for err in (-0.04, -0.02, 0.0, 0.02, 0.04):
        for _ in range(20):
            b = rng.getrandbits(8)
            sent.append(b)
            await uart_send(dut.rx, b, bit * (1 + err))
    await tick(dut, 2 * cpb)
    assert mon.bytes == sent
    assert mon.errs == 0


@cocotb.test()
async def test_random_gaps(dut):
    """Random idle gaps (0 to 3 bit times) between bytes."""
    cpb, bit, mon = await setup(dut)
    rng = seed_rng("gaps")
    sent = []
    for _ in range(100):
        b = rng.getrandbits(8)
        sent.append(b)
        await uart_send(dut.rx, b, bit)
        await Timer(rng.randint(0, 3 * cpb * CLK_NS), unit="ns")
    await tick(dut, 2 * cpb)
    assert mon.bytes == sent


@cocotb.test()
async def test_glitch_rejected(dut):
    """A low pulse shorter than half a bit gives no byte and no error."""
    cpb, bit, mon = await setup(dut)
    for width in (1, cpb // 4, cpb // 2 - 2):
        dut.rx.value = 0
        await Timer(max(width, 1) * CLK_NS, unit="ns")
        dut.rx.value = 1
        await tick(dut, 12 * cpb)
    assert mon.bytes == [] and mon.errs == 0
    # receiver still works afterwards
    await uart_send(dut.rx, 0xA5, bit)
    await tick(dut, cpb)
    assert mon.bytes == [0xA5]


@cocotb.test()
async def test_framing_error(dut):
    """Stop bit low: frame_err pulse, no data_valid, data_out unchanged."""
    cpb, bit, mon = await setup(dut)
    await uart_send(dut.rx, 0x3C, bit)
    await tick(dut, cpb)
    assert mon.bytes == [0x3C]
    await uart_send(dut.rx, 0x81, bit, stop_level=0)
    await tick(dut, 2 * cpb)
    assert mon.errs == 1
    assert mon.bytes == [0x3C]
    assert int(dut.data_out.value) == 0x3C, "data_out must hold the last good byte"
    # recovers on the next good frame
    await uart_send(dut.rx, 0x7E, bit)
    await tick(dut, cpb)
    assert mon.bytes == [0x3C, 0x7E]


@cocotb.test()
async def test_break_condition(dut):
    """rx held low for 3 frame times: exactly one frame_err, no garbage byte when it ends."""
    cpb, bit, mon = await setup(dut)
    dut.rx.value = 0
    await tick(dut, 30 * cpb)
    dut.rx.value = 1
    await tick(dut, 12 * cpb)
    assert mon.bytes == []
    assert mon.errs == 1
    await uart_send(dut.rx, 0x55, bit)
    await tick(dut, cpb)
    assert mon.bytes == [0x55]


@cocotb.test()
async def test_reset_mid_frame(dut):
    """Reset in the middle of a frame drops it; the next frame is clean."""
    cpb, bit, mon = await setup(dut)
    task = cocotb.start_soon(uart_send(dut.rx, 0xFF, bit))
    await tick(dut, 4 * cpb)
    await reset(dut)
    await task
    await tick(dut, 2 * cpb)
    await uart_send(dut.rx, 0x12, bit)
    await tick(dut, cpb)
    assert mon.bytes == [0x12]
