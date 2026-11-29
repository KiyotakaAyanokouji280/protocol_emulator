"""Cycle-accurate Python reference model of bb_core plus the two FIFOs of the
core testbench harness (verif/bb_core/tb_core.sv).

The model is written from the spec (docs/isa.md), not from the RTL. The core
testbench compares the RTL against it on every cycle: PC, IR, the
combinational control outputs, and all architectural state.

Usage:
    m = CoreModel(prog_depth=64, num_regs=16, fifo_depth=8)
    m.mem[:len(prog)] = prog
    out = m.step(Inputs(...))     # one clock cycle
"""
from collections import deque
from dataclasses import dataclass

from bb_isa import OPCODES as OP

OP_NOP, OP_DELAY, OP_DRIVE, OP_WAIT = OP["NOP"], OP["DELAY"], OP["DRIVE"], OP["WAIT"]
OP_JUMP, OP_JNZ, OP_JPIN, OP_SET = OP["JUMP"], OP["JNZ"], OP["JPIN"], OP["SET"]
OP_DEC, OP_POPR, OP_PULL, OP_OUT = OP["DEC"], OP["POPR"], OP["PULL"], OP["OUT"]
OP_IN, OP_PUSH, OP_JZ, OP_DELAYR = OP["IN"], OP["PUSH"], OP["JZ"], OP["DELAYR"]


@dataclass
class Inputs:
    rst: int = 0
    run: int = 1
    start_addr: int = 0
    push_block: int = 0
    pins: int = 0          # 32-bit vector, pin i = bit i
    tx_push: int = 0       # testbench pushes tx_data into the TX FIFO
    tx_data: int = 0
    rx_pop: int = 0        # testbench pops the RX FIFO


@dataclass
class Outputs:
    pc: int
    ir: int
    executing: int
    stalled: int
    pin_wr_en: int
    pin_wr_idx: int
    pin_wr_val: int
    txf_rd_en: int
    rxf_wr_en: int
    rxf_wr_data: int
    ovf_pulse: int
    rx_popped: object      # value popped by the testbench this cycle, or None


class CoreModel:
    def __init__(self, prog_depth=64, num_regs=16, fifo_depth=8, data_w=8):
        self.depth = prog_depth
        self.num_regs = num_regs
        self.fifo_depth = fifo_depth
        self.data_w = data_w
        self.mask = (1 << data_w) - 1
        self.mem = [0] * prog_depth
        self.txq = deque()
        self.rxq = deque()
        self._reset(0)

    def _reset(self, start):
        self.pc = start
        self.ir = 0
        self.fetched = 0
        self.regs = [0] * self.num_regs
        self.osr = 0
        self.isr = 0
        self.d_active = 0
        self.d_cnt = 0

    def reg(self, r):
        return self.regs[r] if r < self.num_regs else 0

    def step(self, i: Inputs) -> Outputs:
        ir = self.ir
        op = (ir >> 12) & 0xF
        pin = (ir >> 7) & 0x1F
        lvl = ir & 1
        r = (ir >> 8) & 0xF
        imm = ir & 0xFF
        n12 = ir & 0xFFF
        tgt = ir & (self.depth - 1)

        executing = int(bool(i.run and self.fetched))
        pin_val = (i.pins >> pin) & 1
        rval = self.reg(r)
        tx_empty = len(self.txq) == 0
        tx_head = self.txq[0] if self.txq else 0
        rx_full = len(self.rxq) >= self.fifo_depth

        adv, jump = 1, 0
        gpr_we, gpr_wdata = 0, 0
        dly_en, dly_n = 0, 0
        pin_wr_en, pin_wr_val = 0, lvl
        txf_rd_en = rxf_wr_en = ovf = 0
        osr_load = osr_shift = isr_shift = isr_clear = 0

        if executing:
            if op in (OP_DELAY, OP_DELAYR):
                dly_en = 1
                dly_n = rval if op == OP_DELAYR else n12
                adv = int(bool(self.d_active and self.d_cnt == 0))
            elif op == OP_DRIVE:
                pin_wr_en = 1
            elif op == OP_WAIT:
                adv = int(pin_val == lvl)
            elif op == OP_JUMP:
                jump = 1
            elif op == OP_JNZ:
                jump = int(rval != 0)
            elif op == OP_JZ:
                jump = int(rval == 0)
            elif op == OP_JPIN:
                jump = pin_val
            elif op == OP_SET:
                gpr_we, gpr_wdata = 1, imm & self.mask
            elif op == OP_DEC:
                gpr_we, gpr_wdata = 1, (rval - 1) & self.mask
            elif op == OP_POPR:
                adv = int(not tx_empty)
                if not tx_empty:
                    gpr_we, gpr_wdata, txf_rd_en = 1, tx_head, 1
            elif op == OP_PULL:
                adv = int(not tx_empty)
                if not tx_empty:
                    osr_load, txf_rd_en = 1, 1
            elif op == OP_OUT:
                pin_wr_en = 1
                pin_wr_val = (self.osr >> (self.data_w - 1)) & 1
                osr_shift = 1
            elif op == OP_IN:
                isr_shift = 1
            elif op == OP_PUSH:
                if not rx_full:
                    rxf_wr_en, isr_clear = 1, 1
                elif i.push_block:
                    adv = 0
                else:
                    ovf, isr_clear = 1, 1

        if not executing or not adv:
            raddr = self.pc
        elif jump:
            raddr = tgt
        else:
            raddr = (self.pc + 1) % self.depth

        out = Outputs(
            pc=self.pc, ir=self.ir, executing=executing,
            stalled=int(bool(executing and not adv)),
            pin_wr_en=pin_wr_en, pin_wr_idx=pin, pin_wr_val=pin_wr_val,
            txf_rd_en=txf_rd_en, rxf_wr_en=rxf_wr_en, rxf_wr_data=self.isr,
            ovf_pulse=ovf, rx_popped=None,
        )

        # ------------------------------------------------ rising edge
        # FIFO decisions use the state before the edge.
        tx_can_push = i.tx_push and len(self.txq) < self.fifo_depth
        rx_can_pop = i.rx_pop and len(self.rxq) > 0

        if i.rst:
            self._reset(i.start_addr)
            self.txq.clear()
            self.rxq.clear()
            return out

        if rx_can_pop:
            out.rx_popped = self.rxq.popleft()
        if txf_rd_en:
            self.txq.popleft()
        if tx_can_push:
            self.txq.append(i.tx_data & self.mask)
        if rxf_wr_en:
            self.rxq.append(self.isr)

        if gpr_we and r < self.num_regs:
            self.regs[r] = gpr_wdata

        if not dly_en:
            self.d_active, self.d_cnt = 0, 0
        elif not self.d_active:
            self.d_active, self.d_cnt = 1, max(dly_n - 2, 0)
        elif self.d_cnt == 0:
            self.d_active = 0
        else:
            self.d_cnt -= 1

        if osr_load:
            self.osr = tx_head
        elif osr_shift:
            self.osr = (self.osr << 1) & self.mask

        if isr_clear:
            self.isr = 0
        elif isr_shift:
            self.isr = ((self.isr << 1) | pin_val) & self.mask

        self.fetched = int(bool(i.run))
        if i.run:
            self.pc = raddr
            self.ir = self.mem[raddr]
        return out
