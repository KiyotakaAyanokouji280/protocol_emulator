"""Chip-level tests of tt_um_kiyotakaayanokouji280_protocol_emulator through its real pins.

The test plays the host PC (frames over the UART on ui_in[1] / uo_out[0])
and the target devices (UART, SPI, I2C models on the emulator pins); see
verif/common/sysenv.py. Programs are assembled with verif/common/bb_isa.py and
loaded with WRITE_MEM, exactly as the PC tool will do it. Nothing reaches
into the chip's internals.

Every test also runs the World invariants on every cycle: no bus contention,
open-drain pins never driven high, input-only uio pins never driven, and no
X/Z on outputs after reset.

Gate-level runs (GATES=yes, the GitHub GL action) use the real 115200 baud, so
each host frame costs thousands of cycles. Only the tests marked GL-safe run
there (reset state + an end-to-end smoke test); the rest are skipped.
"""
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

from tbutil import param, seed_rng
from bb_isa import assemble, OPCODES
from frames import ACK, NAK, ERR, CMD
from sysenv import (World, HostLink, ChipError, UartRxDevice, UartTxDevice,
                    SpiSlave, I2cSlave)
import programs as P

CLK_NS = 20                      # 50 MHz
GL = os.environ.get("GATES") == "yes"


async def boot(dut, reset_cycles=10):
    """Clock, reset, World. Returns (world, host)."""
    cpb = param(dut, "CLKS_PER_BIT")
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0xFF
    dut.uio_in.value = 0xFF
    dut.rst_n.value = 0
    w = World(dut, cpb)
    cocotb.start_soon(w.run())
    await ClockCycles(dut.clk, reset_cycles)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 4)
    w.check_x = True
    return w, HostLink(w)


async def pin_reset(dut, w, cycles=5):
    w.check_x = False
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, cycles)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 4)
    w.check_x = True


def ok(r, data=None):
    assert r is not None, "no response"
    assert r[0] == ACK, f"expected ACK, got {r}"
    if data is not None:
        assert r[1] == list(data), f"expected data {data}, got {r[1]}"
    return r[1]


def nak(r, code):
    assert r == (NAK, [code]), f"expected NAK {code:#04x}, got {r}"


async def setup_program(h, text, cfg=(), run=True):
    """Halted chip: write config, load + verify the program, (RUN)."""
    for rid, val in cfg:
        ok(await h.write_cfg(rid, val))
    await h.load(assemble(text))
    if run:
        ok(await h.run())


STATUS_IDLE = [0x18, 0, 0]       # halted, no ovf, TX empty, RX empty


# ======================================================================
# A. Reset and idle state
# ======================================================================
@cocotb.test()
async def test_reset_state(dut):
    """After reset: host TX high, emulator outputs 0, every uio released, STATUS idle."""
    w, h = await boot(dut)
    assert w.uo == 0x01, f"uo_out {w.uo:#04x}"
    assert w.uio_oe == 0x00
    ok(await h.status(), STATUS_IDLE)
    # ena is ignored
    dut.ena.value = 0
    ok(await h.status(), STATUS_IDLE)
    w.check()


@cocotb.test()
async def test_outputs_quiet_during_reset(dut):
    """While rst_n is low, outputs are at their safe levels and stay there."""
    cpb = param(dut, "CLKS_PER_BIT")
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value, dut.ui_in.value, dut.uio_in.value, dut.rst_n.value = 1, 0xFF, 0xFF, 0
    await ClockCycles(dut.clk, 3)
    for _ in range(50):
        await FallingEdge(dut.clk)
        assert int(dut.uo_out.value) == 0x01 and int(dut.uio_oe.value) == 0


