"""shift_reg block tests: OSR usage (load, MSB-first out), ISR usage (shift in
at the bottom, clear), priority clear > load > shift, random vs model."""
import cocotb

from tbutil import param, seed_rng, start_clock, settle, tick, reset


async def setup(dut):
    await start_clock(dut)
    for s in ("clear", "load", "load_data", "shift", "sin"):
        getattr(dut, s).value = 0
    dut.rst.value = 0
    await reset(dut)
    return param(dut, "W")


@cocotb.test()
async def test_osr_msb_first(dut):
    """Load a byte, shift W times: msb gives the bits MSB first, then zeros."""
    w = await setup(dut)
    for val in (0xA5, 0x01, 0x80, 0xFF, 0x3C):
        val &= (1 << w) - 1
        dut.load.value, dut.load_data.value = 1, val
        await tick(dut)
        dut.load.value = 0
        bits = []
        for _ in range(w + 2):
            bits.append(int(dut.msb.value))
            dut.shift.value = 1
            await tick(dut)
        dut.shift.value = 0
        assert bits == [(val >> (w - 1 - i)) & 1 for i in range(w)] + [0, 0]


@cocotb.test()
async def test_isr_shift_in(dut):
    """Shifting in bits b0..b(W-1) gives q = b0 b1 ... (first bit ends at the MSB)."""
    w = await setup(dut)
    rng = seed_rng("isr")
    for _ in range(20):
        bits = [rng.getrandbits(1) for _ in range(w)]
        for b in bits:
            dut.shift.value, dut.sin.value = 1, b
            await tick(dut)
        dut.shift.value = 0
        exp = 0
        for b in bits:
            exp = (exp << 1) | b
        assert int(dut.q.value) == exp
        dut.clear.value = 1
        await tick(dut)
        dut.clear.value = 0
        assert int(dut.q.value) == 0


@cocotb.test()
async def test_priority_random(dut):
    """Random clear/load/shift against a model: clear > load > shift."""
    w = await setup(dut)
    rng = seed_rng("pri")
    m, mask = 0, (1 << w) - 1
    for _ in range(5000):
        c, l, s, si, d = (rng.random() < 0.05, rng.random() < 0.2, rng.random() < 0.6,
                          rng.getrandbits(1), rng.getrandbits(w))
        dut.clear.value, dut.load.value, dut.shift.value = int(c), int(l), int(s)
        dut.sin.value, dut.load_data.value = si, d
        await tick(dut)
        if c:
            m = 0
        elif l:
            m = d
        elif s:
            m = ((m << 1) | si) & mask
        assert int(dut.q.value) == m
        assert int(dut.msb.value) == (m >> (w - 1)) & 1
