# Architecture: BitBangModule (Jane Street protocol emulator)

Target: Tiny Tapeout, IHP 130 nm CMOS5L (SG13G2 cells), March 2027 shuttle.
50 MHz `clk`, single clock domain. Submission deadline: January 18, 2027.

## 0. Competition constraints (from the Jane Street competition page)

| Item | Value |
|---|---|
| Template | TinyTapeout `ttihp-verilog-template`, main branch (now targets CMOS5L) |
| Area | 8x4 tiles maximum; set the tile size to 8x4 in `info.yaml`. Confirmed final for March 2027 |
| Tile size | about 202 um x 155 um, so 32 tiles = about 1.0 mm² nominal |
| Logic budget | about 1K logic cells per tile, so about 32K cells in total |
| Memory hint | SRAM can beat flops for instruction memory (IHP SRAM macro walkthrough exists) |
| Open source | yes, building in public is allowed |
| Judging | the most novel designs are taped out (about 4 designs). Winners announced in early February 2027 |

### Fit of the v1 blocks (synth/area_report.txt, pre-placement)

| Measure | v1 design | Budget (8x4) | Used |
|---|---|---|---|
| Cell area | about 136,000 um² | about 1,000,000 um² | about 14% |
| Logic cells | about 5,400 | about 32,000 | about 17% |
| Flops | about 1,630 | – | – |

Even after the usual 1.5-2x growth from placement, clock tree and routing,
v1 should use well under a third of the allocation. Area is not the limit.
The spare room can go to features that make the design more novel: more
program memory, more state machines, or wider FIFOs. The full place-and-route
flow still has to confirm routability and timing.

## 1. What the chip does

1. The host (PC over USB-UART) loads the program into instruction memory.
2. The host pushes data bytes into the TX FIFO and reads results from the RX FIFO.
3. The program runs continuously. It drives output pins with exact timing, samples input pins, and moves data between pins and the FIFOs.
4. The host can stop, reset, and restart the program, and change pin modes, through config registers.

Division of labor: the host decides *what* data is sent. The program decides *when* each pin changes.

## 2. Pin map (24 data pins, plus clk and rst_n)