@cocotb.test()
async def test_gl_smoke(dut):
    """End-to-end smoke test, short enough for gate level at 115200 baud:
    STATUS, WRITE_MEM/READ_MEM, load a 3-word program, RUN, check the exact
    pin waveform, HALT."""
    w, h = await boot(dut)
    ok(await h.status(), STATUS_IDLE)
    ok(await h.write_mem(63, 0xA55A))
    ok(await h.read_mem(63), [0xA5, 0x5A])
    await h.load(assemble("loop: DRIVE out1, 1\nDRIVE out1, 0\nJUMP loop"), verify=False)
    w.uo_trace = []
    ok(await h.run())
    await w.cycles(60)
    tr = [(u >> 1) & 1 for u in w.uo_trace[-50:]]
    edges = [i for i in range(1, len(tr)) if tr[i] != tr[i - 1]]
    widths = {(tr[edges[i]], edges[i + 1] - edges[i]) for i in range(len(edges) - 1)}
    assert widths == {(1, 1), (0, 2)}, f"out1 high/low widths {widths}"
    ok(await h.status(), [0x19, 0, 0])
    ok(await h.halt())
    w.check()


# ======================================================================
# B. Host protocol over the real UART
# ======================================================================
@cocotb.test(skip=GL)
async def test_spec_examples_on_the_wire(dut):
    """The worked examples from architecture.md section 13, byte for byte."""
    w, h = await boot(dut)
    for frame, expect in (
        ([0x5A, 0x01, 0x03, 0x00, 0x10, 0x21, 0xCB], [0x5A, 0x06, 0x00, 0xFA]),
        ([0x5A, 0x03, 0x01, 0x55, 0xA7], [0x5A, 0x06, 0x01, 0x01, 0xF8]),
        ([0x5A, 0x04, 0x00, 0xFC], [0x5A, 0x15, 0x01, 0x01, 0xE9]),
    ):
        start = len(w.host.rx_bytes)
        w.host.send(frame)
        await w.wait(lambda: len(w.host.rx_bytes) >= start + len(expect), 40 * w.host.cpb * 10,
                     "response")
        await w.cycles(w.host.cpb * 12)
        got = [b for _, b in w.host.rx_bytes[start:]]
        assert got == expect, f"{frame} -> {[hex(x) for x in got]}"
    h.rx_pos = len(w.host.rx_bytes)
    ok(await h.read_mem(0), [0x10, 0x21])
    w.check()


@cocotb.test(skip=GL)
async def test_memory_roundtrip_all_words(dut):
    """WRITE_MEM every word with random data, READ_MEM all of them back."""
    w, h = await boot(dut)
    rng = seed_rng("mem")
    words = [rng.getrandbits(16) for _ in range(64)]
    await h.load(words, verify=True)
    # addresses past the end are refused
    nak(await h.read_mem(64), ERR["BAD_ADDR"])
    nak(await h.write_mem(200, 0x1234), ERR["BAD_ADDR"])
    w.check()


@cocotb.test(skip=GL)
async def test_every_nak_code(dut):
    """Each error code over the wire, plus the priority between them."""
    w, h = await boot(dut)
    nak(await h.cmd(CMD["WRITE_MEM"], [0, 0, 0], bad_csum=True), ERR["CSUM"])
    nak(await h.cmd(0x00), ERR["UNKNOWN"])
    nak(await h.cmd(0xFF, [1, 2]), ERR["UNKNOWN"])
    nak(await h.cmd(CMD["STATUS"], [0]), ERR["BAD_LEN"])
    nak(await h.cmd(CMD["WRITE_MEM"], [0, 0]), ERR["BAD_LEN"])
    nak(await h.read_mem(100), ERR["BAD_ADDR"])
    nak(await h.write_cfg(0x07, 0), ERR["BAD_ADDR"])
    nak(await h.write_cfg(0x01, 64), ERR["BAD_ADDR"])
    nak(await h.pop_rx(), ERR["RX_EMPTY"])
    await h.load(assemble(P.blink()), verify=False)
    ok(await h.run())
    nak(await h.write_mem(0, 0), ERR["RUNNING"])
    nak(await h.read_mem(0), ERR["RUNNING"])
    nak(await h.write_cfg(0, 0), ERR["RUNNING"])
    nak(await h.write_mem(255, 0), ERR["RUNNING"])          # running beats bad address
    nak(await h.cmd(CMD["WRITE_MEM"], [0]), ERR["BAD_LEN"])  # length beats running
    ok(await h.halt())
    ok(await h.read_mem(0))
    w.check()


