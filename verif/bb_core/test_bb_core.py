"""bb_core block tests (harness tb_core.sv: core + imem + 2 FIFOs + pin vector).

Two independent kinds of checking run in every test:

1. Lock-step model check. CoreTB.cycle() compares the RTL against
   bb_model.CoreModel on EVERY cycle: PC, IR, executing/stalled, every
   pin write, FIFO pops/pushes, overflow pulse, all GPRs, OSR, ISR.

2. Spec checks written directly from docs/isa.md, independent of the model:
   exact cycle counts between pin writes (DELAY, loops, jumps, WAIT), bit
   order of OUT/IN, protocol waveforms decoded from the pin trace (UART TX
   at an exact baud, SPI mode 0 with a responding slave).

So a bug has to fool both the model and the hand-written expectations.
"""
import cocotb

from tbutil import param, seed_rng, start_clock, settle, tick
from bb_isa import assemble, OPCODES, disasm
from bb_model import CoreModel, Inputs


class CoreTB:
    def __init__(self, dut):
        self.dut = dut
        self.depth = param(dut, "PROG_DEPTH")
        self.nregs = param(dut, "NUM_REGS")
        self.fd = 1 << param(dut, "FIFO_LOG2")
        self.m = CoreModel(self.depth, self.nregs, self.fd)
        self.inp = Inputs(rst=1, run=0)
        self.n = 0
        self.pin_log = []         # (cycle, idx, val) for every pin write
        self.rx_log = []          # bytes popped from the RX FIFO
        self.push_log = []        # (cycle, byte) for every PUSH that landed
        self.ops = {}             # executed opcode histogram (coverage)
        self.hook = None          # per-cycle callback(tb) before inputs are applied

    async def start(self, prog_text=None, words=None, start_addr=0, run=True, clock=True):
        """Load a program and reset. Pass clock=False for every CoreTB after the
        first one in a test, so only one clock driver ever runs."""
        d = self.dut
        if clock:
            await start_clock(d)
        for s in ("rst", "run", "start_addr", "push_block", "prog_we", "prog_addr",
                  "prog_data", "tx_push", "tx_data", "rx_pop", "pins_in"):
            getattr(d, s).value = 0
        self.inp = Inputs(rst=1, run=0, start_addr=start_addr)
        # one raw reset edge first: before it every flop is X, so nothing can be compared
        d.rst.value = 1
        d.start_addr.value = start_addr
        await tick(d)
        self.m.step(self.inp)
        words = words if words is not None else assemble(prog_text or "", self.depth)
        await self.load(words + [0] * (self.depth - len(words)))
        self.inp.rst = 1
        await self.cycle()
        self.inp.rst = 0
        self.inp.run = int(run)

    async def load(self, words):
        d = self.dut
        for a, w in enumerate(words):
            d.prog_we.value, d.prog_addr.value, d.prog_data.value = 1, a, w
            await self.cycle()
            self.m.mem[a] = w
        d.prog_we.value = 0

    async def cycle(self):
        d, i, m = self.dut, self.inp, self.m
        if self.hook:
            self.hook(self)
        d.rst.value, d.run.value, d.start_addr.value = i.rst, i.run, i.start_addr
        d.push_block.value, d.pins_in.value = i.push_block, i.pins
        d.tx_push.value, d.tx_data.value, d.rx_pop.value = i.tx_push, i.tx_data, i.rx_pop
        await settle()
        tag = f"cycle {self.n}"
        # architectural state before the edge
        assert int(d.pc.value) == m.pc, f"{tag}: pc rtl={int(d.pc.value)} model={m.pc}"
        assert int(d.ir.value) == m.ir, f"{tag}: ir {int(d.ir.value):04x} != {m.ir:04x}"
        regs = int(d.regs_flat.value)
        rtl_regs = [(regs >> (8 * k)) & 0xFF for k in range(self.nregs)]
        assert rtl_regs == m.regs, f"{tag}: regs {rtl_regs} != {m.regs}"
        assert int(d.osr_q.value) == m.osr, f"{tag}: osr"
        assert int(d.isr_q.value) == m.isr, f"{tag}: isr"
        assert int(d.tx_full.value) == int(len(m.txq) == self.fd), f"{tag}: tx_full"
        assert int(d.rx_empty.value) == int(not m.rxq), f"{tag}: rx_empty"
        if m.rxq:
            assert int(d.rx_data.value) == m.rxq[0], f"{tag}: rx head"
        o = m.step(i)
        where = f"{tag} [{disasm(o.ir)} @ {o.pc}]"
        for k in ("executing", "stalled", "pin_wr_en", "txf_rd_en", "rxf_wr_en", "ovf_pulse"):
            assert int(getattr(d, k).value) == getattr(o, k), \
                f"{where}: {k} rtl={int(getattr(d, k).value)} model={getattr(o, k)}"
        if o.pin_wr_en:
            assert int(d.pin_wr_idx.value) == o.pin_wr_idx, where + " pin idx"
            assert int(d.pin_wr_val.value) == o.pin_wr_val, where + " pin val"
            self.pin_log.append((self.n, o.pin_wr_idx, o.pin_wr_val))
        if o.rxf_wr_en:
            assert int(d.rxf_wr_data.value) == o.rxf_wr_data, where + " push data"
            self.push_log.append((self.n, o.rxf_wr_data))
        if o.rx_popped is not None:
            self.rx_log.append(o.rx_popped)
        if o.executing:
            op = o.ir >> 12
            self.ops[op] = self.ops.get(op, 0) + 1
        await tick(d)
        self.n += 1
        return o

    async def run_cycles(self, n):
        for _ in range(n):
            await self.cycle()

    def writes(self, idx):
        return [(c, v) for c, p, v in self.pin_log if p == idx]


