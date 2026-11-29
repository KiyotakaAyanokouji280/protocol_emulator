# ISA: BitBangModule v1

This is the implemented ISA. The RTL (`src/bb_core.sv`), the assembler
(`verif/common/bb_isa.py`) and the reference model (`verif/common/bb_model.py`) all
follow this file. The core testbench checks all three against each other.

Changes from `isa_tracker_1.md` are marked **[changed]** or **[new]**.

## Decisions (fixed)

| Topic | Decision |
|---|---|
| Shift direction | MSB first always. `OUT` sends OSR[7] and shifts left. `IN` shifts ISR left and puts the pin in bit 0. The host reverses bytes for LSB-first protocols (UART). |
| Open-drain | Per-pin mode bit (config register 0x00), set by the host while halted. `DRIVE x, 0` pulls low. `DRIVE x, 1` releases (high-Z). |
| HALT | Not an instruction. Halting is a host command. |
| Undefined opcodes | None left: all 16 opcodes are defined **[changed]**. Unused *bits* in an instruction are ignored. |
| Minimum DELAY | 2 cycles. `DELAY n` with n < 2 takes 2 cycles. Use `NOP` for 1 cycle. |
| DEC at 0 | Wraps to 255 **[new]**. `JNZ` loops therefore need a count ≥ 1. |
| PUSH, RX FIFO full | Default: byte dropped, ISR cleared, sticky overflow flag set, no stall. If config `push_block` = 1: PUSH stalls until there is space **[new]**. |
| PUSH clears ISR | Yes, so a partial byte never carries into the next one **[new]**. |
| Jumps | Absolute target. Field [6:0]; v1 (64 words) uses [5:0] and bit 6 must be 0 **[changed]**. |
| Branch cost | None. A taken jump is 1 cycle, like every non-stalling instruction. |

## Timing (exact, checked by the core tests)

* Every instruction takes 1 cycle, except: `DELAY n` = max(n, 2) cycles,
  `DELAYR r` = max(r, 2) cycles, and stalls (`WAIT` until match, `PULL`/`POPR`
  while the TX FIFO is empty, `PUSH` when full and `push_block` = 1).
* A pin written by `DRIVE`/`OUT` changes on the clock edge at the end of the
  instruction's cycle.
* `WAIT`, `JPIN` and `IN` see a pad change 2 cycles late (input synchronizer).
  Output-only indexes read back the driven value with no delay.
* Start-up and resume: the first cycle after `RUN` (or after reset with run
  set) is a fetch cycle. Halting during `DELAY`/`WAIT`/a stall abandons that
  instruction; it restarts from the beginning after `RUN`.
* Falling off the end of memory wraps to address 0.

## Encoding v1 (16-bit word)

Opcode is bits [15:12]. Fields are at fixed positions so decoding needs no muxes:
pin = [11:7], reg = [11:8], level = [0], imm8 = [7:0], n = [11:0], target = [6:0].

| Opcode | Mnemonic | Fields | Behaviour | Cycles |
|---|---|---|---|---|
| `0000` | `NOP` | – | nothing | 1 |
| `0001` | `DELAY n` | n = [11:0] | wait | max(n,2) |
| `0010` | `DRIVE p, l` | p = [11:7], l = [0] | pin p ← l | 1 |
| `0011` | `WAIT p, l` | p = [11:7], l = [0] | stall until pin p = l | ≥ 1 |
| `0100` | `JUMP t` | t = [6:0] | PC ← t | 1 |
| `0101` | `JNZ r, t` | r = [11:8], t = [6:0] | if r ≠ 0: PC ← t | 1 |
| `0110` | `JPIN p, t` | p = [11:7], t = [6:0] | if pin p = 1: PC ← t | 1 |
| `0111` | `SET r, i` | r = [11:8], i = [7:0] | r ← i | 1 |
| `1000` | `DEC r` | r = [11:8] | r ← r − 1 (wraps) | 1 |
| `1001` | `POPR r` | r = [11:8] | r ← TX FIFO, stall while empty | ≥ 1 |
| `1010` | `PULL` | – | OSR ← TX FIFO, stall while empty | ≥ 1 |
| `1011` | `OUT p` | p = [11:7] | pin p ← OSR[7], OSR ← OSR << 1 | 1 |
| `1100` | `IN p` | p = [11:7] | ISR ← {ISR[6:0], pin p} | 1 |
| `1101` | `PUSH` | – | RX FIFO ← ISR, ISR ← 0 (see full rule) | ≥ 1 |
| `1110` | `JZ r, t` | r = [11:8], t = [6:0] | if r = 0: PC ← t **[new, implemented]** | 1 |
| `1111` | `DELAYR r` | r = [11:8] | wait max(r,2) cycles **[new, implemented]** | max(r,2) |

`JPIN` packs the pin in [11:7] and the target in [6:0]. They don't overlap.

## Parameters (v1)

| Parameter | Value | Where | Notes |
|---|---|---|---|
| `PROG_DEPTH` | 64 | bb_core, imem, cmd_ctrl, config_regs | Power of two, ≤ 128 (target field is 7 bits) |
| `NUM_REGS` | 16 | bb_core / gpr_file | ≤ 16. Fewer regs: missing ones read 0 and ignore writes. Encoding unchanged |
| `PIN_BITS` | 5 | bb_core, pin_io | Fixed by the encoding |
| `DATA_W` | 8 | bb_core | OSR, ISR, GPR, FIFO width |
| `DELAY_W` | 12 | bb_core / delay_counter | |
| `DEPTH_LOG2` | 3 (8 entries) | fifo | Power-of-two depth |
| `N_BIDIR`, `N_OUT`, `N_IN` | 8, 7, 7 | pin_io | Sum ≤ 32 |

## Pin index map (default parameters)

| Index | Assembler name | Pin | Direction |
|---|---|---|---|
| 0–7 | `uio0`–`uio7` | `uio[7:0]` | bidirectional, open-drain capable |
| 8–14 | `out1`–`out7` | `uo_out[7:1]` | output only (read back = driven value) |
| 15–21 | `in1`–`in7` | `in1` = `ui_in[0]`, `in2`–`in7` = `ui_in[2]`–`ui_in[7]` | input only |
| 22–31 | – | unused | read 0, writes ignored |

Bidirectional pins are released after reset in both modes and become driven
only when the program first writes them. A pin the program only reads (for
example MISO on a `uio` pin) is never driven. Nothing in the chip pulls a
released pin up; use external pull-ups.

Output-only pins (`out1`–`out7`) always drive. After any reset they sit at
the idle level from config register 0x03 (bit i = `out(i+1)`, default 0), so
an idle-high line is high before the program starts.

## Example words

| Instruction | Hex |
|---|---|
| `DELAY 217` | `10D9` |
| `DRIVE uio0, 1` | `2001` |
| `SET r1, 8` | `7108` |
| `JNZ r1, 5` | `5105` |
| `OUT out1` | `B400` |
| `WAIT in1, 0` | `3780` |

## Example programs (assembled and run in verif/bb_core/test_bb_core.py)

* UART TX 8N1 at B cycles per bit (`UART_TX`): exact bit timing checked by decoding the pin trace.
* SPI mode 0 master, full duplex (`SPI_M0`): checked against a Python SPI slave.