@cocotb.test(skip=GL)
async def test_pin_map(dut):
    """Top-level wiring: out1..7 -> uo_out[1..7], uio0..7 -> uio,
    in1 <- ui_in[0], in2..7 <- ui_in[2..7] (host RX is ui_in[1]).
    Every input is read at both levels (a pattern, then its complement), so a
    swapped pin cannot hide behind another line's idle level."""
    w, h = await boot(dut)
    await h.load(assemble(P.pin_map_probe()))
    exp2 = 0
    for k in range(8):                                        # uio0 first
        exp2 = (exp2 << 1) | ((0x96 >> k) & 1)
    for pattern in (0b1011001, 0b0100110):                    # in1..in7, bit k-1 = in k
        w.in_idle = pattern
        ok(await h.core_reset())
        ok(await h.run())
        await w.cycles(200)
        assert w.uo >> 1 == 0b1010101, f"uo_out {w.uo:#04x}"
        assert w.uio_oe == 0xFF and w.uio_out == 0x96, f"uio {w.uio_out:#04x}/{w.uio_oe:#04x}"
        b1 = ok(await h.pop_rx())[0]
        b2 = ok(await h.pop_rx())[0]
        exp1 = 0
        for bit in [(pattern >> (k - 1)) & 1 for k in range(1, 8)] + [1]:   # in1..in7, out3
            exp1 = (exp1 << 1) | bit
        assert b1 == exp1, f"pattern {pattern:07b}: inputs byte {b1:08b} != {exp1:08b}"
        assert b2 == exp2, f"uio byte {b2:08b} != {exp2:08b}"
    w.check()


@cocotb.test(skip=GL)
async def test_noise_timeout_and_framing(dut):
    """Garbage between frames, a frame cut off mid-way (timeout then retry), a
    UART framing error inside a frame, and a line break: the link always recovers."""
    w, h = await boot(dut)
    T = param(dut, "TIMEOUT_CYCLES")
    # garbage bytes, then a good frame
    w.host.send([0x00, 0xFF, 0x13, 0x37, 0xA5])
    await w.wait(lambda: not w.host.tx_busy, 10000)
    ok(await h.status(), STATUS_IDLE)
    # half a WRITE_MEM frame, silence longer than the timeout, then the full retry
    w.host.send([0x5A, 0x01, 0x03, 0x05])
    await w.wait(lambda: not w.host.tx_busy, 10000)
    await h.no_response(T + 100)
    ok(await h.write_mem(5, 0xBEEF))
    ok(await h.read_mem(5), [0xBE, 0xEF])
    # framing error in the middle of a frame: no response, nothing written
    w.host.send([0x5A, 0x01, 0x03])
    w.host.send([0x05], stop_level=0)
    w.host.send([0x12, 0x34])
    await w.wait(lambda: not w.host.tx_busy, 10000)
    await h.no_response(T + 100)
    ok(await h.read_mem(5), [0xBE, 0xEF])
    # line break for 40 bit times
    w.host.force_low = True
    await w.cycles(40 * w.host.cpb)
    w.host.force_low = False
    await w.cycles(T + 100)
    ok(await h.status(), STATUS_IDLE)
    w.check()


@cocotb.test(skip=GL)
async def test_host_baud_tolerance(dut):
    """The host's baud rate off by -3% and +3%: commands still work."""
    w, h = await boot(dut)
    for scale in (0.97, 1.03, 1.0):
        w.host.scale = scale
        ok(await h.write_mem(9, 0x1357))
        ok(await h.read_mem(9), [0x13, 0x57])
        ok(await h.status(), STATUS_IDLE)
    w.check()


@cocotb.test(skip=GL)
async def test_stop_and_wait_violation(dut):
    """A frame that ends while the previous response is still going out is dropped:
    no second response and no side effect."""
    w, h = await boot(dut)
    # READ_MEM response = 6 bytes; RUN frame = 4 bytes, so RUN ends mid-response
    w.host.send([0x5A, 0x02, 0x01, 0x00, 0xFD])                # READ_MEM 0
    w.host.send([0x5A, 0x07, 0x00, 0xF9])                      # RUN
    r = await h.response()
    assert r is not None and r[0] == ACK and len(r[1]) == 2
    await h.no_response(30 * w.host.cpb * 10)
    ok(await h.status(), STATUS_IDLE)                          # still halted
    w.check()