# ======================================================================
# Reset, fetch, run/halt
# ======================================================================
@cocotb.test()
async def test_reset_and_first_fetch(dut):
    """After reset the first run cycle is a fetch; mem[start_addr] executes on the next cycle."""
    tb = CoreTB(dut)
    await tb.start("NOP\nNOP\nNOP\nDRIVE p3, 1\nJUMP 3", start_addr=3)
    o = await tb.cycle()
    assert o.executing == 0 and o.pc == 3, "first cycle after reset must be a fetch"
    o = await tb.cycle()
    assert o.executing == 1 and o.pin_wr_en == 1 and o.pin_wr_idx == 3


@cocotb.test()
async def test_halt_resume_refetch(dut):
    """HALT holds everything; RUN refetches (one idle cycle) and continues at the same PC."""
    tb = CoreTB(dut)
    await tb.start("SET r1, 7\nloop: DRIVE p0, 1\nDRIVE p0, 0\nJUMP loop")
    await tb.run_cycles(6)
    tb.inp.run = 0
    pc_halt = tb.m.pc
    before = len(tb.pin_log)
    for _ in range(10):
        o = await tb.cycle()
        assert o.executing == 0 and o.pc == pc_halt
    assert len(tb.pin_log) == before, "halted core changed a pin"
    tb.inp.run = 1
    o = await tb.cycle()
    assert o.executing == 0, "RUN must start with a refetch cycle"
    await tb.run_cycles(6)
    assert tb.m.regs[1] == 7


@cocotb.test()
async def test_halt_mid_delay_restarts(dut):
    """Halting in the middle of a DELAY abandons it; after RUN it runs the full length again."""
    tb = CoreTB(dut)
    await tb.start("DRIVE p0, 1\nDELAY 20\nDRIVE p0, 0\nhere: JUMP here")
    await tb.run_cycles(8)               # fetch, DRIVE, then 6 cycles into the DELAY
    tb.inp.run = 0
    await tb.run_cycles(5)
    tb.inp.run = 1
    t_run = tb.n
    await tb.run_cycles(40)
    (c1, _), = [w for w in tb.writes(0) if w[1] == 0]
    # refetch (1) + full DELAY (20) -> DRIVE p0,0 at t_run + 21
    assert c1 == t_run + 21, f"DRIVE after resume at {c1}, expected {t_run + 21}"


@cocotb.test()
async def test_core_reset_mid_program(dut):
    """Reset while running: PC back to start_addr, GPR/OSR/ISR cleared, FIFOs emptied."""
    tb = CoreTB(dut)
    await tb.start("SET r2, 9\nIN in1\nIN in1\nloop: JUMP loop", start_addr=0)
    tb.inp.pins = 0xFFFFFFFF
    await tb.run_cycles(6)
    assert tb.m.regs[2] == 9 and tb.m.isr == 3
    tb.inp.start_addr, tb.inp.rst = 1, 1
    await tb.cycle()
    tb.inp.rst = 0
    assert tb.m.pc == 1 and tb.m.regs[2] == 0 and tb.m.isr == 0
    await tb.run_cycles(5)


