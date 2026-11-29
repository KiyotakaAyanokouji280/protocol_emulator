"""frame_rx block tests.

RefParser is a cycle-accurate model written from the spec. Every test runs
through FrameTB.cycle(), which checks all event outputs (hdr/pl/end/abort,
cmd/len/data/csum_ok, busy) against the model on EVERY cycle, so a pulse that
is late, early, doubled or missing fails at the exact cycle.
"""
import cocotb

from tbutil import param, seed_rng, start_clock, settle, tick, reset
from frames import SYNC, host_frame

IDLE, CMD, LEN, PL, CSUM = range(5)


class RefParser:
    def __init__(self, timeout):
        self.T = timeout
        self.state, self.cmd, self.rem, self.sum, self.idle = IDLE, 0, 0, 0, 0

    def step(self, valid, data, err):
        s = self.state
        busy = s != IDLE
        abort = busy and ((self.idle == self.T - 1 and not valid) or err)
        ev = dict(
            hdr=int(valid and s == LEN), pl=int(valid and s == PL),
            end=int(valid and s == CSUM), abort=int(abort), busy=int(busy),
            cmd=self.cmd, data=data, csum_ok=int(((self.sum + data) & 0xFF) == 0),
        )
        if abort:
            self.state, self.idle = IDLE, 0
            return ev
        self.idle = 0 if (valid or s == IDLE) else self.idle + 1
        if valid:
            if s == IDLE:
                if data == SYNC:
                    self.state = CMD
            elif s == CMD:
                self.cmd, self.sum, self.state = data, data, LEN
            elif s == LEN:
                self.rem, self.sum = data, (self.sum + data) & 0xFF
                self.state = CSUM if data == 0 else PL
            elif s == PL:
                self.rem -= 1
                self.sum = (self.sum + data) & 0xFF
                if self.rem == 0:
                    self.state = CSUM
            elif s == CSUM:
                self.state = IDLE
        return ev


class FrameTB:
    def __init__(self, dut):
        self.dut = dut
        self.T = param(dut, "TIMEOUT_CYCLES")
        self.m = RefParser(self.T)
        self.events = []          # observed (kind, ...) tuples, in order
        self.n = 0

    async def start(self):
        d = self.dut
        await start_clock(d)
        d.in_valid.value, d.in_data.value, d.in_err.value = 0, 0, 0
        d.rst.value = 0
        await reset(d)

    async def cycle(self, valid=0, data=0, err=0):
        d = self.dut
        d.in_valid.value, d.in_data.value, d.in_err.value = valid, data, err
        await settle()
        e = self.m.step(valid, data, err)
        tag = f"cycle {self.n}"
        for k, sig in (("hdr", d.hdr_valid), ("pl", d.pl_valid), ("end", d.end_valid),
                       ("abort", d.abort), ("busy", d.busy)):
            assert int(sig.value) == e[k], f"{tag}: {k} rtl={int(sig.value)} model={e[k]}"
        if e["hdr"]:
            assert int(d.hdr_cmd.value) == e["cmd"] and int(d.hdr_len.value) == data, tag
            self.events.append(("hdr", e["cmd"], data))
        if e["pl"]:
            assert int(d.pl_data.value) == data, tag
            self.events.append(("pl", data))
        if e["end"]:
            assert int(d.csum_ok.value) == e["csum_ok"], f"{tag}: csum_ok"
            self.events.append(("end", e["csum_ok"]))
        if e["abort"]:
            self.events.append(("abort",))
        await tick(d)
        self.n += 1

    async def send(self, byte_list, gap=0, rng=None):
        for b in byte_list:
            await self.cycle(1, b)
            g = rng.randint(0, gap) if rng else gap
            for _ in range(g):
                await self.cycle()


def expected(cmd, payload, ok=True):
    return [("hdr", cmd, len(payload))] + [("pl", b) for b in payload] + [("end", int(ok))]


@cocotb.test()
async def test_single_frames(dut):
    """Frames with LEN 0, 1, 3, 255 give hdr, every payload byte, and end with csum_ok."""
    tb = FrameTB(dut)
    await tb.start()
    rng = seed_rng("single")
    exp = []
    for n in (0, 1, 3, 255):
        payload = [rng.getrandbits(8) for _ in range(n)]
        await tb.send(host_frame(0x03, payload), gap=2)
        exp += expected(0x03, payload)
    assert tb.events == exp