@cocotb.test(skip=GL)
async def test_idle_levels_config(dut):
    """Config 0x03: output pins go to their idle levels right after the write,
    keep them through CORE_RESET, and lose them on a pin reset."""
    w, h = await boot(dut)
    for idle in (0x7F, 0x55, 0x2A):
        ok(await h.write_cfg(0x03, idle))
        await w.cycles(4)
        assert w.uo >> 1 == idle, f"uo_out {w.uo:#04x} for idle {idle:#04x}"
    ok(await h.core_reset())
    await w.cycles(4)
    assert w.uo >> 1 == 0x2A
    await pin_reset(dut, w)
    assert w.uo == 0x01
    h.rx_pos = len(w.host.rx_bytes)
    w.check()


@cocotb.test(skip=GL)
async def test_blink_exact_timing_halt_run(dut):
    """Blink on out2: exact high/low widths; HALT freezes the pin; RUN resumes
    with the same timing; STATUS shows the running bit."""
    w, h = await boot(dut)
    d = 7
    w.uo_trace = []
    await setup_program(h, P.blink("out2", d))
    ok(await h.status(), [0x19, 0, 0])
    await w.cycles(400)
    tr = [(u >> 2) & 1 for u in w.uo_trace]
    edges = [i for i in range(1, len(tr)) if tr[i] != tr[i - 1]]
    widths = [b - a for a, b in zip(edges, edges[1:])]
    highs = {widths[i] for i in range(len(widths)) if tr[edges[i]] == 1}
    lows = {widths[i] for i in range(len(widths)) if tr[edges[i]] == 0}
    assert highs == {d + 1} and lows == {d + 2}, f"high {highs} low {lows}"
    ok(await h.halt())
    level = (w.uo >> 2) & 1
    n0 = len(w.uo_trace)
    await w.cycles(300)
    assert {(u >> 2) & 1 for u in w.uo_trace[n0:]} == {level}, "pin moved while halted"
    ok(await h.status(), STATUS_IDLE)
    ok(await h.run())
    n0 = len(w.uo_trace)
    await w.cycles(300)
    tr = [(u >> 2) & 1 for u in w.uo_trace[n0:]]
    edges = [i for i in range(1, len(tr)) if tr[i] != tr[i - 1]]
    widths = {b - a for a, b in zip(edges, edges[1:])}
    assert widths == {d + 1, d + 2}, f"after resume {widths}"
    w.check()


@cocotb.test(skip=GL)
async def test_core_reset_and_start_addr(dut):
    """CORE_RESET halts, returns pins to idle, empties the FIFOs and keeps
    memory/config; RUN then starts at start_addr."""
    w, h = await boot(dut)
    prog = assemble(P.blink("out1", 3))
    prog += [0] * (32 - len(prog)) + assemble(P.blink("out5", 3))
    # second blink was assembled at address 0; relocate its JUMP target
    for i in range(32, len(prog)):
        if prog[i] >> 12 == OPCODES["JUMP"]:
            prog[i] = (prog[i] & ~0x7F) | 32
    await h.load(prog)
    ok(await h.write_cfg(0x03, 0x01))                          # out1 idles high
    ok(await h.run())
    ok(await h.push_tx([1, 2, 3]))                             # blink never PULLs
    ok(await h.status(), [0x09, 3, 0])                         # running, TX has 3
    ok(await h.core_reset())
    await w.cycles(4)
    assert w.uo >> 1 == 0x01, "pins not back at idle after CORE_RESET"
    ok(await h.status(), STATUS_IDLE)                          # halted, FIFOs empty
    ok(await h.write_cfg(0x01, 32))
    ok(await h.core_reset())                                   # PC <- new start_addr
    w.uo_trace = []
    ok(await h.run())
    await w.cycles(200)
    out1 = {(u >> 1) & 1 for u in w.uo_trace}
    out5 = {(u >> 5) & 1 for u in w.uo_trace}
    assert out1 == {1} and out5 == {0, 1}, f"out1 {out1} out5 {out5}"
    ok(await h.halt())
    ok(await h.read_mem(32), [prog[32] >> 8, prog[32] & 0xFF])
    w.check()


