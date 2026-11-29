"""config_regs block tests: reset values, each register ID, wr_ok rules
(unknown ID, start address range), writes ignored when wr_ok is 0,
run set/clear priority, sticky overflow with set-beats-clear, and the
out_idle register with its one-cycle apply pulse."""
import cocotb

from tbutil import param, seed_rng, start_clock, settle, tick, reset


async def setup(dut):
    await start_clock(dut)
    for s in ("wr_en", "wr_id", "wr_data", "run_set", "run_clr", "ovf_set", "ovf_clr"):
        getattr(dut, s).value = 0
    dut.rst.value = 0
    await reset(dut)
    return param(dut, "N_BIDIR"), param(dut, "PROG_DEPTH")


def n_out(dut):
    return param(dut, "N_OUT")


async def cfg(dut, rid, data):
    dut.wr_en.value, dut.wr_id.value, dut.wr_data.value = 1, rid, data
    await settle()
    ok = int(dut.wr_ok.value)
    await tick(dut)
    dut.wr_en.value = 0
    return ok


def state(dut):
    return (int(dut.od_mask.value), int(dut.start_addr.value), int(dut.push_block.value),
            int(dut.running.value), int(dut.ovf_sticky.value), int(dut.out_idle.value))


@cocotb.test()
async def test_reset_values(dut):
    await setup(dut)
    assert state(dut) == (0, 0, 0, 0, 0, 0)
    assert int(dut.out_idle_apply.value) == 0


@cocotb.test()
async def test_each_register(dut):
    nb, depth = await setup(dut)
    assert await cfg(dut, 0x00, 0xA5) == 1
    assert await cfg(dut, 0x01, depth - 1) == 1
    assert await cfg(dut, 0x02, 0x01) == 1
    assert state(dut) == (0xA5 & ((1 << nb) - 1), depth - 1, 1, 0, 0, 0)
    assert await cfg(dut, 0x02, 0xFE) == 1       # only bit 0 is used
    assert int(dut.push_block.value) == 0


@cocotb.test()
async def test_bad_writes_rejected(dut):
    """Unknown IDs and out-of-range start addresses give wr_ok=0 and change nothing."""
    nb, depth = await setup(dut)
    await cfg(dut, 0x01, 5)
    before = state(dut)
    for rid, data in ((0x01, depth), (0x01, 0xFF), (0x04, 0), (0x80, 1), (0xFF, 0xFF)):
        assert await cfg(dut, rid, data) == 0, f"id {rid:#x} data {data:#x}"
        assert state(dut) == before


@cocotb.test()
async def test_wr_ok_without_wr_en(dut):
    """wr_ok is a pure function of (id, data); nothing is written without wr_en."""
    nb, depth = await setup(dut)
    dut.wr_en.value, dut.wr_id.value, dut.wr_data.value = 0, 0x00, 0xFF
    await settle()
    assert int(dut.wr_ok.value) == 1
    await tick(dut)
    assert int(dut.od_mask.value) == 0


@cocotb.test()
async def test_run_and_ovf(dut):
    """run_clr beats run_set; ovf_set beats ovf_clr (no overflow is ever lost)."""
    await setup(dut)
    rng = seed_rng("run")
    run = ovf = 0
    for _ in range(2000):
        rs, rc, os_, oc = (rng.getrandbits(1) for _ in range(4))
        dut.run_set.value, dut.run_clr.value = rs, rc
        dut.ovf_set.value, dut.ovf_clr.value = os_, oc
        await tick(dut)
        run = 0 if rc else (1 if rs else run)
        ovf = 1 if os_ else (0 if oc else ovf)
        assert int(dut.running.value) == run
        assert int(dut.ovf_sticky.value) == ovf


@cocotb.test()
async def test_out_idle(dut):
    """ID 0x03 stores the idle levels (bits above N_OUT ignored) and pulses
    out_idle_apply for exactly one cycle, in the cycle after the write."""
    nb, depth = await setup(dut)
    no = n_out(dut)
    for val in (0xFF, 0x00, 0x55, 0x2A):
        dut.wr_en.value, dut.wr_id.value, dut.wr_data.value = 1, 0x03, val
        await settle()
        assert int(dut.wr_ok.value) == 1
        assert int(dut.out_idle_apply.value) == 0, "pulse must not be in the write cycle"
        await tick(dut)
        dut.wr_en.value = 0
        await settle()
        assert int(dut.out_idle.value) == val & ((1 << no) - 1)
        assert int(dut.out_idle_apply.value) == 1, "pulse missing in the cycle after the write"
        await tick(dut)
        assert int(dut.out_idle_apply.value) == 0, "pulse longer than one cycle"
    # a rejected write never pulses
    dut.wr_en.value, dut.wr_id.value, dut.wr_data.value = 1, 0x01, 0xFF
    await tick(dut)
    dut.wr_en.value = 0
    assert int(dut.out_idle_apply.value) == 0
    # other IDs never pulse either
    await cfg(dut, 0x00, 0x12)
    assert int(dut.out_idle_apply.value) == 0
    # pin reset returns to the reset value
    await reset(dut)
    assert int(dut.out_idle.value) == 0