@cocotb.test()
async def test_spec_example(dut):
    """WRITE_MEM example from architecture.md: 5A 01 03 00 10 21 CB."""
    tb = FrameTB(dut)
    await tb.start()
    await tb.send([0x5A, 0x01, 0x03, 0x00, 0x10, 0x21, 0xCB])
    assert tb.events == expected(0x01, [0x00, 0x10, 0x21])


@cocotb.test()
async def test_bad_checksum(dut):
    """Wrong checksum: end with csum_ok = 0, then the next frame parses normally."""
    tb = FrameTB(dut)
    await tb.start()
    await tb.send(host_frame(0x05, [], bad_csum=True))
    await tb.send(host_frame(0x05, []))
    assert tb.events == expected(0x05, [], ok=False) + expected(0x05, [])


@cocotb.test()
async def test_garbage_and_sync_in_payload(dut):
    """Bytes before SYNC are ignored; 0x5A inside a frame is plain data."""
    tb = FrameTB(dut)
    await tb.start()
    await tb.send([0x00, 0xFF, 0x13, 0xA5])
    payload = [0x5A, 0x5A, 0x01, 0x5A]
    await tb.send(host_frame(0x5A, payload))      # even CMD = 0x5A
    assert tb.events == expected(0x5A, payload)


@cocotb.test()
async def test_timeout(dut):
    """Silence of T-1 cycles is fine; silence of T cycles aborts exactly once."""
    tb = FrameTB(dut)
    await tb.start()
    f = host_frame(0x03, [1, 2, 3])
    # gap of T-1 idle cycles between bytes: must NOT abort (gap = cycles with no byte)
    await tb.send(f, gap=tb.T - 1)
    assert tb.events == expected(0x03, [1, 2, 3])
    tb.events.clear()
    # half a frame, then silence
    await tb.send(f[:4])
    for _ in range(tb.T + 5):
        await tb.cycle()
    assert tb.events == [("hdr", 0x03, 3), ("pl", 1), ("abort",)]
    tb.events.clear()
    # the host's retry parses cleanly
    await tb.send(f)
    assert tb.events == expected(0x03, [1, 2, 3])


@cocotb.test()
async def test_timeout_never_in_idle(dut):
    """Long silence while idle never aborts."""
    tb = FrameTB(dut)
    await tb.start()
    for _ in range(tb.T * 3):
        await tb.cycle()
    assert tb.events == []


@cocotb.test()
async def test_framing_error(dut):
    """UART framing error inside a frame aborts it; in IDLE it is ignored."""
    tb = FrameTB(dut)
    await tb.start()
    await tb.cycle(err=1)
    await tb.send(host_frame(0x04, [])[:2])
    await tb.cycle(err=1)
    await tb.send(host_frame(0x04, []))
    assert tb.events == [("abort",)] + expected(0x04, [])


@cocotb.test()
async def test_random_stream(dut):
    """30k cycles of random traffic (good/bad frames, garbage, truncation, errors, long gaps)."""
    tb = FrameTB(dut)
    await tb.start()
    rng = seed_rng("stream")
    while tb.n < 30000:
        kind = rng.random()
        if kind < 0.5:
            n = rng.choice([0, 1, 2, 3, rng.randrange(256)])
            await tb.send(host_frame(rng.getrandbits(8), [rng.getrandbits(8) for _ in range(n)],
                                     bad_csum=rng.random() < 0.2), gap=3, rng=rng)
        elif kind < 0.7:
            await tb.send([rng.getrandbits(8) for _ in range(rng.randint(1, 8))], gap=2, rng=rng)
        elif kind < 0.8:
            f = host_frame(rng.getrandbits(8), [rng.getrandbits(8) for _ in range(5)])
            await tb.send(f[:rng.randint(1, len(f) - 1)], gap=2, rng=rng)
        elif kind < 0.9:
            await tb.cycle(err=1)
        else:
            for _ in range(rng.randint(tb.T - 3, tb.T + 3)):
                await tb.cycle()
    assert any(e[0] == "abort" for e in tb.events)
    assert any(e == ("end", 1) for e in tb.events)
    assert any(e == ("end", 0) for e in tb.events)
