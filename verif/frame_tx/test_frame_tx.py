"""frame_tx block tests.

A sink coroutine plays the UART TX: it drives out_ready (always 1 or random)
and records every byte accepted on a rising edge (out_valid && out_ready).
Responses are checked byte-for-byte against frames.response(), which also
checks the checksum rule.
"""
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from tbutil import seed_rng, start_clock, settle, tick, reset
from frames import response, ACK, NAK


class Sink:
    def __init__(self, dut, rng=None, p_ready=1.0):
        self.dut, self.rng, self.p = dut, rng, p_ready
        self.bytes = []
        cocotb.start_soon(self.run())

    async def run(self):
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            rdy = 1 if self.rng is None else int(self.rng.random() < self.p)
            d.out_ready.value = rdy
            await RisingEdge(d.clk)
            if int(d.out_valid.value) and rdy:
                self.bytes.append(int(d.out_data.value))


async def setup(dut):
    await start_clock(dut)
    for s in ("rsp_valid", "rsp_status", "rsp_len", "rsp_d0", "rsp_d1", "rsp_d2", "out_ready"):
        getattr(dut, s).value = 0
    dut.rst.value = 0
    await reset(dut)


async def request(dut, status, data):
    """Wait for rsp_ready, then present the response for one cycle."""
    while int(dut.rsp_ready.value) == 0:
        await tick(dut)
    d = list(data) + [0] * (3 - len(data))
    dut.rsp_valid.value, dut.rsp_status.value, dut.rsp_len.value = 1, status, len(data)
    dut.rsp_d0.value, dut.rsp_d1.value, dut.rsp_d2.value = d
    await tick(dut)
    dut.rsp_valid.value = 0


async def drain(dut):
    while int(dut.rsp_ready.value) == 0:
        await tick(dut)
    await tick(dut, 2)


@cocotb.test()
async def test_spec_examples(dut):
    """The three response examples from architecture.md, byte for byte."""
    await setup(dut)
    sink = Sink(dut)
    await request(dut, ACK, [])
    await request(dut, ACK, [0x01])
    await request(dut, NAK, [0x01])
    await drain(dut)
    assert sink.bytes == [0x5A, 0x06, 0x00, 0xFA,
                          0x5A, 0x06, 0x01, 0x01, 0xF8,
                          0x5A, 0x15, 0x01, 0x01, 0xE9]


@cocotb.test()
async def test_all_lengths_random(dut):
    """500 random responses of length 0..3 with random backpressure."""
    await setup(dut)
    rng = seed_rng("txr")
    sink = Sink(dut, rng, p_ready=0.6)
    exp = []
    for _ in range(500):
        st = rng.choice([ACK, NAK, rng.getrandbits(8)])
        data = [rng.getrandbits(8) for _ in range(rng.randint(0, 3))]
        exp += response(st, data)
        await request(dut, st, data)
    await drain(dut)
    assert sink.bytes == exp


@cocotb.test()
async def test_ready_low_while_busy(dut):
    """rsp_ready is low from the accepting edge until the CSUM byte has left;
    a request offered while busy is ignored."""
    await setup(dut)
    sink = Sink(dut)
    await request(dut, ACK, [1, 2, 3])
    busy_cycles = 0
    dut.rsp_valid.value, dut.rsp_status.value, dut.rsp_len.value = 1, 0xEE, 0
    while int(dut.rsp_ready.value) == 0:
        busy_cycles += 1
        await tick(dut)
    dut.rsp_valid.value = 0
    await drain(dut)
    assert busy_cycles == 7       # one cycle per byte (SYNC STATUS LEN D0 D1 D2 CSUM)
    assert sink.bytes == response(ACK, [1, 2, 3])


@cocotb.test()
async def test_inputs_latched(dut):
    """Changing the request inputs after acceptance does not change the frame."""
    await setup(dut)
    sink = Sink(dut)
    await request(dut, NAK, [0x42])
    dut.rsp_status.value, dut.rsp_len.value, dut.rsp_d0.value = 0x00, 3, 0xFF
    await drain(dut)
    assert sink.bytes == response(NAK, [0x42])


@cocotb.test()
async def test_stall_holds_byte(dut):
    """With out_ready low, out_valid stays high and out_data stays constant."""
    await setup(dut)
    dut.out_ready.value = 0
    await request(dut, ACK, [0x77])
    for _ in range(20):
        assert int(dut.out_valid.value) == 1 and int(dut.out_data.value) == 0x5A
        await tick(dut)
    sink = Sink(dut)
    await drain(dut)
    assert sink.bytes == response(ACK, [0x77])


@cocotb.test()
async def test_reset_mid_frame(dut):
    """Reset mid-frame returns to idle with nothing pending."""
    await setup(dut)
    dut.out_ready.value = 1
    await request(dut, ACK, [1, 2, 3])
    await tick(dut, 2)
    await reset(dut, cycles=1)
    assert int(dut.out_valid.value) == 0 and int(dut.rsp_ready.value) == 1
