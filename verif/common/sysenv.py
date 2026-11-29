"""Chip-level test environment for tt_um_kiyotakaayanokouji280_protocol_emulator.

Everything outside the chip is modelled cycle by cycle by one World loop,
which runs at every falling edge:

  1. read the chip's pads (uo_out, uio_out, uio_oe), which change right after
     the rising edge;
  2. step every attached device model (the host PC's UART, target devices);
  3. resolve the uio bus: chip drive, device push-pull drive, device
     open-drain pull-low, or the pull-up resistor. A chip driving against a
     device is recorded as CONTENTION (a test failure);
  4. drive ui_in / uio_in, which the chip samples at the next rising edge.

Invariant checks that run on every cycle, in every test:
  * no bus contention;
  * pins in the expected open-drain set (World.od_expected) are never driven high;
  * a uio pin listed in World.inputs_only is never driven by the chip;
  * no X/Z on any chip output after reset.
"""
import os

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, ClockCycles

from frames import SYNC, csum


TRACE = os.environ.get("BB_TRACE", "0") == "1"


# Pad wiring (docs/architecture.md section 2):
#   host UART RX = ui_in[1], host UART TX = uo_out[0]
#   emulator inputs in1..in7 (pin indexes 15..21) = ui_in[0], ui_in[2..7]
HOST_RX_BIT = 1
IN_TO_UI_BIT = {1: 0, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7}


def in_to_ui(vec7):
    """7-bit in1..in7 vector (bit k-1 = in k) -> ui_in bit positions."""
    ui = 0
    for k, bit in IN_TO_UI_BIT.items():
        ui |= ((vec7 >> (k - 1)) & 1) << bit
    return ui


class ChipError(AssertionError):
    pass


# ======================================================================
# World
# ======================================================================
class World:
    def __init__(self, dut, host_cpb):
        self.dut = dut
        self.t = 0
        self.devices = []
        self.pullup = 0xFF           # uio pins with a pull-up resistor
        self.in_idle = 0x7F          # level of undriven emulator inputs (bit k-1 = in k)
        self.od_expected = 0x00      # uio pins that must be open-drain
        self.inputs_only = 0x00      # uio pins the chip must never drive
        self.bus = 0xFF
        self.uo = 0
        self.uio_out = 0
        self.uio_oe = 0
        self.errors = []
        self.check_x = False
        self.host = HostUart(self, host_cpb)
        self.devices.append(self.host)
        self.uo_trace = None         # optional: list of uo_out per cycle
        self.bus_trace = None        # optional: list of bus levels per cycle

    def add(self, dev):
        self.devices.append(dev)
        return dev

    def fail(self, msg):
        self.errors.append(f"t={self.t}: {msg}")

    def check(self):
        """Raise the first recorded error (called by tests at the end)."""
        if self.errors:
            raise ChipError("; ".join(self.errors[:5]) +
                            (f" (+{len(self.errors) - 5} more)" if len(self.errors) > 5 else ""))

    async def run(self):
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            self.t += 1
            try:
                self.uo = int(d.uo_out.value)
                self.uio_out = int(d.uio_out.value)
                self.uio_oe = int(d.uio_oe.value)
            except ValueError:
                if self.check_x:
                    self.fail(f"X/Z on outputs: uo={d.uo_out.value} uio_out={d.uio_out.value} "
                              f"uio_oe={d.uio_oe.value}")
                continue
            for dev in self.devices:
                dev.step(self)
            self._resolve()
            if self.uo_trace is not None:
                self.uo_trace.append(self.uo)
            if self.bus_trace is not None:
                self.bus_trace.append(self.bus)

    def _resolve(self):
        low = drv_m = drv_v = 0
        ui_m = ui_v = 0
        for dev in self.devices:
            low |= dev.low
            if drv_m & dev.drive_mask:
                self.fail("two devices drive the same uio pin")
            drv_m |= dev.drive_mask
            drv_v |= dev.drive_val & dev.drive_mask
            ui_m |= dev.in_mask
            ui_v |= dev.in_val & dev.in_mask
        coe, cval = self.uio_oe, self.uio_out
        if coe & drv_m:
            self.fail(f"CONTENTION: chip and device both drive uio {coe & drv_m:#04x}")
        if coe & cval & low:
            self.fail(f"CONTENTION: chip drives 1 while a device pulls low on {coe & cval & low:#04x}")
        if coe & cval & self.od_expected:
            self.fail(f"open-drain pin driven high: {coe & cval & self.od_expected:#04x}")
        if coe & self.inputs_only:
            self.fail(f"chip drives input-only uio pin {coe & self.inputs_only:#04x}")
        bus = 0
        for i in range(8):
            b = 1 << i
            if coe & b:
                lvl = (cval >> i) & 1
            elif drv_m & b:
                lvl = (drv_v >> i) & 1
            else:
                lvl = 1 if self.pullup & b else 0
            if low & b:
                lvl = 0
            bus |= lvl << i
        self.bus = bus
        ins = (self.in_idle & ~ui_m & 0x7F) | (ui_v & 0x7F)
        ui = in_to_ui(ins) | (self.host.line << HOST_RX_BIT)
        self.dut.ui_in.value = ui & 0xFF
        self.dut.uio_in.value = bus

    # ---------------------------------------------------------------- helpers
    async def wait(self, cond, limit, what="condition"):
        for _ in range(limit):
            if cond():
                return
            await FallingEdge(self.dut.clk)
        if not cond():
            raise ChipError(f"timeout after {limit} cycles waiting for {what}")

    async def cycles(self, n):
        await ClockCycles(self.dut.clk, n)

    def out_pin(self, k):
        """Level of uo_out[k] (k = 1..7 is out1..out7, k = 0 is host TX)."""
        return (self.uo >> k) & 1


