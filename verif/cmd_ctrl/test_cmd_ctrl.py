"""cmd_ctrl block tests (with real imem, FIFOs and config_regs in tb_cmd_ctrl.sv).

The test plays both frame_rx (it drives hdr/pl/end/abort events) and the core
(TX FIFO pops, RX FIFO pushes, overflow pulses). HostModel is a cycle-level
model of the command controller written from architecture.md section 13. On
every cycle CmdTB.cycle() checks the response request and all visible state
(running, config, ovf flag, FIFO flags, core_reset) against the model.

Directed tests check each command and each NAK code by value; the random test
throws thousands of mixed frames (good, bad checksum, wrong length, unknown,
aborted, dropped) at it while the "core" randomly pops and pushes.
"""
from collections import deque

import cocotb

from tbutil import param, seed_rng, start_clock, settle, tick, reset
from frames import ACK, NAK, CMD, ERR

C = CMD


class HostModel:
    def __init__(self, depth, fifo_depth):
        self.depth, self.fd = depth, fifo_depth
        self.mem = [0] * depth
        self.pin_reset()

    def pin_reset(self):
        self.running = 0
        self.od = 0
        self.start = 0
        self.push_block = 0
        self.out_idle = 0
        self.idle_apply = 0
        self.ovf = 0
        self.txc = deque()      # committed TX data
        self.txt = []           # tentative TX data
        self.rx = deque()
        self.cmd = self.len = 0
        self.buf = [0, 0, 0]
        self.bidx = 0
        self.push_ok = 0
        self.accepted = 0

    # combinational decision for an end event
    def decide(self, csum_ok):
        cmd, n = self.cmd, self.len
        lens = {C["WRITE_MEM"]: 3, C["READ_MEM"]: 1, C["POP_RX"]: 0, C["STATUS"]: 0,
                C["WRITE_CONFIG"]: 2, C["RUN"]: 0, C["HALT"]: 0, C["CORE_RESET"]: 0}
        halted_only = (C["WRITE_MEM"], C["READ_MEM"], C["WRITE_CONFIG"])
        b0, b1, b2 = self.buf
        if not csum_ok:
            return ERR["CSUM"]
        if cmd not in lens and cmd != C["PUSH_TX"]:
            return ERR["UNKNOWN"]
        if cmd in lens and n != lens[cmd]:
            return ERR["BAD_LEN"]
        if cmd in halted_only and self.running:
            return ERR["RUNNING"]
        if cmd in (C["WRITE_MEM"], C["READ_MEM"]) and b0 >= self.depth:
            return ERR["BAD_ADDR"]
        if cmd == C["WRITE_CONFIG"]:
            if b0 not in (0, 1, 2, 3) or (b0 == 1 and b1 >= self.depth):
                return ERR["BAD_ADDR"]
        if cmd == C["POP_RX"] and not self.rx:
            return ERR["RX_EMPTY"]
        return 0

    def flags(self):
        tx_full = len(self.txc) + len(self.txt) == self.fd
        return (self.running | (self.ovf << 1) | (int(tx_full) << 2) | (int(not self.rx) << 3)
                | (int(not self.txc) << 4) | (int(len(self.rx) == self.fd) << 5))

    def step(self, ev):
        """ev: dict(hdr, cmd, len, pl, data, end, csum_ok, abort, rsp_ready,
        core_pop, core_push, core_data, core_ovf). Returns (response or None, core_reset)."""
        rsp, core_reset = None, 0
        is_push = self.cmd == C["PUSH_TX"]
        tx_full = len(self.txc) + len(self.txt) >= self.fd
        tx_wr = ev["pl"] and is_push and self.push_ok and not tx_full

        exec_, err, go = 0, 0, ev["end"] and ev["rsp_ready"]
        if ev["end"]:
            err = self.decide(ev["csum_ok"])
        if go:
            exec_ = err == 0
            if not exec_:
                rsp = (NAK, [err])
            else:
                c = self.cmd
                if c == C["READ_MEM"]:
                    w = self.mem[self.buf[0]]
                    rsp = (ACK, [w >> 8, w & 0xFF])
                elif c == C["PUSH_TX"]:
                    rsp = (ACK, [self.accepted])
                elif c == C["POP_RX"]:
                    rsp = (ACK, [self.rx[0]])
                elif c == C["STATUS"]:
                    rsp = (ACK, [self.flags(), len(self.txc), len(self.rx)])
                else:
                    rsp = (ACK, [])
        rollback = is_push and ((ev["end"] and not exec_) or ev["abort"])
        commit = exec_ and is_push

        # ---------------- edge
        c = self.cmd
        run_set = exec_ and c == C["RUN"]
        run_clr = exec_ and c in (C["HALT"], C["CORE_RESET"])
        core_reset = int(bool(exec_ and c == C["CORE_RESET"]))
        if exec_ and c == C["WRITE_MEM"]:
            self.mem[self.buf[0]] = (self.buf[1] << 8) | self.buf[2]
        self.idle_apply = int(bool(exec_ and c == C["WRITE_CONFIG"] and self.buf[0] == 3))
        if exec_ and c == C["WRITE_CONFIG"]:
            rid, val = self.buf[0], self.buf[1]
            if rid == 0:
                self.od = val
            elif rid == 1:
                self.start = val
            elif rid == 2:
                self.push_block = val & 1
            elif rid == 3:
                self.out_idle = val & 0x7F
        # FIFOs (pre-edge decisions)
        core_pop = ev["core_pop"] and len(self.txc) > 0
        rx_full = len(self.rx) >= self.fd
        core_push = ev["core_push"] and not rx_full
        pop_rx = exec_ and c == C["POP_RX"]
        if core_reset:
            self.txc.clear(); self.txt = []; self.rx.clear()
        else:
            if core_pop:
                self.txc.popleft()
            if tx_wr:
                self.txt.append(ev["data"])
            if rollback:
                self.txt = []
            elif commit:
                self.txc.extend(self.txt); self.txt = []
            if pop_rx:
                self.rx.popleft()
            if core_push:
                self.rx.append(ev["core_data"])
        # config_regs status bits
        if run_clr:
            self.running = 0
        elif run_set:
            self.running = 1
        if ev["core_ovf"]:
            self.ovf = 1
        elif exec_ and c == C["STATUS"]:
            self.ovf = 0
        # per-frame state
        if ev["hdr"]:
            self.cmd, self.len = ev["cmd"], ev["len"]
            self.bidx, self.push_ok, self.accepted = 0, 1, 0
        elif ev["pl"]:
            if self.bidx < 3:
                self.buf[self.bidx] = ev["data"]
                self.bidx += 1
            if is_push:
                if tx_wr:
                    self.accepted += 1
                else:
                    self.push_ok = 0
        return rsp, core_reset


