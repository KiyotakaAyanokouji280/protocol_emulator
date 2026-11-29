"""fifo block tests.

Every cycle goes through FifoTB.cycle(), which drives the inputs after a
falling edge, checks the combinational flags (full/empty/count/rd_data/
overflow/underflow) against the Python model before the rising edge, then
applies the edge to the model. So every check is cycle-exact, and the random
tests compare the RTL to the model on every single cycle.
"""
from collections import deque

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

from tbutil import param, seed_rng, start_clock, settle


class Model:
    def __init__(self, depth, txn):
        self.depth, self.txn = depth, txn
        self.c = deque()      # committed (visible to reader)
        self.t = []           # tentative (TXN only)

    @property
    def full(self):
        return len(self.c) + len(self.t) == self.depth

    @property
    def empty(self):
        return len(self.c) == 0

    def edge(self, wr, data, rd, commit, rollback, clear):
        if clear:
            self.c.clear()
            self.t = []
            return
        do_w = wr and not self.full
        do_r = rd and not self.empty
        if do_r:
            self.c.popleft()
        if do_w:
            (self.t if self.txn else self.c).append(data)
        if self.txn:
            if rollback:
                self.t = []
            elif commit:
                self.c.extend(self.t)
                self.t = []


class FifoTB:
    def __init__(self, dut):
        self.dut = dut
        self.depth = 1 << param(dut, "DEPTH_LOG2")
        self.width = param(dut, "WIDTH")
        self.txn = param(dut, "TXN")
        self.m = Model(self.depth, self.txn)
        self.cycles = 0

    async def start(self):
        d = self.dut
        await start_clock(d)
        for s in ("wr_en", "wr_data", "wr_commit", "wr_rollback", "rd_en", "clear"):
            getattr(d, s).value = 0
        d.rst.value = 1
        await RisingEdge(d.clk)
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst.value = 0

    async def cycle(self, wr=0, data=0, rd=0, commit=0, rollback=0, clear=0):
        d, m = self.dut, self.m
        d.wr_en.value = wr
        d.wr_data.value = data
        d.rd_en.value = rd
        d.wr_commit.value = commit
        d.wr_rollback.value = rollback
        d.clear.value = clear
        await settle()
        tag = f"cycle {self.cycles}"
        assert int(d.full.value) == m.full, tag + " full"
        assert int(d.empty.value) == m.empty, tag + " empty"
        assert int(d.count.value) == len(m.c), tag + " count"
        assert int(d.overflow.value) == int(bool(wr and m.full)), tag + " overflow"
        assert int(d.underflow.value) == int(bool(rd and m.empty)), tag + " underflow"
        if not m.empty:
            assert int(d.rd_data.value) == m.c[0], tag + " rd_data"
        popped = m.c[0] if (rd and not m.empty) else None
        m.edge(wr, data, rd, commit, rollback, clear)
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        self.cycles += 1
        return popped


@cocotb.test()
async def test_reset_state(dut):
    tb = FifoTB(dut)
    await tb.start()
    await tb.cycle()
    assert int(dut.empty.value) == 1 and int(dut.full.value) == 0
    assert int(dut.count.value) == 0


@cocotb.test()
async def test_fill_and_drain(dut):
    """Fill to full (overflow on the extra write), then drain in order (underflow at the end)."""
    tb = FifoTB(dut)
    await tb.start()
    for i in range(tb.depth + 2):
        await tb.cycle(wr=1, data=i, commit=1)
    assert tb.m.full
    out = []
    for _ in range(tb.depth + 2):
        p = await tb.cycle(rd=1)
        if p is not None:
            out.append(p)
    assert out == list(range(tb.depth))


@cocotb.test()
async def test_simultaneous_rw(dut):
    """Read+write together: when full the write is refused, when empty the read is refused."""
    tb = FifoTB(dut)
    await tb.start()
    await tb.cycle(wr=1, rd=1, data=0x11, commit=1)      # empty: read refused
    for i in range(tb.depth - 1):
        await tb.cycle(wr=1, data=i, commit=1)
    assert tb.m.full
    await tb.cycle(wr=1, rd=1, data=0x19, commit=1)      # full: write refused
    for _ in range(3):                                    # middle: both happen
        await tb.cycle(wr=1, rd=1, data=0x12, commit=1)


@cocotb.test()
async def test_clear(dut):
    """clear empties the FIFO (including tentative data) and wins over a write."""
    tb = FifoTB(dut)
    await tb.start()
    for i in range(5):
        await tb.cycle(wr=1, data=i, commit=1)
    await tb.cycle(wr=1, data=9, clear=1)
    assert tb.m.empty
    await tb.cycle()


@cocotb.test()
async def test_txn_visibility(dut):
    """TXN=1: tentative data is invisible until commit; commit includes a same-cycle write."""
    tb = FifoTB(dut)
    if not tb.txn:
        return
    await tb.start()
    n = tb.depth                    # fill the whole FIFO tentatively
    for i in range(n - 1):
        await tb.cycle(wr=1, data=i + 1)
    assert tb.m.empty
    await tb.cycle(wr=1, data=n, commit=1)
    assert list(tb.m.c) == list(range(1, n + 1))
    await tb.cycle()


@cocotb.test()
async def test_txn_rollback(dut):
    """TXN=1: rollback discards tentative data, including a same-cycle write; rollback beats commit."""
    tb = FifoTB(dut)
    if not tb.txn:
        return
    await tb.start()
    await tb.cycle(wr=1, data=1, commit=1)
    await tb.cycle(wr=1, data=2)
    await tb.cycle(wr=1, data=3, rollback=1)
    assert list(tb.m.c) == [1] and tb.m.t == []
    await tb.cycle(wr=1, data=4)
    await tb.cycle(commit=1, rollback=1)
    assert list(tb.m.c) == [1]
    await tb.cycle(rd=1)
    await tb.cycle()


@cocotb.test()
async def test_txn_full_counts_tentative(dut):
    """TXN=1: tentative data counts toward full; a read during the transaction frees space."""
    tb = FifoTB(dut)
    if not tb.txn:
        return
    await tb.start()
    await tb.cycle(wr=1, data=0x0A, commit=1)
    for i in range(tb.depth):
        await tb.cycle(wr=1, data=i)           # last one overflows
    assert tb.m.full
    await tb.cycle(rd=1)                       # reader pops the committed byte
    await tb.cycle(wr=1, data=0x15, commit=1)  # now fits
    assert len(tb.m.c) == tb.depth


@cocotb.test()
async def test_random(dut):
    """20k random cycles against the model, with random commit/rollback/clear."""
    tb = FifoTB(dut)
    await tb.start()
    rng = seed_rng("fifo")
    for n in range(20000):
        # vary the traffic mix so the FIFO spends time near empty and near full
        phase = (n // 500) % 3
        pw = (0.8, 0.5, 0.2)[phase]
        await tb.cycle(
            wr=int(rng.random() < pw),
            data=rng.getrandbits(tb.width),
            rd=int(rng.random() < 1 - pw),
            commit=int(rng.random() < 0.3),
            rollback=int(rng.random() < 0.05),
            clear=int(rng.random() < 0.002),
        )