# ======================================================================
# Per-instruction timing (spec checks)
# ======================================================================
@cocotb.test()
async def test_delay_exact_cycles(dut):
    """DRIVE; DELAY n; DRIVE -> the two writes are max(n,2)+1 cycles apart."""
    for k, n in enumerate((0, 1, 2, 3, 4, 7, 100, 300)):
        tb = CoreTB(dut)
        await tb.start(f"DRIVE p0, 1\nDELAY {n}\nDRIVE p0, 0\nhere: JUMP here", clock=(k == 0))
        await tb.run_cycles(max(n, 2) + 6)
        (c0, _), (c1, _) = tb.writes(0)
        assert c1 - c0 == max(n, 2) + 1, f"DELAY {n}: gap {c1 - c0}"


@cocotb.test()
async def test_back_to_back_delays(dut):
    """DELAY 3; DELAY 0; DELAY 1; DELAY 5 back to back: total 3+2+2+5 cycles, nothing lost."""
    tb = CoreTB(dut)
    await tb.start("DRIVE p0, 1\nDELAY 3\nDELAY 0\nDELAY 1\nDELAY 5\nDRIVE p0, 0\nh: JUMP h")
    await tb.run_cycles(25)
    (c0, _), (c1, _) = tb.writes(0)
    assert c1 - c0 == 1 + 3 + 2 + 2 + 5


@cocotb.test()
async def test_delayr(dut):
    """DELAYR r uses the register value (min 2), and DELAYR followed by DELAY works."""
    tb = CoreTB(dut)
    await tb.start("SET r3, 9\nDRIVE p0, 1\nDELAYR r3\nDELAY 4\nDRIVE p0, 0\nSET r3, 0\n"
                   "DRIVE p1, 1\nDELAYR r3\nDRIVE p1, 0\nh: JUMP h")
    await tb.run_cycles(40)
    (a0, _), (a1, _) = tb.writes(0)
    (b0, _), (b1, _) = tb.writes(1)
    assert a1 - a0 == 1 + 9 + 4
    assert b1 - b0 == 1 + 2


@cocotb.test()
async def test_jump_has_no_penalty(dut):
    """A 3-instruction loop with a JUMP repeats every 3 cycles."""
    tb = CoreTB(dut)
    await tb.start("loop: DRIVE p5, 1\nDRIVE p5, 0\nJUMP loop")
    await tb.run_cycles(40)
    rises = [c for c, v in tb.writes(5) if v == 1]
    assert {b - a for a, b in zip(rises, rises[1:])} == {3}


@cocotb.test()
async def test_set_dec_jnz_loop(dut):
    """SET r1,5; loop body runs exactly 5 times; JNZ falls through on 0."""
    tb = CoreTB(dut)
    await tb.start("SET r1, 5\nloop: DRIVE p1, 1\nDEC r1\nJNZ r1, loop\nDRIVE p2, 1\nh: JUMP h")
    await tb.run_cycles(30)
    assert len(tb.writes(1)) == 5
    assert len(tb.writes(2)) == 1
    starts = [c for c, _ in tb.writes(1)]
    assert {b - a for a, b in zip(starts, starts[1:])} == {3}


@cocotb.test()
async def test_jz_and_dec_wrap(dut):
    """JZ jumps only on zero; DEC wraps 0 -> 255."""
    tb = CoreTB(dut)
    await tb.start("SET r3, 0\nJZ r3, z\nDRIVE p0, 1\nz: DEC r3\nJZ r3, bad\nDRIVE p1, 1\n"
                   "h: JUMP h\nbad: DRIVE p2, 1\nJUMP h")
    await tb.run_cycles(15)
    assert tb.writes(0) == [] and tb.writes(2) == []
    assert len(tb.writes(1)) == 1
    assert tb.m.regs[3] == 255