class CmdTB:
    def __init__(self, dut):
        self.dut = dut
        self.depth = param(dut, "PROG_DEPTH")
        self.fd = 1 << param(dut, "FIFO_LOG2")
        self.m = HostModel(self.depth, self.fd)
        self.rng = seed_rng("cmd")
        self.core_pop_p = 0.0
        self.core_push_p = 0.0
        self.core_ovf_p = 0.0
        self.rsp_ready_p = 1.0
        self.responses = []
        self.popped = []
        self.n = 0

    async def start(self):
        d = self.dut
        await start_clock(d)
        for s in ("hdr_valid", "hdr_cmd", "hdr_len", "pl_valid", "pl_data", "end_valid",
                  "csum_ok", "abort", "rsp_ready", "core_tx_pop", "core_rx_push",
                  "core_rx_data", "core_ovf", "core_raddr"):
            getattr(d, s).value = 0
        d.rst.value = 0
        await reset(d)
        # give every word a defined value (memory is not reset)
        for a in range(self.depth):
            await self.frame(C["WRITE_MEM"], [a, 0, 0])

    async def cycle(self, hdr=0, cmd=0, ln=0, pl=0, data=0, end=0, csum_ok=1, abort=0):
        d, r = self.dut, self.rng
        ev = dict(hdr=hdr, cmd=cmd, len=ln, pl=pl, data=data, end=end, csum_ok=csum_ok,
                  abort=abort, rsp_ready=int(r.random() < self.rsp_ready_p),
                  core_pop=int(r.random() < self.core_pop_p),
                  core_push=int(r.random() < self.core_push_p),
                  core_data=r.getrandbits(8),
                  core_ovf=int(r.random() < self.core_ovf_p))
        d.hdr_valid.value, d.hdr_cmd.value, d.hdr_len.value = hdr, cmd, ln
        d.pl_valid.value, d.pl_data.value = pl, data
        d.end_valid.value, d.csum_ok.value, d.abort.value = end, csum_ok, abort
        d.rsp_ready.value = ev["rsp_ready"]
        d.core_tx_pop.value = ev["core_pop"]
        d.core_rx_push.value, d.core_rx_data.value = ev["core_push"], ev["core_data"]
        d.core_ovf.value = ev["core_ovf"]
        await settle()
        m = self.m
        tag = f"cycle {self.n}"
        # state checks (pre-edge)
        assert int(d.running.value) == m.running, tag + " running"
        assert int(d.od_mask.value) == m.od, tag + " od_mask"
        assert int(d.start_addr.value) == m.start, tag + " start_addr"
        assert int(d.push_block.value) == m.push_block, tag + " push_block"
        assert int(d.ovf_sticky.value) == m.ovf, tag + " ovf"
        assert int(d.out_idle.value) == m.out_idle, tag + " out_idle"
        assert int(d.out_idle_apply.value) == m.idle_apply, tag + " out_idle_apply"
        assert int(d.core_tx_empty.value) == int(not m.txc), tag + " tx_empty"
        if m.txc:
            assert int(d.core_tx_data.value) == m.txc[0], tag + " tx head"
        assert int(d.core_rx_full.value) == int(len(m.rx) == self.fd), tag + " rx_full"
        if ev["core_pop"] and m.txc:
            self.popped.append(m.txc[0])
        exp_rsp, exp_cr = m.step(ev)
        assert int(d.rsp_valid.value) == int(exp_rsp is not None), tag + " rsp_valid"
        assert int(d.core_reset.value) == exp_cr, tag + " core_reset"
        got = None
        if exp_rsp is not None:
            n = int(d.rsp_len.value)
            data_b = [int(x.value) for x in (d.rsp_d0, d.rsp_d1, d.rsp_d2)][:n]
            got = (int(d.rsp_status.value), data_b)
            assert got == exp_rsp, f"{tag}: response {got} != model {exp_rsp}"
            self.responses.append(got)
        await tick(d)
        self.n += 1
        return got

    async def idle(self, n=1):
        for _ in range(n):
            await self.cycle()

    async def frame(self, cmd, payload=(), csum_ok=1, gap=0, abort_after=None, ready_p=None):
        """Send one frame as events. Returns the response (status, data) or None."""
        old = self.rsp_ready_p
        await self.cycle(hdr=1, cmd=cmd, ln=len(payload))
        for i, b in enumerate(payload):
            await self.idle(gap)
            if abort_after is not None and i == abort_after:
                await self.cycle(abort=1)
                return None
            await self.cycle(pl=1, data=b)
        await self.idle(gap)
        if abort_after is not None:
            await self.cycle(abort=1)
            return None
        if ready_p is not None:
            self.rsp_ready_p = ready_p
        rsp = await self.cycle(end=1, csum_ok=csum_ok)
        self.rsp_ready_p = old
        await self.idle(1)
        return rsp