@cocotb.test(skip=GL)
async def test_pin_reset_mid_operation(dut):
    """rst_n in the middle of a running program and a half-sent frame clears everything."""
    w, h = await boot(dut)
    await setup_program(h, P.blink("out3", 2), cfg=[(0x03, 0x7F), (0x02, 1)])
    w.host.send([0x5A, 0x01, 0x03, 0x00])                      # half a frame
    await w.cycles(5 * w.host.cpb)
    await pin_reset(dut, w)
    w.host.txq.clear()
    await w.cycles(30 * w.host.cpb)
    assert w.uo == 0x01 and w.uio_oe == 0, f"after reset uo {w.uo:#x} oe {w.uio_oe:#x}"
    h.rx_pos = len(w.host.rx_bytes)
    ok(await h.status(), STATUS_IDLE)
    w.check()


# ======================================================================
# D. Protocols end to end: host -> chip -> device (-> chip -> host)
# ======================================================================
def check_uart_grid(dev, B):
    """Inside every frame, every transition sits on the B-cycle bit grid."""
    for t0, _ in dev.bytes:
        for e in dev.edges:
            if t0 <= e < t0 + 10 * B:
                assert (e - t0) % B == 0, f"edge at {e} is off the grid of frame at {t0}"


@cocotb.test(skip=GL)
async def test_uart_tx_end_to_end(dut):
    """40 bytes PUSH_TX'd with flow control come out of out1 as 8N1 frames,
    exact bit timing, no glitch before the first byte."""
    B = 16
    w, h = await boot(dut)
    ok(await h.write_cfg(0x03, 0x01))                           # out1 idles high
    await w.cycles(4)
    assert w.out_pin(1) == 1
    dev = w.add(UartRxDevice(pin=1, cpb=B))                     # device sees an idle line
    await setup_program(h, P.uart_tx("out1", B))
    rng = seed_rng("utx")
    data = [rng.getrandbits(8) for _ in range(40)]
    await h.push_all([P.rev8(b) for b in data])
    await w.wait(lambda: len(dev.bytes) >= len(data), 200000, "UART bytes")
    await w.cycles(12 * B)
    assert [b for _, b in dev.bytes] == data
    assert dev.frame_errors == 0
    check_uart_grid(dev, B)
    st = ok(await h.status())
    assert st[1] == 0 and st[0] & 0x10, f"TX FIFO not drained: {st}"
    w.check()


@cocotb.test(skip=GL)
async def test_uart_rx_end_to_end(dut):
    """A device sends bytes into in1 (nominal, -3% and +3% baud); the program
    receives them and the host POP_RXes them (bit-reversed by the host)."""
    B = 16
    w, h = await boot(dut)
    dev = w.add(UartTxDevice(pin=1, cpb=B))
    await setup_program(h, P.uart_rx("in1", B))
    rng = seed_rng("urx")
    got_all, sent_all = [], []
    for scale in (1.0, 0.97, 1.03):
        dev.scale = scale
        burst = [rng.getrandbits(8) for _ in range(8)]
        sent_all += burst
        dev.send(burst, gap_bits=rng.randint(0, 2))
        await w.wait(lambda: not dev.busy, 100000, "device TX")
        await w.cycles(3 * B)
        got_all += [P.rev8(b) for b in await h.pop_all(8)]
    assert got_all == sent_all
    st = ok(await h.status())
    assert not st[0] & 0x02, "RX overflow"
    nak(await h.pop_rx(), ERR["RX_EMPTY"])
    w.check()