class Device:
    """Base class: a device drives nothing unless it sets these."""
    low = 0           # uio pins pulled low (open-drain)
    drive_mask = 0    # uio pins driven push-pull
    drive_val = 0
    in_mask = 0       # emulator inputs driven (bit k-1 = in k)
    in_val = 0

    def step(self, w):
        pass


# ======================================================================
# Host PC: UART TX into ui_in[1], UART RX monitor on uo_out[0]
# ======================================================================
class HostUart(Device):
    def __init__(self, w, cpb):
        self.w = w
        self.cpb = cpb
        self.scale = 1.0           # bit period multiplier (baud error)
        self.line = 1
        self.txq = []              # (byte, stop_level)
        self.tx_bits = None
        self.tx_t0 = 0
        self.force_low = False     # line break
        self.rx_bytes = []         # (cycle, byte) decoded from uo_out[0]
        self.rx_state = None
        self.rx_frame_errors = 0

    @property
    def tx_busy(self):
        return bool(self.txq) or self.tx_bits is not None

    def send(self, data, stop_level=1):
        for b in data:
            self.txq.append((b & 0xFF, stop_level))

    def step(self, w):
        # ---- TX (the chip's ui_in[1])
        if self.tx_bits is None and self.txq:
            b, stop = self.txq.pop(0)
            self.tx_bits = [0] + [(b >> i) & 1 for i in range(8)] + [stop]
            self.tx_t0 = w.t
        if self.tx_bits is not None:
            k = int((w.t - self.tx_t0) / (self.cpb * self.scale))
            if k >= len(self.tx_bits):
                self.tx_bits = None
                self.line = 1
            else:
                self.line = self.tx_bits[k]
        else:
            self.line = 1
        if self.force_low:
            self.line = 0
        # ---- RX (chip's uo_out[0])
        lvl = w.uo & 1
        st = self.rx_state
        if st is None:
            if lvl == 0:
                self.rx_state = [w.t, 0, 0]     # start time, bits, value
        else:
            t0, n, val = st
            centre = t0 + self.cpb // 2 + (n + 1) * self.cpb
            if w.t == centre:
                if n < 8:
                    st[2] = val | (lvl << n)
                    st[1] = n + 1
                else:
                    if lvl != 1:
                        self.rx_frame_errors += 1
                        w.fail("chip host-TX framing error")
                    self.rx_bytes.append((t0, val))
                    self.rx_state = None