# ------------------------------------------------------------------ directed
@cocotb.test()
async def test_write_read_mem(dut):
    """WRITE_MEM then READ_MEM round-trips every address while halted."""
    tb = CmdTB(dut)
    await tb.start()
    for a in range(tb.depth):
        w = (a * 0x1357 + 0x2468) & 0xFFFF
        assert await tb.frame(C["WRITE_MEM"], [a, w >> 8, w & 0xFF]) == (ACK, [])
    for a in range(tb.depth):
        w = (a * 0x1357 + 0x2468) & 0xFFFF
        assert await tb.frame(C["READ_MEM"], [a]) == (ACK, [w >> 8, w & 0xFF])


@cocotb.test()
async def test_nak_codes(dut):
    """Every NAK code, and the priority order csum > unknown > len > running > addr."""
    tb = CmdTB(dut)
    await tb.start()
    E = ERR
    assert await tb.frame(C["WRITE_MEM"], [1, 2, 3], csum_ok=0) == (NAK, [E["CSUM"]])
    assert await tb.frame(0x77, [], csum_ok=0) == (NAK, [E["CSUM"]])
    assert await tb.frame(0x00, []) == (NAK, [E["UNKNOWN"]])
    assert await tb.frame(0x0A, [1]) == (NAK, [E["UNKNOWN"]])
    assert await tb.frame(C["WRITE_MEM"], [1, 2]) == (NAK, [E["BAD_LEN"]])
    assert await tb.frame(C["STATUS"], [0]) == (NAK, [E["BAD_LEN"]])
    assert await tb.frame(C["READ_MEM"], [tb.depth]) == (NAK, [E["BAD_ADDR"]])
    assert await tb.frame(C["WRITE_MEM"], [0xFF, 0, 0]) == (NAK, [E["BAD_ADDR"]])
    assert await tb.frame(C["WRITE_CONFIG"], [0x04, 0]) == (NAK, [E["BAD_ADDR"]])
    assert await tb.frame(C["WRITE_CONFIG"], [0x01, tb.depth]) == (NAK, [E["BAD_ADDR"]])
    assert await tb.frame(C["POP_RX"], []) == (NAK, [E["RX_EMPTY"]])
    assert await tb.frame(C["RUN"], []) == (ACK, [])
    assert await tb.frame(C["WRITE_MEM"], [0xFF, 0, 0]) == (NAK, [E["RUNNING"]])   # running > addr
    assert await tb.frame(C["READ_MEM"], [0]) == (NAK, [E["RUNNING"]])
    assert await tb.frame(C["WRITE_CONFIG"], [0, 1]) == (NAK, [E["RUNNING"]])
    assert await tb.frame(C["WRITE_MEM"], [0, 0]) == (NAK, [E["BAD_LEN"]])         # len > running