@cocotb.test()
async def test_wait(dut):
    """WAIT stalls until the pin matches, then the next instruction runs the next cycle."""
    tb = CoreTB(dut)
    await tb.start("WAIT in3, 1\nDRIVE p0, 1\nWAIT in3, 0\nDRIVE p0, 0\nh: JUMP h")
    pin = 8 + 7 + 2     # in3
    await tb.run_cycles(20)
    assert tb.writes(0) == [], "WAIT returned early"
    t = tb.n
    tb.inp.pins = 1 << pin
    await tb.run_cycles(3)
    assert tb.writes(0) == [(t + 1, 1)]
    await tb.run_cycles(10)
    tb.inp.pins = 0
    t = tb.n
    await tb.run_cycles(3)
    assert tb.writes(0)[-1] == (t + 1, 0)


@cocotb.test()
async def test_jpin(dut):
    """JPIN jumps when the pin is 1 and falls through when it is 0."""
    tb = CoreTB(dut)
    await tb.start("loop: JPIN p9, one\nDRIVE p0, 0\nJUMP loop\none: DRIVE p0, 1\nJUMP loop")
    for level in (0, 1, 0, 1):
        tb.inp.pins = level << 9
        await tb.run_cycles(12)
        assert tb.writes(0)[-1][1] == level


@cocotb.test()
async def test_pull_out_msb_first(dut):
    """PULL then 8x OUT sends the byte MSB first; OUT after 8 bits sends 0."""
    tb = CoreTB(dut)
    prog = "loop: PULL\n" + "OUT p6\n" * 9 + "JUMP loop"
    await tb.start(prog)
    data = [0xA5, 0x01, 0x80, 0xFF]
    for b in data:
        tb.inp.tx_push, tb.inp.tx_data = 1, b
        await tb.cycle()
    tb.inp.tx_push = 0
    await tb.run_cycles(60)
    bits = [v for _, v in tb.writes(6)]
    exp = []
    for b in data:
        exp += [(b >> (7 - k)) & 1 for k in range(8)] + [0]
    assert bits == exp


@cocotb.test()
async def test_in_push(dut):
    """8x IN then PUSH builds the byte MSB first (first bit sampled = bit 7)."""
    tb = CoreTB(dut)
    pin = 16
    await tb.start("loop: " + "IN p16\n" * 8 + "PUSH\nJUMP loop")
    rng = seed_rng("inpush")
    sent = []
    t_end = 0
    for _ in range(tb.fd):              # nobody pops, so send at most one FIFO-full
        byte = rng.getrandbits(8)
        sent.append(byte)
        # wait until the program is at the first IN, then feed one bit per cycle
        while tb.m.pc != 0 or not tb.m.fetched:
            await tb.cycle()
        for k in range(8):
            tb.inp.pins = ((byte >> (7 - k)) & 1) << pin
            await tb.cycle()
        await tb.run_cycles(1)
    assert [b for _, b in tb.push_log] == sent


@cocotb.test()
async def test_push_full_drop_and_block(dut):
    """RX FIFO full: push_block=0 drops with an overflow pulse; push_block=1 stalls until space."""
    tb = CoreTB(dut)
    await tb.start("loop: IN p0\nPUSH\nJUMP loop")
    tb.inp.pins = 1
    await tb.run_cycles(3 * tb.fd + 10)
    assert len(tb.push_log) == tb.fd
    # now block mode: the core must stall on PUSH
    tb.inp.push_block = 1
    await tb.run_cycles(10)
    assert tb.m.ir >> 12 == OPCODES["PUSH"] and tb.dut.stalled.value == 1
    pushes = len(tb.push_log)
    tb.inp.rx_pop = 1
    await tb.cycle()
    tb.inp.rx_pop = 0
    await tb.run_cycles(4)
    assert len(tb.push_log) == pushes + 1, "stalled PUSH did not complete once space freed"


@cocotb.test()
async def test_popr_stall(dut):
    """POPR stalls on an empty TX FIFO and completes the cycle a byte is available."""
    tb = CoreTB(dut)
    await tb.start("POPR r2\nDRIVE p0, 1\nh: JUMP h")
    await tb.run_cycles(15)
    assert tb.writes(0) == []
    tb.inp.tx_push, tb.inp.tx_data = 1, 0x3C
    await tb.cycle()
    tb.inp.tx_push = 0
    await tb.run_cycles(4)
    assert tb.m.regs[2] == 0x3C and len(tb.writes(0)) == 1