class HostLink:
    """Frame-level host on top of HostUart (stop-and-wait, like the PC tool)."""

    def __init__(self, w):
        self.w = w
        self.u = w.host
        self.rx_pos = 0
        self.log = []

    async def send_frame(self, cmd, payload=(), bad_csum=False):
        body = [cmd, len(payload)] + list(payload)
        c = csum(body)
        if bad_csum:
            c = (c + 1) & 0xFF
        self.u.send([SYNC] + body + [c])
        await self.w.wait(lambda: not self.u.tx_busy, 20 * self.u.cpb * (len(body) + 3),
                          "host TX done")

    async def response(self, limit=None):
        """Wait for one response frame. Returns (status, [data]) or None on timeout.
        Raises if the frame is malformed or the checksum is wrong."""
        limit = limit or 12 * self.u.cpb * 10
        need = None
        for _ in range(limit):
            avail = [b for _, b in self.u.rx_bytes[self.rx_pos:]]
            if len(avail) >= 3:
                if avail[0] != SYNC:
                    raise ChipError(f"response does not start with SYNC: {avail}")
                need = 4 + avail[2]
                if len(avail) >= need:
                    frame = avail[:need]
                    self.rx_pos += need
                    if sum(frame[1:]) & 0xFF:
                        raise ChipError(f"bad response checksum {frame}")
                    if frame[2] > 3:
                        raise ChipError(f"response LEN > 3: {frame}")
                    return frame[1], frame[3:3 + frame[2]]
            await FallingEdge(self.w.dut.clk)
        return None

    async def cmd(self, cmd, payload=(), bad_csum=False, limit=None):
        t0 = self.w.t
        await self.send_frame(cmd, payload, bad_csum)
        r = await self.response(limit)
        self.log.append((t0, self.w.t, cmd, list(payload), r))
        if TRACE:
            self.w.dut._log.info("host t=%d..%d cmd %#04x %s -> %s", t0, self.w.t, cmd,
                                 list(payload), r)
        return r

    async def no_response(self, cycles):
        """Assert that nothing comes back for `cycles`."""
        start = len(self.u.rx_bytes)
        await self.w.cycles(cycles)
        if len(self.u.rx_bytes) != start:
            raise ChipError(f"unexpected response bytes {self.u.rx_bytes[start:]}")

    # ---------------------------------------------------- convenience commands
    async def write_mem(self, addr, word):
        return await self.cmd(0x01, [addr, word >> 8, word & 0xFF])

    async def read_mem(self, addr):
        return await self.cmd(0x02, [addr])

    async def push_tx(self, data):
        return await self.cmd(0x03, list(data))

    async def pop_rx(self):
        return await self.cmd(0x04)

    async def status(self):
        return await self.cmd(0x05)

    async def write_cfg(self, rid, val):
        return await self.cmd(0x06, [rid, val])

    async def run(self):
        return await self.cmd(0x07)

    async def halt(self):
        return await self.cmd(0x08)

    async def core_reset(self):
        return await self.cmd(0x09)

    async def load(self, words, verify=True):
        for a, wd in enumerate(words):
            r = await self.write_mem(a, wd)
            if r != (0x06, []):
                raise ChipError(f"WRITE_MEM {a} -> {r}")
        if verify:
            for a, wd in enumerate(words):
                r = await self.read_mem(a)
                if r != (0x06, [wd >> 8, wd & 0xFF]):
                    raise ChipError(f"READ_MEM {a} -> {r}, expected {wd:04x}")

    async def push_all(self, data, limit_rounds=1000):
        """PUSH_TX with retry of the unaccepted tail (the PC tool's flow control)."""
        data = list(data)
        for _ in range(limit_rounds):
            if not data:
                return
            st, d = await self.push_tx(data[:255])
            if st != 0x06:
                raise ChipError(f"PUSH_TX NAK {d}")
            data = data[d[0]:]
            if data:
                await self.w.cycles(20 * self.u.cpb)
        raise ChipError("push_all did not finish")

    async def pop_all(self, n, limit_rounds=2000):
        got = []
        for _ in range(limit_rounds):
            if len(got) == n:
                return got
            st, d = await self.pop_rx()
            if st == 0x06:
                got.append(d[0])
            else:
                await self.w.cycles(10 * self.u.cpb)
        raise ChipError(f"pop_all got {len(got)}/{n}: {got}")


# ======================================================================
# Target devices
# ======================================================================
class UartRxDevice(Device):
    """Decodes a UART stream sent BY the chip on output pin uo_out[pin]
    (pin 1..7) or on a uio pin (uio=True). Records every transition so the
    test can check the bit grid exactly."""

    def __init__(self, pin, cpb, uio=False):
        self.pin, self.cpb, self.uio = pin, cpb, uio
        self.bytes = []
        self.frame_errors = 0
        self.state = None
        self.prev = 1
        self.edges = []

    def level(self, w):
        return (w.bus >> self.pin) & 1 if self.uio else w.out_pin(self.pin)

    def step(self, w):
        lvl = self.level(w)
        if lvl != self.prev:
            self.edges.append(w.t)
        self.prev = lvl
        if self.state is None:
            if lvl == 0:
                self.state = [w.t, 0, 0]
        else:
            t0, n, val = self.state
            if w.t == t0 + self.cpb // 2 + (n + 1) * self.cpb:
                if n < 8:
                    self.state[2] = val | (lvl << n)
                    self.state[1] = n + 1
                else:
                    if lvl != 1:
                        self.frame_errors += 1
                    self.bytes.append((t0, val))
                    self.state = None


class UartTxDevice(Device):
    """Sends UART bytes INTO the chip on emulator input in<pin> (pin 1..7)."""

    def __init__(self, pin, cpb, scale=1.0):
        self.pin, self.cpb, self.scale = pin, cpb, scale
        self.in_mask = 1 << (pin - 1)
        self.in_val = 1 << (pin - 1)
        self.q = []
        self.bits = None
        self.t0 = 0
        self.gap = 0

    def send(self, data, gap_bits=0):
        self.q.extend(data)
        self.gap = gap_bits

    @property
    def busy(self):
        return bool(self.q) or self.bits is not None

    def step(self, w):
        if self.bits is None and self.q:
            b = self.q.pop(0)
            self.bits = [0] + [(b >> i) & 1 for i in range(8)] + [1] * (1 + self.gap)
            self.t0 = w.t
        lvl = 1
        if self.bits is not None:
            k = int((w.t - self.t0) / (self.cpb * self.scale))
            if k >= len(self.bits):
                self.bits = None
            else:
                lvl = self.bits[k]
        self.in_val = lvl << (self.pin - 1)