@cocotb.test(skip=GL)
async def test_uart_rx_bad_stop_bit_dropped(dut):
    """A byte with a low stop bit is dropped by the program (JPIN check);
    the next good byte is received."""
    B = 16
    w, h = await boot(dut)
    dev = w.add(UartTxDevice(pin=1, cpb=B))
    await setup_program(h, P.uart_rx("in1", B))
    # hand-built frame with a bad stop bit, then idle, then a good byte
    dev.bits = [0] + [1, 0, 1, 0, 1, 0, 1, 0] + [0, 0] + [1] * 4
    dev.t0 = w.t
    await w.wait(lambda: not dev.busy, 10000)
    dev.send([0xC3])
    await w.wait(lambda: not dev.busy, 10000)
    await w.cycles(3 * B)
    assert [P.rev8(b) for b in await h.pop_all(1)] == [0xC3]
    nak(await h.pop_rx(), ERR["RX_EMPTY"])
    w.check()


@cocotb.test(skip=GL)
async def test_spi_master_end_to_end(dut):
    """SPI mode 0 full duplex with a slave model: both directions correct,
    MISO never driven by the chip, push_block keeps every RX byte."""
    w, h = await boot(dut)
    rng = seed_rng("spi")
    mosi = [rng.getrandbits(8) for _ in range(12)]
    miso = [rng.getrandbits(8) for _ in range(12)]
    slave = w.add(SpiSlave(cs=0, sck=1, mosi=2, miso=3, reply=miso))
    w.inputs_only = 1 << 3
    await setup_program(h, P.spi_master_mode0(h=3), cfg=[(0x02, 1)])
    await h.push_all(mosi)
    got = await h.pop_all(12)
    await w.cycles(200)
    assert slave.received == mosi, f"slave got {slave.received}"
    assert got == miso, f"master got {got}"
    assert slave.sck_rises == 96
    assert w.uio_oe == 0b0111, f"uio_oe {w.uio_oe:#x}"
    st = ok(await h.status())
    assert not st[0] & 0x02
    w.check()


@cocotb.test(skip=GL)
async def test_i2c_master_write_end_to_end(dut):
    """I2C write transactions on open-drain pins with pull-ups and clock
    stretching: ACKed bytes arrive at the slave, a wrong address is NACKed,
    the chip never drives SCL/SDA high."""
    w, h = await boot(dut)
    slave = w.add(I2cSlave(scl=4, sda=5, addr=0x42, stretch=25))
    w.od_expected = 0x30
    await setup_program(h, P.i2c_master_write(), cfg=[(0x00, 0x30)])
    await w.cycles(50)
    assert w.uio_oe & 0x30 == 0, "SCL/SDA not released at idle"
    txns = [[0x84, 0x11, 0x22], [0x90, 0x55], [0x84, 0xDE, 0xAD, 0xBE]]
    acks = []
    for t in txns:
        await h.push_all([len(t)] + t)
        acks.append((await h.pop_all(1))[0])
    await w.cycles(100)
    assert acks == [0b000, 0b11, 0b0000], f"ack bits {acks}"
    assert slave.transactions == [[0x84, 0x11, 0x22], [0x90], [0x84, 0xDE, 0xAD, 0xBE]], \
        slave.transactions
    assert slave.starts == 3 and slave.stops == 3, (slave.starts, slave.stops)
    w.check()


@cocotb.test(skip=GL)
async def test_rx_overflow_policy(dut):
    """push_block=0: excess PUSHes are dropped and the sticky overflow flag is
    set (cleared by reading STATUS). push_block=1: the core waits and nothing is lost."""
    w, h = await boot(dut)
    prog = "SET r1, 12\nloop: IN in1\nPUSH\nDEC r1\nJNZ r1, loop\nh: JUMP h"
    await setup_program(h, prog)
    await w.cycles(200)
    st = ok(await h.status())
    assert st == [0x33, 0, 8], f"status {st}"          # running, ovf, TX empty, RX full
    st = ok(await h.status())
    assert st == [0x31, 0, 8], f"ovf not cleared by STATUS: {st}"
    assert len(await h.pop_all(8)) == 8
    nak(await h.pop_rx(), ERR["RX_EMPTY"])
    # now with push_block
    ok(await h.halt())
    ok(await h.write_cfg(0x02, 1))
    ok(await h.core_reset())
    ok(await h.run())
    await w.cycles(200)
    assert ok(await h.status())[2] == 8
    assert len(await h.pop_all(12)) == 12
    st = ok(await h.status())
    assert not st[0] & 0x02, "overflow with push_block"
    w.check()