| Pins | Use |
|---|---|
| `ui_in[1]` | Host UART RX (moved from ui_in[0] on 2026-11-29 to match Tiny Tapeout's "ui_in[1] RX / uo_out[0] TX" USB-UART pair) |
| `uo_out[0]` | Host UART TX |
| `ui_in[0]`, `ui_in[7:2]` | Emulator inputs in1, in2..in7 (pin indexes 15..21), `N_IN` = 7 |
| `uo_out[7:1]` | Emulator outputs, `N_OUT` = 7 (parameter) |
| `uio[7:0]` | Emulator bidirectional, open-drain capable, `N_BIDIR` = 8 (parameter) |
| `clk` | 50 MHz clock, from an external crystal oscillator for bring-up |
| `rst_n` | Active-low reset |

Pins are logical names. The Tiny Tapeout flow maps them to physical pads. The GPIO and clock specs describe the sky130 pads and QFN-64 package, and must be checked for the IHP shuttle.

## 3. Block list

| # | Block | Purpose |
|---|---|---|
| 1 | Top wrapper (`tt_um_*`) | Connects blocks to the Tiny Tapeout pins |
| 2 | Input sync | Two-flop synchronizers for every asynchronous input (`rst_n`, host RX, emulator inputs) |
| 3 | Host UART RX | Receives host bytes at 115200 baud (divider 434 at 50 MHz) |
| 4 | Host UART TX | Sends response bytes to the host |
| 5 | Frame parser | Finds the sync byte, reads length, collects payload, checks checksum |
| 6 | Command FSM | Executes commands (load memory, push/pop FIFO, read status, config, run/stop) and sends ACK/NAK |
| 7 | Config and status registers | Open-drain mode bits, start address, run/stop, status flags |
| 8 | Program counter (PC) | Address of the instruction being executed. Next-PC mux: PC+1, PC+offset, hold, start address |
| 9 | Instruction memory | Program store. Core read port, host write port |
| 10 | Decoder and control | Opcode to control signals. Handles stalls (empty FIFO, WAIT not matched, DELAY counting) |
| 11 | GPR file | General-purpose registers `r0..rN`, used for loop counters and lengths |
| 12 | Adder and decrementer | PC offset add and `DEC` |
| 13 | Delay counter | Implements `DELAY n` |
| 14 | OSR | 8-bit output shift register. `PULL` loads it, `OUT` sends MSB and shifts left |
| 15 | ISR | 8-bit input shift register. `IN` shifts a sampled bit in from the bottom, `PUSH` sends it out |
| 16 | TX FIFO | Host to program. Instantiated once. Read by `PULL` and `POPR` |
| 17 | RX FIFO | Program to host. Instantiated once. Written by `PUSH` |
| 18 | Pin interface | Per-pin output value, output enable, open-drain logic, synchronized input read mux |
| 19 | Operand muxes | Select sources for OSR load, GPR write, adder input, pin write value |

Removed from the first list: general ALU (not needed), separate buffer blocks (the pad cells and flow handle them), separate loop counters (use GPRs).

## 4. Data flow

```
 PC --> instruction memory --> decoder/control --> stall / next-PC / mux selects
                                  |
        +-------------------------+--------------------------+
        |                         |                          |
   delay counter            GPR file <--> adder/decrement   OSR / ISR
                                 |                          |   |
                          TX FIFO --> (PULL/POPR)     RX FIFO <-- PUSH
                                                            |
                                                 pin interface <--> chip pins
```

Host side:

```
 PC --USB--> USB-UART (adapter or demo-board RP2350) --> ui_in[1] --> host UART RX --> frame parser
                                                                   |
                                                           command FSM --> config/status,
                                                                   |     instruction memory
                                                                   |     write, TX/RX FIFO
                                                                   v
 PC <--USB-- adapter <-- uo_out[0] <-- host UART TX <----------- ACK/NAK and data
```

## 5. Link protocol (host to chip)

- UART 115200 baud, 8N1, at 50 MHz clock.
- Frame: sync byte, command, length, payload, checksum.
- Every frame gets an ACK or NAK response.
- Stop-and-wait: the host waits for ACK or NAK, with timeout and retry.
- A checksum failure produces a NAK, and the host resends.

Commands (minimum list, to be finalized):
- Load instruction memory (address, data)
- Read instruction memory (for verification)
- Push byte to TX FIFO
- Pop byte from RX FIFO
- Read status (FIFO levels, running/stopped, error flags)
- Write config (open-drain mode bits, start address)
- Run, stop, reset

## 6. Program execution rules

- Every instruction takes one cycle, except `DELAY n` (N cycles, minimum 2), and stalls (`PULL`/`POPR` on empty FIFO, `PUSH` on full, `WAIT` until pin matches).
- Undefined opcodes act as NOP.
- Program loads only while the core is stopped or in reset, so the core never reads memory while it's being written.
- Output pins toggle at most every cycle, limited by the 33 MHz pad rating. Input rate is rated 66 MHz.

## 7. Clock and voltage

- Single clock domain. The only asynchronous inputs are `rst_n`, host RX, and emulator inputs. All go through two-flop synchronizers.
- Pads run at the demo board's 3.3 V IO supply (1.71 to 5.5 V range). The core is handled inside the design, so logic is written as one voltage domain.
- Clock: 50 MHz from a crystal oscillator module.

## 8. Open items

These need decisions before or during RTL.

1. **Reset state of every block.** Reminder: decide the start state of each block when reset is given, and record it here. Each block's reset behavior is part of its spec.
2. **ISA encoding.** IMPLEMENTED, see docs/isa.md.
3. **Register count.** DECIDED: 16 GPRs, parametrized (`NUM_REGS`).
4. **OSR and ISR width.** 8 bits (`OSR_W`, `ISR_W`).
5. **FIFO depth.** DECIDED: 8, parametrized (`FIFO_DEPTH`).
6. **Instruction memory depth.** DECIDED: 64 words, parametrized (`PROG_DEPTH`).
7. **Config register map.** Addresses and bit fields for open-drain bits, start address, run/stop, status.
8. **Command set and frame format details.** Opcode values, length field meaning, checksum algorithm.
9. **Stall behavior on host side.** What the chip returns when the host reads an empty RX FIFO.
10. **Flow of run and reset.** How the host starts the program after loading, and whether reset clears FIFOs or only the core.

## 9. Build order (proposed)

1. Input sync and top wrapper skeleton
2. Host UART RX and TX, with cocotb test against a UART model
3. Frame parser and command FSM, with cocotb test using host frames
4. Config and status registers
5. Instruction memory with write port
6. PC and decoder, executing DRIVE, JUMP, NOP
7. Delay counter and DELAY instruction
8. GPR file, adder and decrementer, SET/DEC/JNZ
9. OSR, ISR, TX and RX FIFOs, PULL/POPR/OUT/IN/PUSH
10. Pin interface, open-drain, WAIT
11. Integration test: UART TX program end to end


## 10. Reset states (per block)

Reset is `rst_n`, active low on the pin. Internally it becomes an active-high `rst`, converted in one place (top wrapper). All states below are proposals to review.

| Block | Reset state | Reason |
|---|---|---|
| Top wrapper | Converts `rst_n` to `rst`. Bidirectional pins released (high-Z) | No contention or unwanted pulls on external devices |
| Host UART TX (`uo_out[0]`) | Idle high | UART idle is high. Low would look like a break |
| Host UART RX | Idle, waiting for start bit | Nothing received yet |
| Input sync | Flops reset to idle level (high for UART RX, released for emulator inputs) | Avoids a false start bit from power-up |
| Frame parser / command FSM | Waiting for sync byte, no pending frame | Clean state after reset |
| Config registers | Open-drain mode bits = 0 (push-pull). Start address = 0. Run = stopped | Host configures before running |
| Program counter | Held at start address while reset is high. Advances from start address on release | Known starting point |
| Instruction memory | Array not reset (host loader writes it). Instruction register forced to NOP (`0000`) while reset is high | Power-up always reads NOP |
| Decoder / control | Idle, no stall, no pending operation | Nothing in progress |
| GPR file | All zero | Defined values for loop counters |
| Adder / decrementer | Combinational, no state | None |
| Delay counter | Idle, count 0 | No delay in progress |
| OSR | 0 | Empty |
| ISR | 0 | Empty |
| TX FIFO | Empty (pointers 0) | No host data |
| RX FIFO | Empty (pointers 0) | No program data |
| Pin interface | Bidirectional (`uio`): released, OE = 0. Output-only (`uo_out`): driven to the reset level listed below. Input sync flops at idle | See output pin note |
| Operand muxes | Combinational, no state | None |

### Startup sequence (agreed)

1. Power up or `rst_n` low: instruction register = NOP, PC held at start address, core halted, all FIFOs and config cleared.
2. `rst_n` high: the first cycle is a fetch cycle. The instruction register loads `mem[start]` and the core does nothing else that cycle.
3. Next cycle: the core executes `mem[start]`. From here it runs normally.

This costs one idle cycle at startup, which is harmless.

### Loading (agreed in principle, with a refinement)

The loader is the host's write port into instruction memory, not the PC. The PC is only the read address.

Loading happens while the core is halted. The core is halted by a host command, not by the `rst_n` pin. Reason: the host has to write config registers and memory after the chip boots, and a pin reset would clear them. So there are two resets:

- **Pin reset (`rst_n`):** clears everything, including config and FIFOs. Core halted.
- **Core hold (host command):** the core is halted, but config, FIFOs, and memory are kept. The host writes memory and config during this state, then starts the core.

Rule: memory writes are accepted only while the core is halted. The core never reads a word being written, so there are no glitches.

Current RTL differs from this table in three places, to fix when the blocks are rewritten:
- Pins reset to 0 on all outputs. Bidirectional pins should be released. Output-only pins are driven (see output pin note).
- The instruction register is not reset, so it can hold garbage after power-up.
- Reset is asynchronous. Changing to synchronous reset is decided.

### Output-only pins

Output-only pins (`uo_out`) have no output enable in the Tiny Tapeout template, so they always drive a value. They can't be released. Verify this in the template's `project.v` before the wrapper is written.

Reset levels for output-only pins:
- Host UART TX (`uo_out[0]`): 1 (idle high)
- Emulator outputs (`uo_out[7:1]`): the idle level from config register 0x03 (0 until the host writes it). DECIDED 2026-11-28

If a protocol needs an output that idles high, or needs a pin released, use a bidirectional pin instead. This is why bidirectional pins are the right place for the open-drain protocols.

## 11. Reset decisions

Decided:
- Synchronous reset.
- Power-up reads NOP. Deasserting reset starts the first instruction after one fetch cycle.
- Bidirectional pins released at reset.
- Two resets: pin reset clears everything, host core-hold keeps config and memory.
- Memory is written only while the core is halted.

Still open:
- ~~Reset level for each emulator output pin~~ DECIDED: config register 0x03 (see section 13).

## 12. Pending decisions (as of this doc)

Blocking (needed before host RTL):
1. **Frame format details:** sync byte value, command byte values, length field meaning (payload bytes), checksum algorithm (e.g. 8-bit sum or XOR).
2. **ACK and NAK byte values** and response format for read commands.
3. **Host timeout and retry:** timeout length in bit times, retry count before the host gives up.
4. **Command set and opcodes:** load memory, read memory, push TX, pop RX, read status, write config, run, stop, core reset.
5. **Config register layout:** open-drain bits (one per `uio` pin), start address (6 bits), run/hold bit.
6. **Status register layout:** TX and RX FIFO levels, running/halted, error flags.

Behavior:
7. **RX FIFO full policy.** Options: stall the program (can miss the next start bit), or drop the byte and set an overflow flag. Proposal: drop and set a flag, so the program never stalls on the host.
8. **TX FIFO full on host push.** Proposal: the chip NAKs the push, and the host retries.
9. **Host reads RX FIFO when empty.** Proposal: the chip responds with an error code, not stale data.
10. **Reading status while running.** Confirm reads are allowed without halting the core.

Pins and hardware:
11. **Emulator output reset level.** DECIDED: config register 0x03.
12. **Template check:** confirm in `project.v` that `uo_out` has no output enable, and that `uio_oe` controls the bidirectional pins.
13. **IHP shuttle pad and package.** The GPIO and clock specs describe sky130. Confirm the IHP shuttle's pins, voltages, and package before the board is wired.
14. **Clock source.** 50 MHz crystal oscillator module assumed. Pick the part and confirm its output level is 3.3 V.

Competition:
15. **Judging and interface rules.** Re-read the Jane Street post for interface requirements, judging criteria, and what is taped out. This could override several items above.

Optional, later:
16. `DELAY r` (opcode `1111`) and `JZ r` (opcode `1110`).
17. Loader readback verification (a read command after every write).

## 13. Host protocol v1 (decided)

All items from section 12 that were blocking are decided here. Behavior items 7 to 10 are decided too.

### Frame (host to chip)

| Byte | Field | Notes |
|---|---|---|
| 0 | SYNC | `0x5A`. Parser looks for this only when idle |
| 1 | CMD | Command code (table below) |
| 2 | LEN | Number of payload bytes, 0 to 255 |
| 3.. | PAYLOAD | LEN bytes |
| last | CSUM | Makes the sum of CMD, LEN, PAYLOAD, CSUM equal 0 mod 256 |

### Response (chip to host)

| Byte | Field | Notes |
|---|---|---|
| 0 | SYNC | `0x5A` |
| 1 | STATUS | `0x06` ACK, `0x15` NAK |
| 2 | LEN | Number of data bytes |
| 3.. | DATA | Command result, or error code on NAK |
| last | CSUM | Makes the sum of STATUS, LEN, DATA, CSUM equal 0 mod 256 |

Every command gets exactly one response.

### Commands

| CMD | Name | Payload | Response data | Allowed when |
|---|---|---|---|---|
| `0x01` | WRITE_MEM | addr (1 byte), instruction (2 bytes, big endian) | none | core halted |
| `0x02` | READ_MEM | addr (1 byte) | instruction (2 bytes) | core halted (changed, see 14) |
| `0x03` | PUSH_TX | data bytes (0 to 255) | accepted count (1 byte) | any |
| `0x04` | POP_RX | none | one byte from RX FIFO | any |
| `0x05` | STATUS | none | flags, TX count, RX count | any |
| `0x06` | WRITE_CONFIG | reg ID (1 byte), value (1 byte) | none | core halted |
| `0x07` | RUN | none | none | any |
| `0x08` | HALT | none | none | any |
| `0x09` | CORE_RESET | none | none | any |

Config register IDs:
- `0x00`: open-drain mask, one bit per `uio` pin (1 = open-drain)
- `0x01`: start address (6 bits used, must be < PROG_DEPTH)
- `0x02`: control. bit 0 = `push_block` (PUSH stalls on a full RX FIFO instead of dropping). Added in v1
- `0x03`: output idle levels. Bit i is the idle level of output-only pin `uo_out[i+1]` (pin index 8+i). The pins take these levels on every reset and one cycle after the register is written. Added in v1, after review: without it, idle-high lines (UART TX, active-low CS) sat low from reset until the program's first DRIVE

Status flags byte:
- bit 0: running (1) or halted (0)
- bit 1: RX overflow occurred since last STATUS (sticky, cleared by STATUS)
- bit 2: TX FIFO full
- bit 3: RX FIFO empty
- bit 4: TX FIFO empty (added in v1)
- bit 5: RX FIFO full (added in v1)

### Error codes (NAK data byte)

| Code | Meaning |
|---|---|
| `0x01` | RX FIFO empty (POP_RX) |
| `0x02` | Core running (WRITE_MEM or WRITE_CONFIG refused) |
| `0x03` | Unknown command |
| `0x04` | Bad address (addr ≥ PROG_DEPTH) |
| `0x05` | Bad checksum |
| `0x06` | Bad length (LEN wrong for the command). Added in v1 |

NAK priority: 05 > 03 > 06 > 02 > 04 > 01. Bad config ID or value uses 04.

### Behavior decisions

- **RX FIFO full (item 7):** the byte is dropped and the overflow flag is set. The program never stalls on the host.
- **TX FIFO full on PUSH_TX (item 8):** the chip accepts as many bytes as fit and reports the count. The host resends the rest.
- **Empty RX on POP_RX (item 9):** NAK with error `0x01`. No stale data is returned.
- **Status while running (item 10):** allowed. STATUS, POP_RX, PUSH_TX, and HALT work at any time.
- **Host timeout and retry (item 3):** 50 ms per command, 3 retries, then the host reports failure.
- **Bad checksum:** the chip sends NAK `0x05`, then waits for the next SYNC.
- **CORE_RESET:** resets the PC and core state, clears both FIFOs, returns all pins to their reset state, and halts the core. Keeps memory and config. Pin reset (`rst_n`) clears everything.

### Worked examples (checksums verified)

| What | Bytes on the wire |
|---|---|
| WRITE_MEM addr 0, instruction `0x1021` | `5A 01 03 00 10 21 CB` |
| PUSH_TX `0x55` | `5A 03 01 55 A7` |
| POP_RX | `5A 04 00 FC` |
| Response: ACK, no data | `5A 06 00 FA` |
| Response: PUSH_TX accepted 1 | `5A 06 01 01 F8` |
| Response: POP_RX with RX empty | `5A 15 01 01 E9` |

Checksum check: the receiver sums every byte after SYNC, including CSUM. A valid frame sums to 0 mod 256.


## 14. Implementation v1 (block level, 2026-11-15)

Every block below exists in `src/` and has a block-level cocotb test in
`verif/<block>/`. Integration is in section 15.

### Block list changes

| Change | Block | Why |
|---|---|---|
| Added | `reset_sync` | rst_n is asynchronous. Async assert / sync release, so the synchronous resets everywhere else leave reset on one clean edge |
| Added | `frame_tx` | Response builder (SYNC, STATUS, LEN, DATA, CSUM) between cmd_ctrl and the UART TX |
| Split | `frame_rx` + `cmd_ctrl` | Parser turns bytes into events without buffering the payload; controller acts on them |
| Merged | adder/decrementer, operand muxes into `bb_core` | They are a `+1`, a `-1` and a few 2:1 muxes. Separate modules add ports and no testability |
| Merged | GPR file, delay counter, OSR, ISR instantiated inside `bb_core` | Core-private state; each still has its own module and block test |
| Reused | `shift_reg` for both OSR and ISR | Both shift left MSB-first; one tested module |
| Reused | `fifo` for both FIFOs | TX FIFO uses the new transactional mode (`TXN=1`), RX FIFO the plain mode |

### Behaviour decisions made during implementation

1. **PUSH_TX is transactional.** Payload bytes go into the TX FIFO as tentative writes, invisible to the core. They are committed only if the checksum is good, and rolled back on a bad checksum, an abort, or a dropped frame. Without this, a corrupted frame would hand garbage bytes to the protocol program.
2. **PUSH_TX accepts the longest prefix that fits.** Once one byte is refused, the rest of that frame is refused too, so the accepted count always means "the first N bytes".
3. **Inter-byte timeout.** The parser aborts a frame after 2^17 cycles (2.6 ms) of silence, or on a UART framing error inside a frame. That is far below the host's 50 ms retry timeout, so a half-received frame can never swallow the retry.
4. **One response at a time.** A frame that ends while the previous response is still being sent is dropped, with no side effects and no response. The host retries.
5. **READ_MEM only while halted.** The host shares the core's instruction-memory read mux instead of having its own. That saves a second 64:1 × 16-bit read mux (~12k um² on IHP, about 9% of the chip).
6. **CORE_RESET halts the core and resets the pins**, so the host always restarts from a known state with RUN. Bidirectional pins are released. Output-only pins go to their idle levels (config 0x03).
7. **UART RX waits for idle after a framing error.** Without this, the end of a line break decodes as a garbage byte with a valid stop bit.
8. **UART TX has zero gap between back-to-back bytes.** in_ready is high in the last cycle of the stop bit.
9. **RX FIFO full policy is configurable.** Drop + sticky overflow (default, as decided in 13), or stall (`push_block`, config 0x02). Stall is right for SPI/I2C reads, where the program sets the pace. Drop is right for UART RX, where stalling would miss the next start bit.
10. **Open-drain output data is forced to 0**, so releasing a pin can never drive it high even for one cycle. Bidirectional pins are released until first written.
11. **Instruction memory and FIFO storage are not reset** (no reset muxes). Everything else uses a synchronous reset.
12. **Output idle levels are a config register (0x03)**, not a build-time constant (review decision, 2026-11-28). Recommended host sequence after power-up: WRITE_CONFIG 0x03 (the idle lines go to idle at once), 0x00 open-drain mask, WRITE_MEM ..., RUN. Integration note: on a pin reset, pin_io copies the idle value from config_regs while both are in reset, so the reset must last at least 2 clock cycles. reset_sync always provides that.

### Review decisions (2026-11-28)

- Pins at reset: nothing in the chip pulls a pin up. Bidirectional pins are released (high-Z), so the bus level comes from external pull-ups. Output-only pins drive their configured idle level. Host TX drives 1. Whether the IHP TT pads have a built-in pull-up is still to be checked in the template phase.
- RUN/HALT: kept. In normal operation the program is loaded once and runs. While running, only PUSH_TX / POP_RX / STATUS are used. HALT stops a stuck or finished program without resetting the pins.
- Instruction memory: keep option A (one memory, written only while halted; data through the FIFOs). Option C (two instruction banks with a swap) is fully specified in `options/option_c_dual_bank/` for later.
- The frame timeout is host-link only. It cannot affect the core or pin timing.

### Area estimate (IHP SG13G2, yosys + ABC, typical corner, cell area only)

See `synth/area_report.txt` (regenerate with `synth/area.sh`). Total is about
136,000 um² before placement and routing. The instruction memory is 61% of it.

## 15. Integration: tt_um_kiyotakaayanokouji280_protocol_emulator (2026-11-28)

`src/project.sv` connects every block to the Tiny Tapeout port list
(ui_in, uo_out, uio_in, uio_out, uio_oe, ena, clk, rst_n). `ena` is ignored.

### Top-level rules

| Topic | Implementation |
|---|---|
| Pin reset | `reset_sync` (async assert, sync release, 2 stages) -> `rst_pin` for every block |
| Core reset | `core_rst = rst_pin \| core_reset_q`. The CORE_RESET pulse from cmd_ctrl is registered once, so the reset net (core, both FIFOs, pins) is driven from a flop. CORE_RESET therefore takes effect one cycle after the command is accepted; the halt (run_clr) happens on the accept edge |
| Input sync | 2 flops on ui_in[1] host RX (reset 1), {ui_in[7:2], ui_in[0]} inputs (reset 1), uio_in (reset 1) |
| Instruction memory read | `raddr = running ? core : host`. Only one read mux |
| FIFOs | TX FIFO transactional (host writes, core reads), RX FIFO plain (core writes, host reads). Both are cleared by CORE_RESET |
| Outputs | uo_out[0] = host UART TX flop. uo_out[7:1], uio_out, uio_oe come straight from pin_io flops, so no pad glitches |

### Host bring-up sequence (for the PC tool)

1. Pulse rst_n (or power up).
2. WRITE_CONFIG 0x03 (output idle levels). Idle-high lines go high at once.
3. WRITE_CONFIG 0x00 (open-drain mask), 0x02 (push_block), 0x01 (start address) as needed.
4. WRITE_MEM every program word; READ_MEM to verify (optional).
5. RUN. Then stream with PUSH_TX / POP_RX and poll STATUS.
6. To change protocol: HALT (pins hold), or CORE_RESET (pins to idle), then go to step 2.

### Chip-level verification (test/)

Environment (`verif/common/sysenv.py`): one World loop per clock cycle models
the host PC's UART, a uio bus with pull-ups, push-pull and open-drain
devices, and target devices (UART RX/TX, SPI mode-0 slave, I2C slave with
clock stretching). Invariants checked on every cycle of every test: no bus
contention, open-drain pins never driven high, input-only pins never
driven, no X/Z on outputs after reset.

| Group | Tests |
|---|---|
| Reset | reset state, outputs quiet while rst_n is low, rst_n mid-operation |
| Host link | spec examples byte for byte, all 64 words round trip, every NAK code and the priority order, garbage / cut-off frame timeout / framing error / line break recovery, host baud -3% and +3%, stop-and-wait violation (frame dropped, no side effect) |
| Control | idle-level register, blink exact timing + HALT freeze + RUN resume, CORE_RESET + start_addr, CORE_RESET restores every pin (HALT keeps them), pin map of every pad |
| Protocols | UART TX (40 bytes, flow control, exact bit grid), UART RX (3 bursts at -3/0/+3% baud), UART RX bad stop bit, SPI mode 0 full duplex (12 bytes each way), I2C write with ACK/NACK and clock stretching |
| Data path | RX overflow drop + sticky flag vs push_block, rejected PUSH_TX (bad checksum / timeout) never reaches the pins |
| Soak | 400 random commands (valid, invalid, bad checksum, garbage) while random FIFO-free programs run; every response checked against a frame-level model |

The same 22 tests also run on a yosys gate netlist (`python3 verif/run_all.py --netlist`).

Mutation check of the top level: 7 wiring bugs planted (read mux inverted,
FIFO not cleared by CORE_RESET, inputs rotated, pins ignore CORE_RESET,
idle apply dead, push_block dead, overflow not wired). All 7 are caught.
The pins-ignore-CORE_RESET mutant first survived, which led to the
`test_core_reset_restores_every_pin` test.

Found by the chip tests: the UART RX *program* re-triggered on a long low
line after a framing error. Fixed in `programs.uart_rx` (WAIT for high first).
No RTL bug was found at chip level.

### Full-chip synthesis (IHP SG13G2 typical, yosys + ABC, real parameters)

| Measure | Value | 8x4 budget |
|---|---|---|
| Cell area | 134,041 um² area-driven / 138,904 um² delay-driven mapping (about 58% sequential) | ~1,000,000 um² (14%) |
| Cells | 5,926 area-driven / 8,726 delay-driven | ~32,000 (19-27%) |
| Flops | 1,635 | – |
| Longest path | 26 gate levels | – |
| ABC delay estimate (no wires) | 10.9 ns | 20 ns at 50 MHz |

The longest topological path is a **false path**: GPR -> core next-PC ->
shared imem read mux -> READ_MEM response register. It can never be
exercised, because READ_MEM is refused while running. If place-and-route
timing is tight, declare it false in the SDC, or register the READ_MEM data.

### Known limitations and open points

1. **Power-up output level.** DECIDED 2026-11-29: no RTL change. Each protocol
   sets its own starting levels in software: the host writes config 0x03
   (output idle levels) and the program's first DRIVEs set the rest. For a
   line that must be correct even before the host has configured the chip,
   put that signal on a uio pin and fit an external pull-up or pull-down of
   the right polarity. uio pins are released (high-Z) from reset until the
   program drives them. uo_out pins cannot be released, because the Tiny
   Tapeout template has no output enable for them, so "turning outputs into
   IO pins" means using the uio pins.
2. **RUN before loading** executes random memory (the array is not reset).
   The host must load before RUN.
3. **Host baud depends on the board clock.** VERIFIED 2026-11-29: the demo
   board's RP2350 makes the project clock with PWM. For a 50 MHz request,
   `set_clock_hz` (tt-micropython-firmware `clock_project_PWM` /
   `_get_best_rp2040_freq`) sets the RP2350 system clock to 100 MHz and
   divides by 2, giving exactly 50 MHz. The supported range is 1 Hz to
   66.5 MHz. 434 cycles/bit gives 115,207 baud (+0.006%). Set `clock_hz:
   50000000` in info.yaml (done). For a different board clock, change CLK_HZ
   and re-harden.
4. **Stop-and-wait with no sequence number.** If an ACK is lost, the retry
   repeats the command (a duplicate PUSH_TX). This is a protocol limitation.
6. **Host UART pins vs the demo board.** DONE 2026-11-29: host RX moved to
   ui_in[1], TX stays on uo_out[0]. This is Tiny Tapeout's suggested
   "ui_in[1] - RX / uo_out[0] - TX" pair, so a PC can reach the chip through
   the demo board's USB and RP2350 instead of a separate adapter. Emulator
   input in1 moved to ui_in[0]; pin indexes and programs are unchanged.
   Still to do: the RP2350-side bridge (a MicroPython script that forwards
   USB serial to these pins), which the firmware docs do not describe.
5. ~~Top module name~~ DONE: `tt_um_kiyotakaayanokouji280_protocol_emulator` (GitHub user KiyotakaAyanokouji280).