@cocotb.test()
async def test_unused_bits_ignored(dut):
    """Junk in the unused bits of each instruction does not change behaviour."""
    tb = CoreTB(dut)
    words = assemble("SET r1, 3\nloop: DRIVE p2, 1\nDEC r1\nJNZ r1, loop\nPUSH\nNOP\nh: JUMP h")
    junk = [w for w in words]
    junk[1] |= 0x007E          # DRIVE: bits [6:1] unused
    junk[2] |= 0x00FF          # DEC: bits [7:0] unused
    junk[4] |= 0x0FFF          # PUSH: bits [11:0] unused
    junk[5] |= 0x0FFF          # NOP
    await tb.start(words=junk)
    await tb.run_cycles(20)
    assert len(tb.writes(2)) == 3 and len(tb.push_log) == 1


# ======================================================================
# Protocol programs (spec-level waveform checks)
# ======================================================================
UART_TX = """
; 8N1 UART TX on out1, B cycles per bit. Host sends bytes bit-reversed
; (MSB-first OUT), so the wire order is LSB first.
        DRIVE out1, 1
next:   PULL                    ; stall here between bytes
        DRIVE out1, 0           ; start bit
        SET   r1, 8
        DELAY {d_start}
bit:    OUT   out1
        DELAY {d_bit}
        DEC   r1
        JNZ   r1, bit
        DRIVE out1, 1           ; stop bit
        DELAY {d_stop}
        JUMP  next
"""


def rev8(b):
    return int(f"{b:08b}"[::-1], 2)


@cocotb.test()
async def test_uart_tx_program(dut):
    """UART TX program: decode the out1 waveform; every bit is exactly B cycles."""
    B = 12
    tb = CoreTB(dut)
    await tb.start(UART_TX.format(d_start=B - 2, d_bit=B - 3, d_stop=B - 3))
    pin = 8                       # out1
    data = [0x55, 0x00, 0xFF, 0xA3, 0x5A]
    pending = [rev8(b) for b in data]

    def feed(tb_):
        tb_.inp.tx_push = 0
        if pending and len(tb_.m.txq) < tb_.fd and tb_.n % 7 == 0:
            tb_.inp.tx_push, tb_.inp.tx_data = 1, pending.pop(0)

    tb.hook = feed
    await tb.run_cycles(len(data) * 10 * B + 200)
    # rebuild the pin level per cycle from the write log (pin changes one edge later)
    level, trace, w = 1, [], {c: v for c, p, v in tb.pin_log if p == pin}
    for c in range(tb.n):
        trace.append(level)
        if c in w:
            level = w[c]
    from uart_model import decode_trace
    frames = decode_trace(trace, B)
    assert [f[1] for f in frames] == data
    assert all(f[2] for f in frames)
    # exact bit length: every level change inside a frame is a multiple of B
    changes = [c for c in range(1, len(trace)) if trace[c] != trace[c - 1]]
    first = changes[0]
    for c in changes:
        assert (c - first) % B == 0, f"edge at {c} is off the {B}-cycle bit grid"


SPI_M0 = """
; SPI mode 0 master, full duplex, 1 byte per PULL. CS=uio0 SCK=uio1 MOSI=uio2 MISO=in1
        DRIVE uio0, 1
        DRIVE uio1, 0
next:   PULL
        DRIVE uio0, 0
        SET   r1, 8
bit:    OUT   uio2
        DRIVE uio1, 1           ; rising edge: slave samples MOSI, master samples MISO
        IN    in1
        DRIVE uio1, 0
        DEC   r1
        JNZ   r1, bit
        PUSH
        DRIVE uio0, 1
        JUMP  next
"""


