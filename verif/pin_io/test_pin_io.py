"""pin_io block tests.

Checks the reset state (all bidirectional pins released, outputs at their
configured idle level), push-pull and open-drain behaviour per pin, that
open-drain never drives a 1, the idle-level apply pulse, index decoding
(input-only / unused writes ignored), the full read mux, and a
random-traffic comparison against a model.
"""
import cocotb

from tbutil import param, seed_rng, start_clock, settle, tick, reset


class PinModel:
    def __init__(self, nb, no, ni):
        self.nb, self.no, self.ni = nb, no, ni
        self.reset()

    def reset(self, idle=0):
        self.level = [1] * self.nb
        self.drv = [0] * self.nb
        self.apply_idle(idle)

    def apply_idle(self, idle):
        self.out = [(idle >> i) & 1 for i in range(self.no)]

    def write(self, idx, val):
        if idx < self.nb:
            self.level[idx], self.drv[idx] = val, 1
        elif idx < self.nb + self.no:
            self.out[idx - self.nb] = val

    def pads(self, od):
        bo = be = 0
        for i in range(self.nb):
            o = (od >> i) & 1
            bo |= (0 if o else self.level[i]) << i
            be |= (self.drv[i] & (1 - self.level[i] if o else 1)) << i
        op = sum(b << i for i, b in enumerate(self.out))
        return bo, be, op

    def read(self, idx, bidir_in, in_pins):
        if idx < self.nb:
            return (bidir_in >> idx) & 1
        if idx < self.nb + self.no:
            return self.out[idx - self.nb]
        if idx < self.nb + self.no + self.ni:
            return (in_pins >> (idx - self.nb - self.no)) & 1
        return 0


async def setup(dut):
    nb, no, ni = param(dut, "N_BIDIR"), param(dut, "N_OUT"), param(dut, "N_IN")
    await start_clock(dut)
    for s in ("od_mask", "wr_en", "wr_idx", "wr_val", "rd_idx", "bidir_in", "in_pins",
              "out_idle", "out_idle_apply"):
        getattr(dut, s).value = 0
    dut.rst.value = 0
    await reset(dut)
    return nb, no, ni, PinModel(nb, no, ni)


def check_pads(dut, m, od):
    bo, be, op = m.pads(od)
    assert int(dut.bidir_oe.value) == be, f"oe {int(dut.bidir_oe.value):#x} != {be:#x}"
    # uio_out only matters where oe is set
    assert int(dut.bidir_out.value) & be == bo & be
    assert int(dut.out_pins.value) == op


async def write(dut, idx, val):
    dut.wr_en.value, dut.wr_idx.value, dut.wr_val.value = 1, idx, val
    await tick(dut)
    dut.wr_en.value = 0


@cocotb.test()
async def test_reset_state(dut):
    """After reset no bidirectional pin is driven in either mode; outputs are 0."""
    nb, no, ni, m = await setup(dut)
    for od in (0, (1 << nb) - 1):
        dut.od_mask.value = od
        await settle()
        assert int(dut.bidir_oe.value) == 0
        assert int(dut.out_pins.value) == 0


@cocotb.test()
async def test_push_pull(dut):
    """Push-pull: first write drives the pin, then it follows DRIVE."""
    nb, no, ni, m = await setup(dut)
    for i in range(nb):
        for val in (1, 0, 1):
            await write(dut, i, val)
            m.write(i, val)
            check_pads(dut, m, 0)
            assert (int(dut.bidir_out.value) >> i) & 1 == val


@cocotb.test()
async def test_open_drain(dut):
    """Open-drain: DRIVE 0 pulls low (oe=1, out=0), DRIVE 1 releases (oe=0). Never drives 1."""
    nb, no, ni, m = await setup(dut)
    od = (1 << nb) - 1
    dut.od_mask.value = od
    for i in range(nb):
        for val in (0, 1, 0, 1):
            await write(dut, i, val)
            m.write(i, val)
            check_pads(dut, m, od)
            oe = (int(dut.bidir_oe.value) >> i) & 1
            assert oe == (1 - val)
            assert int(dut.bidir_out.value) & int(dut.bidir_oe.value) == 0, "OD pin drove a 1"