@cocotb.test(skip=GL)
async def test_rejected_push_never_reaches_pins(dut):
    """Bad-checksum and aborted PUSH_TX frames never leak bytes to the program."""
    B = 16
    w, h = await boot(dut)
    T = param(dut, "TIMEOUT_CYCLES")
    ok(await h.write_cfg(0x03, 0x01))
    await w.cycles(4)
    dev = w.add(UartRxDevice(pin=1, cpb=B))
    await setup_program(h, P.uart_tx("out1", B))
    nak(await h.cmd(CMD["PUSH_TX"], [P.rev8(0x11), P.rev8(0x22)], bad_csum=True), ERR["CSUM"])
    w.host.send([0x5A, 0x03, 0x04, P.rev8(0x33), P.rev8(0x44)])   # cut off -> timeout
    await w.wait(lambda: not w.host.tx_busy, 10000)
    await h.no_response(T + 200)
    await w.cycles(30 * B)
    assert dev.bytes == [], f"leaked {dev.bytes}"
    ok(await h.push_tx([P.rev8(0x41)]), [1])
    await w.wait(lambda: len(dev.bytes) == 1, 20000)
    assert dev.bytes[0][1] == 0x41
    w.check()


# ======================================================================
# E. Random host soak against a frame-level model
# ======================================================================
SAFE_OPS = [OPCODES[k] for k in ("NOP", "DELAY", "DRIVE", "WAIT", "JUMP", "JNZ", "JPIN",
                                 "SET", "DEC", "OUT", "IN", "JZ", "DELAYR")]


class SysModel:
    """Expected response for every host command, for programs that never touch
    the FIFOs (so FIFO state depends on the host alone)."""

    def __init__(self):
        self.mem = [0] * 64
        self.reset()

    def reset(self):
        self.running = 0
        self.od = self.start = self.push_block = self.idle = 0
        self.txc = 0

    def expect(self, cmd, p, bad):
        lens = {1: 3, 2: 1, 4: 0, 5: 0, 6: 2, 7: 0, 8: 0, 9: 0}
        if bad:
            return (NAK, [ERR["CSUM"]])
        if cmd not in lens and cmd != 3:
            return (NAK, [ERR["UNKNOWN"]])
        if cmd in lens and len(p) != lens[cmd]:
            return (NAK, [ERR["BAD_LEN"]])
        if cmd in (1, 2, 6) and self.running:
            return (NAK, [ERR["RUNNING"]])
        if cmd in (1, 2) and p[0] >= 64:
            return (NAK, [ERR["BAD_ADDR"]])
        if cmd == 6 and (p[0] > 3 or (p[0] == 1 and p[1] >= 64)):
            return (NAK, [ERR["BAD_ADDR"]])
        if cmd == 4:
            return (NAK, [ERR["RX_EMPTY"]])
        if cmd == 1:
            self.mem[p[0]] = (p[1] << 8) | p[2]
            return (ACK, [])
        if cmd == 2:
            return (ACK, [self.mem[p[0]] >> 8, self.mem[p[0]] & 0xFF])
        if cmd == 3:
            n = min(len(p), 8 - self.txc)
            self.txc += n
            return (ACK, [n])
        if cmd == 5:
            flags = self.running | (int(self.txc == 8) << 2) | (1 << 3) | (int(self.txc == 0) << 4)
            return (ACK, [flags, self.txc, 0])
        if cmd == 6:
            rid, v = p
            if rid == 0: self.od = v
            if rid == 1: self.start = v
            if rid == 2: self.push_block = v & 1
            if rid == 3: self.idle = v & 0x7F
            return (ACK, [])
        if cmd == 7:
            self.running = 1
        elif cmd == 8:
            self.running = 0
        elif cmd == 9:
            self.running, self.txc = 0, 0
        return (ACK, [])