@cocotb.test()
async def test_spi_mode0_program(dut):
    """SPI mode 0 master against a Python slave: both directions exchange the right bytes."""
    tb = CoreTB(dut)
    await tb.start(SPI_M0)
    CS, SCK, MOSI, MISO = 0, 1, 2, 15
    master_tx = [0xA5, 0x3C, 0xFF, 0x00]
    slave_tx = [0x96, 0x01, 0x7E, 0xC3]
    for b in master_tx:
        tb.inp.tx_push, tb.inp.tx_data = 1, b
        await tb.cycle()
    tb.inp.tx_push = 0
    st = dict(cs=1, sck=0, mosi=0, sbyte=0, sbit=0, rx=[], cur=0, nbits=0)

    def slave(tb_):
        # apply pin writes from the previous cycle (pins change on that edge)
        for c, p, v in tb_.pin_log:
            if c != tb_.n - 1:
                continue
            if p == CS:
                if st["cs"] and not v:              # select: present MSB of next byte
                    st["sbit"], st["cur"], st["nbits"] = 7, 0, 0
                st["cs"] = v
            elif p == MOSI:
                st["mosi"] = v
            elif p == SCK:
                if v and not st["sck"] and not st["cs"]:     # rising: sample MOSI
                    st["cur"] = (st["cur"] << 1) | st["mosi"]
                    st["nbits"] += 1
                    if st["nbits"] == 8:
                        st["rx"].append(st["cur"])
                if not v and st["sck"] and not st["cs"]:     # falling: shift out next
                    st["sbit"] -= 1
                st["sck"] = v
        miso = 0
        if not st["cs"] and st["sbyte"] < len(slave_tx) and st["sbit"] >= 0:
            miso = (slave_tx[st["sbyte"]] >> st["sbit"]) & 1
        if st["cs"] and st["sbit"] < 0:
            st["sbyte"] += 1
            st["sbit"] = 7
        tb_.inp.pins = miso << MISO
        tb_.inp.rx_pop = 0

    tb.hook = slave
    await tb.run_cycles(400)
    assert st["rx"] == master_tx, f"slave got {st['rx']}"
    assert [b for _, b in tb.push_log] == slave_tx


# ======================================================================
# Random programs vs model
# ======================================================================
def random_program(rng, depth, length):
    words = []
    for _ in range(length):
        op = rng.randrange(16)
        w = (op << 12) | rng.getrandbits(12)             # junk in unused bits too
        if op == OPCODES["DELAY"]:
            w = (op << 12) | rng.randrange(0, 24)
        if op in (OPCODES["JUMP"], OPCODES["JNZ"], OPCODES["JZ"], OPCODES["JPIN"]):
            w = (w & ~0x7F) | rng.randrange(length)
        if op == OPCODES["SET"]:
            w = (w & ~0xFF) | rng.choice([0, 1, 2, 3, rng.getrandbits(8)])
        if op in (OPCODES["SET"], OPCODES["DEC"], OPCODES["JNZ"], OPCODES["JZ"],
                  OPCODES["POPR"], OPCODES["DELAYR"]) and rng.random() < 0.7:
            w = (w & ~0x0F00) | (rng.randrange(4) << 8)  # reuse a few registers
        words.append(w)
    return words


@cocotb.test()
async def test_random_programs(dut):
    """150 random programs x 400 cycles, random pins/FIFO traffic/halts/resets, lock-step vs model."""
    rng = seed_rng("rndprog")
    total_ops = {}
    for prog_i in range(150):
        tb = CoreTB(dut)
        length = rng.randint(4, tb.depth)
        start = rng.randrange(length)
        await tb.start(words=random_program(rng, tb.depth, length), start_addr=start,
                       clock=(prog_i == 0))
        tb.inp.push_block = rng.getrandbits(1)
        p_pin, p_tx, p_rx = rng.random() * 0.3, rng.random() * 0.4, rng.random() * 0.4

        def stim(tb_, rng=rng):
            i = tb_.inp
            if rng.random() < p_pin:
                i.pins ^= 1 << rng.randrange(32)
            i.tx_push, i.tx_data = int(rng.random() < p_tx), rng.getrandbits(8)
            i.rx_pop = int(rng.random() < p_rx)
            i.rst = int(rng.random() < 0.003)
            if rng.random() < 0.01:
                i.run ^= 1
            if rng.random() < 0.005:
                i.push_block ^= 1

        tb.hook = stim
        await tb.run_cycles(400)
        for k, c in tb.ops.items():
            total_ops[k] = total_ops.get(k, 0) + c
    missing = [op for op in range(16) if total_ops.get(op, 0) == 0]
    assert not missing, f"opcodes never executed: {missing}"
    dut._log.info("executed opcode histogram: %s",
                  {disasm(k << 12).split()[0]: v for k, v in sorted(total_ops.items())})