@cocotb.test()
async def test_mixed_modes(dut):
    """Even pins open-drain, odd push-pull, all written 0 then 1."""
    nb, no, ni, m = await setup(dut)
    od = sum(1 << i for i in range(0, nb, 2))
    dut.od_mask.value = od
    for val in (0, 1):
        for i in range(nb):
            await write(dut, i, val)
            m.write(i, val)
        check_pads(dut, m, od)


@cocotb.test()
async def test_output_only_and_ignored(dut):
    """Output-only indexes drive out_pins; input-only and unused writes change nothing."""
    nb, no, ni, m = await setup(dut)
    for k in range(no):
        await write(dut, nb + k, 1)
        m.write(nb + k, 1)
        check_pads(dut, m, 0)
    before = (int(dut.bidir_oe.value), int(dut.out_pins.value))
    for idx in range(nb + no, 32):
        await write(dut, idx, 0)
    assert (int(dut.bidir_oe.value), int(dut.out_pins.value)) == before


@cocotb.test()
async def test_read_mux(dut):
    """Every index reads the right source; unused indexes read 0."""
    nb, no, ni, m = await setup(dut)
    rng = seed_rng("rd")
    for _ in range(50):
        bi, ip = rng.getrandbits(nb), rng.getrandbits(ni)
        dut.bidir_in.value, dut.in_pins.value = bi, ip
        for k in range(no):
            val = rng.getrandbits(1)
            await write(dut, nb + k, val)
            m.write(nb + k, val)
        for idx in range(32):
            dut.rd_idx.value = idx
            await settle()
            assert int(dut.rd_val.value) == m.read(idx, bi, ip), f"idx {idx}"


@cocotb.test()
async def test_random(dut):
    """Random writes, reads, mode changes and resets against the model."""
    nb, no, ni, m = await setup(dut)
    rng = seed_rng("pinrnd")
    od = idle = 0
    for _ in range(4000):
        if rng.random() < 0.02:
            od = rng.getrandbits(nb)
        if rng.random() < 0.02:
            idle = rng.getrandbits(no)
        apply = rng.random() < 0.01
        dut.out_idle.value, dut.out_idle_apply.value = idle, int(apply)
        we, idx, val = rng.random() < 0.5, rng.randrange(32), rng.getrandbits(1)
        rd = rng.randrange(32)
        bi, ip = rng.getrandbits(nb), rng.getrandbits(ni)
        dut.od_mask.value, dut.wr_en.value, dut.wr_idx.value, dut.wr_val.value = od, int(we), idx, val
        dut.rd_idx.value, dut.bidir_in.value, dut.in_pins.value = rd, bi, ip
        rst = rng.random() < 0.005
        dut.rst.value = int(rst)
        await settle()
        assert int(dut.rd_val.value) == m.read(rd, bi, ip)
        check_pads(dut, m, od)
        if rst:
            m.reset(idle)
        elif apply:
            m.apply_idle(idle)
            if we and idx < nb:          # apply only overrides output-only pins
                m.write(idx, val)
        elif we:
            m.write(idx, val)
        await tick(dut)
    dut.rst.value = 0
    dut.out_idle_apply.value = 0


@cocotb.test()
async def test_idle_levels(dut):
    """Output pins take out_idle on reset and on out_idle_apply; apply beats a core write."""
    nb, no, ni, m = await setup(dut)
    mask = (1 << no) - 1
    for idle in (mask, 0x55 & mask, 0):
        dut.out_idle.value = idle
        await reset(dut)
        assert int(dut.out_pins.value) == idle, "reset did not load the idle level"
        assert int(dut.bidir_oe.value) == 0
    # program drives the pins, then the host re-applies idle while halted
    dut.out_idle.value = mask
    for k in range(no):
        await write(dut, nb + k, 0)
    assert int(dut.out_pins.value) == 0
    dut.out_idle_apply.value = 1
    dut.wr_en.value, dut.wr_idx.value, dut.wr_val.value = 1, nb, 0   # same-cycle core write
    await tick(dut)
    dut.out_idle_apply.value = 0
    dut.wr_en.value = 0
    assert int(dut.out_pins.value) == mask, "apply must win over a same-cycle write"
    # apply leaves bidirectional pins alone
    await write(dut, 0, 0)
    dut.out_idle.value = 0
    dut.out_idle_apply.value = 1
    await tick(dut)
    dut.out_idle_apply.value = 0
    assert int(dut.out_pins.value) == 0
    assert int(dut.bidir_oe.value) & 1 == 1