def safe_word(rng):
    op = rng.choice(SAFE_OPS)
    w = (op << 12) | rng.getrandbits(12)
    if op == OPCODES["DELAY"]:
        w = (op << 12) | rng.randrange(40)
    if op in (OPCODES["JUMP"], OPCODES["JNZ"], OPCODES["JZ"], OPCODES["JPIN"]):
        w = (w & ~0x7F) | rng.randrange(64)
    return w


@cocotb.test(skip=GL)
async def test_random_host_soak(dut):
    """400 random commands (valid, invalid, bad checksum, garbage) while random
    FIFO-free programs run. Every response must match the model exactly."""
    w, h = await boot(dut)
    rng = seed_rng("soak")
    m = SysModel()
    await h.load(m.mem, verify=False)
    counts = {}
    for i in range(400):
        r = rng.random()
        if r < 0.05:                                          # garbage on the line
            w.host.send([rng.choice([0x00, 0x13, 0xFF, 0xA5]) for _ in range(rng.randint(1, 4))])
            await w.wait(lambda: not w.host.tx_busy, 10000)
            continue
        cmd = rng.choice([1, 1, 1, 2, 2, 3, 3, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 0x0B, 0x00])
        if cmd == 1:
            p = [rng.randrange(70), 0, 0]
            wd = safe_word(rng)
            p[1], p[2] = wd >> 8, wd & 0xFF
        elif cmd == 2:
            p = [rng.randrange(70)]
        elif cmd == 3:
            p = [rng.getrandbits(8) for _ in range(rng.randint(0, 10))]
        elif cmd == 6:
            p = [rng.randrange(5), rng.getrandbits(8)]
            if p[0] == 1:
                p[1] = rng.randrange(70)
        else:
            p = []
        if rng.random() < 0.05:                               # wrong length
            p = p + [0] if rng.random() < 0.5 or not p else p[:-1]
        bad = rng.random() < 0.08
        if cmd == 6 and len(p) == 2 and p[0] == 0 and not bad and not m.running:
            w.od_expected &= p[1]                             # tighten before the change
        exp = m.expect(cmd, p, bad)
        got = await h.cmd(cmd, p, bad_csum=bad)
        assert got == exp, f"step {i}: cmd {cmd:#x} {p} bad={bad}: got {got}, expected {exp}"
        if cmd == 6 and exp[0] == ACK and p[0] == 0:
            w.od_expected = m.od
        counts[(cmd, exp[0])] = counts.get((cmd, exp[0]), 0) + 1
    dut._log.info("soak command mix: %s", sorted(counts.items()))
    w.check()


@cocotb.test(skip=GL)
async def test_core_reset_restores_every_pin(dut):
    """Program drives every output to the opposite of its idle level and every uio
    pin push-pull; CORE_RESET puts all of them back (outputs to idle, uio released)."""
    w, h = await boot(dut)
    idle = 0b1010011
    lines = [f"DRIVE out{k}, {1 - ((idle >> (k - 1)) & 1)}" for k in range(1, 8)]
    lines += [f"DRIVE uio{k}, {k & 1}" for k in range(8)]
    lines += ["h: JUMP h"]
    await setup_program(h, "\n".join(lines), cfg=[(0x03, idle)])
    await w.cycles(50)
    assert w.uo >> 1 == (~idle) & 0x7F, f"program did not drive: {w.uo:#04x}"
    assert w.uio_oe == 0xFF
    ok(await h.core_reset())
    await w.cycles(4)
    assert w.uo >> 1 == idle, f"outputs after CORE_RESET {w.uo >> 1:#04x} != idle {idle:#04x}"
    assert w.uio_oe == 0x00, f"uio not released after CORE_RESET: {w.uio_oe:#04x}"
    # HALT (unlike CORE_RESET) keeps the pins
    ok(await h.run())
    await w.cycles(50)
    ok(await h.halt())
    await w.cycles(10)
    assert w.uo >> 1 == (~idle) & 0x7F and w.uio_oe == 0xFF, "HALT changed the pins"
    w.check()
