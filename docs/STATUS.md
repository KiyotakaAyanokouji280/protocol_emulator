> Historical progress log from the development folder (BitBangModule/Claude1).
> Paths here refer to that layout: rtl/ = src/, tb/<block>/ = verif/<block>/, tb/top/ = test/.

# Status / resume notes (2026-11-14)

Specs: `docs/architecture.md`, `docs/isa.md` (copies of architecture_1.md / isa_tracker_1.md; originals in `legacy/`).
Old per-block folders moved to `legacy/`. New layout: `rtl/` (all RTL), `tb/<block>/` (Makefile + cocotb test), `tb/common/` (shared helpers).

Run a block: `cd tb/<block> && make` (override params: `make PARAMS="X=1 Y=2"`).

## Block status

| Block | RTL | Test | Result |
|---|---|---|---|
| input_sync | done | done | 5/5 pass (W=8,S=2) |
| reset_sync | done | done | 4/4 pass (S=2, S=3) |
| host_uart_rx | done (fixed: break -> garbage byte) | done | 7/7 pass (CPB 16,15,7) |
| host_uart_tx | done (fixed: 1-cycle gap between bytes) | done | 6/6 pass (CPB 16,15,7,434) |
| fifo (TXN commit/rollback) | done | done | 8/8 pass, 5 param sets |
| imem | done | done | 5/5 pass |
| gpr_file | done | done | 5/5 pass |
| delay_counter | done | done | 4/4 pass |
| shift_reg | done | done | 3/3 pass |
| pin_io | done | done | 7/7 pass |
| config_regs | done | done | 5/5 pass |
| frame_rx | done | done | 8/8 pass (timeout 64, 200) |
| frame_tx | done | done | 6/6 pass |
| cmd_ctrl | done | done (harness tb_cmd_ctrl.sv) | 10/10 pass; 5/5 mutations caught |
| bb_core | done | done (harness tb_core.sv, lock-step vs bb_model.py) | 20/20 pass x 2 param sets x 4 seeds; 5/5 mutations caught |

## Block-level phase: COMPLETE (2026-11-15)
- `python3 run_all.py --full`: 36 configurations, 249 test runs, all pass.
- Mutation checks: cmd_ctrl 5/5, bb_core 5/5 planted bugs caught.
- Area: `synth/area_report.txt`, about 136k um2 of cell area on IHP SG13G2 (imem is 61%).
- Docs updated: docs/isa.md (rewritten to match RTL), docs/architecture.md section 14.

## Review applied (2026-11-28)
- Config register 0x03 = output idle levels. Pins take them on reset and one cycle after the write. Tests updated: config_regs, pin_io, cmd_ctrl. Regression 240/240.
- Memory: option A kept. Option C (dual-bank) is parked with a full spec in options/option_c_dual_bank/DESIGN.md.
- RUN/HALT kept. The frame timeout is confirmed host-only.

## Next phase
1. ~~Joint review~~ done 2026-11-28.
2. Top wrapper `tt_um_*` + integration tests (host frames over UART -> program -> pins).
3. Tiny Tapeout flow: ttihp-verilog-template (main branch = CMOS5L), info.yaml tiles 8x4. Budget: about 1.0 mm² and about 32K cells; v1 is about 136k um² and about 5.4k cells (about 14-17%). Area is not the limit, so spare room can buy novelty. Confirm routing and timing in P&R.

## Decisions taken (to report to user)
- Target field [6:0] (v1 uses [5:0]); JZ (1110) and DELAYR (1111) implemented (cheap).
- PUSH on full RX FIFO: config ID 0x02 bit0 push_block (stall) vs default drop+ovf.
- READ_MEM only while halted (shares imem read mux, saves ~1000 mux cells). NAK 02 when running.
- New NAK 06 = bad length. Bad config id/value -> NAK 04. STATUS flags add bit4 TX empty, bit5 RX full.
- CORE_RESET also halts core and resets pins.
- frame_rx inter-byte timeout 2^17 cycles (~2.6 ms) aborts partial frames; UART framing error aborts frame.
- PUSH_TX streams into TX FIFO tentatively; commit on good csum, rollback otherwise; accepts longest prefix.
- Frame arriving while response still sending -> dropped (no side effects, no reply).
- Bidir pins: released at reset in both modes; driven only after first write. OD forces out=0.
- reset_sync: async assert / sync release; everything else sync reset.
- RUN after HALT does a 1-cycle refetch; halting mid DELAY/WAIT restarts that instruction.
- DEC wraps 0 -> 255.
- Removed as separate blocks: adder/decrementer, operand muxes (folded into bb_core).

## Integration phase: COMPLETE (2026-11-28)
- rtl/tt_um_bitbang.sv: TT port list; CORE_RESET pulse registered; shared imem read mux.
- tb/top: 22 chip tests through the real pins (sysenv.py World + device models: host UART, UART RX/TX, SPI slave, I2C slave with clock stretching; per-cycle contention/OD/X checks).
- Pass on RTL (CPB 8/T 2000 and CPB 13/T 3000) and on the yosys netlist. Extra seeds 1 and 2: 88/88 pass. `python3 run_all.py --netlist`: 37 configs, 306/306.
- Top-level mutation check: 7/7 wiring bugs caught (one gap closed with test_core_reset_restores_every_pin).
- Found: the UART RX *program* re-triggered after a framing error (fixed in programs.py). No RTL bugs at chip level.
- Full chip on IHP: 134,041 um2 / 5,926 cells (area-driven), 138,904 um2 / 8,726 cells (delay-driven), 1,635 flops, 26 levels, ABC 10.9 ns (no wires) vs 20 ns. Longest path is a false path (GPR -> imem mux -> READ_MEM rsp).
- Open questions for the user: power-up output default (0 vs 1); top module name (tt_um_<github>_...); confirm the board clock = CLK_HZ.

## Next: Tiny Tapeout flow
- ttihp-verilog-template (main), info.yaml 8x4 tiles, src/ + test/ layout, GL test, hardening, timing.

## Repository set-up (2026-11-29)
- Moved into the Tiny Tapeout template layout: src/, test/ (chip tests, GL smoke subset), verif/ (block tests), synth/, docs/.
- Top module: tt_um_kiyotakaayanokouji280_protocol_emulator (src/project.sv). info.yaml: 8x4 tiles, clock_hz 50000000.
- Regression from the repo: `python3 verif/run_all.py --netlist`, 37 configurations, 309/309. CI-style `cd test && make`: 23/23. GL rehearsal (GATES=yes, real-baud netlist): 3 smoke tests pass, 20 skipped.
- Decided: power-up levels are set in software (config 0x03 + the program), or with external pull resistors on uio pins. 50 MHz from the RP2350 is exact (100 MHz / 2).
- Host RX moved to ui_in[1] (TT "ui_in[1] RX / uo_out[0] TX" pair); in1 moved to ui_in[0]. test_pin_map now reads each input at both levels (the old single pattern could not tell the two wirings apart). Regression 309/309; GL rehearsal 3/3.
- publish.ps1: Windows PowerShell script that sets git identity, adds the safe.directory exception, keeps LF, restores executable bits, commits, and pushes with -Push. Tested on a scratch copy with a sandboxed git config.
- Open: RP2350 USB-serial bridge script (MicroPython) for the demo board. Re-run area on the sg13cmos5l liberty. Then hardening.