class SpiSlave(Device):
    """SPI mode 0 slave on uio pins. MOSI sampled on SCK rising, MISO changes on
    SCK falling (and is set up when CS falls). MISO is driven push-pull only
    while CS is low, so the chip must never drive that pin."""

    def __init__(self, cs, sck, mosi, miso, reply):
        self.cs, self.sck, self.mosi, self.miso = cs, sck, mosi, miso
        self.reply = list(reply)        # bytes to send, MSB first
        self.received = []
        self.prev_cs, self.prev_sck = 1, 0
        self.cur = self.n = 0
        self.out = None
        self.bitpos = 7
        self.sck_rises = 0
        self.preloaded = False      # next byte loaded at a wrap but not clocked yet

    def bit(self, w, p):
        return (w.bus >> p) & 1

    def step(self, w):
        cs, sck = self.bit(w, self.cs), self.bit(w, self.sck)
        if self.prev_cs and not cs:                       # select
            if not self.preloaded:
                self.out = self.reply.pop(0) if self.reply else 0
            self.preloaded = False
            self.bitpos, self.cur, self.n = 7, 0, 0
        if cs and not self.prev_cs and self.preloaded:    # deselect: keep the preload
            pass
        if not cs:
            if sck and not self.prev_sck:                 # rising: sample
                self.sck_rises += 1
                self.preloaded = False
                self.cur = (self.cur << 1) | self.bit(w, self.mosi)
                self.n += 1
                if self.n == 8:
                    self.received.append(self.cur)
                    self.cur = self.n = 0
            if not sck and self.prev_sck:                 # falling: shift out
                self.bitpos -= 1
                if self.bitpos < 0:                       # next byte, same CS
                    self.out = self.reply.pop(0) if self.reply else 0
                    self.bitpos = 7
                    self.preloaded = True
            self.drive_mask = 1 << self.miso
            self.drive_val = ((self.out >> self.bitpos) & 1) << self.miso
        else:
            self.drive_mask = 0
        self.prev_cs, self.prev_sck = cs, sck


class I2cSlave(Device):
    """I2C slave (write transactions) on open-drain uio pins with pull-ups.
    ACKs its own 7-bit address (R/W = 0) and every data byte; stays silent
    (NACK) for any other address. Optional clock stretching: holds SCL low for
    `stretch` cycles after each ACK. Records START/STOP counts and every
    byte, and flags SDA changing while SCL is high outside START/STOP."""

    def __init__(self, scl, sda, addr, stretch=0):
        self.scl, self.sda, self.addr, self.stretch = scl, sda, addr, stretch
        self.prev_scl = self.prev_sda = 1
        self.state = "idle"
        self.shift = self.bits = 0
        self.acking = False
        self.stretch_left = 0
        self.starts = self.stops = 0
        self.transactions = []          # list of lists of bytes (addr byte first)
        self.cur = None

    def step(self, w):
        scl = (w.bus >> self.scl) & 1
        sda = (w.bus >> self.sda) & 1
        if self.prev_scl and scl and self.prev_sda != sda and not self.acking:
            if not sda:                                   # START (or repeated)
                self.starts += 1
                self.state, self.shift, self.bits = "addr", 0, 0
                self.cur = []
            else:                                         # STOP
                self.stops += 1
                if self.cur is not None:
                    self.transactions.append(self.cur)
                self.cur = None
                self.state = "idle"
        elif self.state in ("addr", "data"):
            if scl and not self.prev_scl and not self.acking:      # rising
                if self.bits < 8:
                    self.shift = (self.shift << 1) | sda
                    self.bits += 1
            if not scl and self.prev_scl:                           # falling
                if self.acking:
                    self.acking = False
                    self.low &= ~(1 << self.sda)
                    self.bits, self.shift = 0, 0
                    self.state = "data"
                    if self.stretch:
                        self.stretch_left = self.stretch
                elif self.bits == 8:
                    byte = self.shift
                    self.cur.append(byte)
                    ok = (byte >> 1) == self.addr and not (byte & 1) if self.state == "addr" else True
                    if ok:
                        self.acking = True
                        self.low |= 1 << self.sda
                    else:
                        self.state = "nack"
        # clock stretching
        if self.stretch_left:
            self.low |= 1 << self.scl
            self.stretch_left -= 1
        else:
            self.low &= ~(1 << self.scl)
        self.prev_scl, self.prev_sda = scl, sda