@cocotb.test()
async def test_bad_csum_has_no_side_effect(dut):
    """A WRITE_MEM / WRITE_CONFIG / RUN with a bad checksum changes nothing."""
    tb = CmdTB(dut)
    await tb.start()
    await tb.frame(C["WRITE_MEM"], [4, 0xAB, 0xCD], csum_ok=0)
    await tb.frame(C["WRITE_CONFIG"], [0, 0xFF], csum_ok=0)
    await tb.frame(C["RUN"], [], csum_ok=0)
    assert await tb.frame(C["READ_MEM"], [4]) == (ACK, [0, 0])
    assert int(dut.od_mask.value) == 0 and int(dut.running.value) == 0


@cocotb.test()
async def test_config_and_run_control(dut):
    """WRITE_CONFIG of each ID, RUN, HALT, CORE_RESET (halts, clears FIFOs, keeps config)."""
    tb = CmdTB(dut)
    await tb.start()
    assert await tb.frame(C["WRITE_CONFIG"], [0, 0x0F]) == (ACK, [])
    assert await tb.frame(C["WRITE_CONFIG"], [1, tb.depth - 1]) == (ACK, [])
    assert await tb.frame(C["WRITE_CONFIG"], [2, 1]) == (ACK, [])
    assert await tb.frame(C["WRITE_CONFIG"], [3, 0xFF]) == (ACK, [])
    assert int(dut.out_idle.value) == 0x7F
    assert await tb.frame(C["PUSH_TX"], [1, 2, 3]) == (ACK, [3])
    assert await tb.frame(C["RUN"], []) == (ACK, [])
    assert int(dut.running.value) == 1
    assert await tb.frame(C["HALT"], []) == (ACK, [])
    assert int(dut.running.value) == 0
    await tb.frame(C["RUN"], [])
    assert await tb.frame(C["CORE_RESET"], []) == (ACK, [])
    assert int(dut.running.value) == 0
    assert await tb.frame(C["STATUS"], []) == (ACK, [0x18, 0, 0])   # both FIFOs empty
    assert int(dut.od_mask.value) == 0x0F and int(dut.start_addr.value) == tb.depth - 1


@cocotb.test()
async def test_push_tx(dut):
    """PUSH_TX: bytes only visible to the core after a good end; partial accept; prefix rule."""
    tb = CmdTB(dut)
    await tb.start()
    # tentative bytes are invisible during the frame (checked by the model every cycle)
    assert await tb.frame(C["PUSH_TX"], [10, 11, 12], gap=3) == (ACK, [3])
    # bad checksum: rolled back
    assert await tb.frame(C["PUSH_TX"], [20, 21], csum_ok=0) == (NAK, [ERR["CSUM"]])
    # abort mid-payload: rolled back, no response
    assert await tb.frame(C["PUSH_TX"], [30, 31, 32], abort_after=2) is None
    # more than fits: only the free space is accepted
    rsp = await tb.frame(C["PUSH_TX"], list(range(40, 40 + tb.fd)))
    assert rsp == (ACK, [tb.fd - 3])
    # STATUS: TX full, 8 committed
    st = await tb.frame(C["STATUS"], [])
    assert st[1][0] & 0x04 and st[1][1] == tb.fd
    # core drains everything in order
    tb.core_pop_p = 1.0
    await tb.idle(tb.fd + 2)
    tb.core_pop_p = 0.0
    assert tb.popped == [10, 11, 12] + list(range(40, 40 + tb.fd - 3))


@cocotb.test()
async def test_push_tx_prefix_rule(dut):
    """Once a byte is refused, later bytes are refused even if the core frees space."""
    tb = CmdTB(dut)
    await tb.start()
    await tb.frame(C["PUSH_TX"], list(range(tb.fd)))         # fill
    payload = [0xA0, 0xA1, 0xA2, 0xA3]
    await tb.cycle(hdr=1, cmd=C["PUSH_TX"], ln=len(payload))
    await tb.cycle(pl=1, data=payload[0])                     # refused (full)
    tb.core_pop_p = 1.0
    await tb.idle(3)                                          # core frees 3 slots
    tb.core_pop_p = 0.0
    for b in payload[1:]:
        await tb.cycle(pl=1, data=b)                          # still refused
    rsp = await tb.cycle(end=1, csum_ok=1)
    assert rsp == (ACK, [0])


@cocotb.test()
async def test_pop_rx_and_status(dut):
    """Core pushes bytes; POP_RX returns them in order; STATUS counts and the sticky overflow."""
    tb = CmdTB(dut)
    await tb.start()
    tb.core_push_p = 1.0
    await tb.idle(3)
    tb.core_push_p = 0.0
    st = await tb.frame(C["STATUS"], [])
    assert st == (ACK, [0x10, 0, 3])
    expected = list(tb.m.rx)
    got = [(await tb.frame(C["POP_RX"], []))[1][0] for _ in range(3)]
    assert got == expected
    assert await tb.frame(C["POP_RX"], []) == (NAK, [ERR["RX_EMPTY"]])
    # sticky overflow: set by the core, reported once, cleared by STATUS
    await tb.cycle()
    dut.core_ovf.value = 1
    tb.core_ovf_p = 1.0
    await tb.cycle()
    tb.core_ovf_p = 0.0
    assert (await tb.frame(C["STATUS"], []))[1][0] & 0x02
    assert not (await tb.frame(C["STATUS"], []))[1][0] & 0x02


@cocotb.test()
async def test_ovf_set_beats_status_clear(dut):
    """An overflow in the same cycle as the STATUS read is kept for the next STATUS."""
    tb = CmdTB(dut)
    await tb.start()
    await tb.cycle(hdr=1, cmd=C["STATUS"], ln=0)
    tb.core_ovf_p = 1.0
    await tb.cycle(end=1, csum_ok=1)
    tb.core_ovf_p = 0.0
    await tb.idle()
    assert (await tb.frame(C["STATUS"], []))[1][0] & 0x02


@cocotb.test()
async def test_dropped_when_tx_busy(dut):
    """A frame that ends while the response path is busy is dropped: no response, no effect."""
    tb = CmdTB(dut)
    await tb.start()
    assert await tb.frame(C["WRITE_MEM"], [9, 0x12, 0x34], ready_p=0.0) is None
    assert await tb.frame(C["PUSH_TX"], [1, 2], ready_p=0.0) is None
    assert await tb.frame(C["READ_MEM"], [9]) == (ACK, [0, 0])
    assert await tb.frame(C["STATUS"], []) == (ACK, [0x18, 0, 0])


# ------------------------------------------------------------------ random
@cocotb.test()
async def test_random_commands(dut):
    """3000 random frames with random core activity, all checked against the model."""
    tb = CmdTB(dut)
    await tb.start()
    rng = seed_rng("cmdrnd")
    tb.core_pop_p, tb.core_push_p, tb.core_ovf_p = 0.15, 0.1, 0.01
    cmds = list(C.values()) + [0x00, 0x0A, 0xFF]
    for i in range(3000):
        cmd = rng.choice(cmds)
        good_len = {C["WRITE_MEM"]: 3, C["READ_MEM"]: 1, C["WRITE_CONFIG"]: 2}.get(cmd, 0)
        n = good_len if rng.random() < 0.85 else rng.randint(0, 6)
        if cmd == C["PUSH_TX"]:
            n = rng.randint(0, 12)
        payload = [rng.getrandbits(8) for _ in range(n)]
        if cmd in (C["WRITE_MEM"], C["READ_MEM"]) and n and rng.random() < 0.9:
            payload[0] = rng.randrange(tb.depth)
        if cmd == C["WRITE_CONFIG"] and n == 2 and rng.random() < 0.8:
            payload[0] = rng.randrange(5)     # 0..3 valid, 4 invalid
            if payload[0] == 1:
                payload[1] = rng.randrange(tb.depth + 4)
        csum_ok = int(rng.random() < 0.9)
        abort_after = rng.randrange(n + 1) if (n and rng.random() < 0.05) else None
        ready_p = 0.0 if rng.random() < 0.03 else None
        await tb.frame(cmd, payload, csum_ok=csum_ok, gap=rng.randint(0, 2),
                       abort_after=abort_after, ready_p=ready_p)
    kinds = {(s, d[0] if s == NAK else None) for s, d in tb.responses}
    for code in ERR.values():
        assert (NAK, code) in kinds, f"random test never produced NAK {code}"
