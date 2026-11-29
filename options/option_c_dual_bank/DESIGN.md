# Option C: dual-bank instruction memory (NOT IMPLEMENTED)

Status: **parked** (review decision, 2026-11-28). v1 uses option A: one
instruction memory, written only while the core is halted. This note holds
everything needed to switch to option C later, without redoing the design
work.

Baseline: the v1 RTL in `../../src/` and tests in `../../verif/` and `../../test/`, as of
2026-11-28 (`python3 verif/run_all.py` all green). Option C is a change on top of
that baseline.

## 1. What it gives

* The host loads a new protocol program into the **inactive bank while the
  current program keeps running**, then swaps banks with no downtime and
  without touching the pins.
* `READ_MEM` works while running (on the inactive bank), because each bank
  has its own read mux.
* Instant switching between two resident protocols (e.g. bank 0 = I2C
  master, bank 1 = SPI master) with one SWAP command.

## 2. Interface changes

ISA: **unchanged.** Programs are not aware of banks.

Host protocol (architecture.md section 13):

| Change | Detail |
|---|---|
| WRITE_MEM / READ_MEM address byte | bit 7 = bank (0/1), bits [6:0] = word address (< PROG_DEPTH). With PROG_DEPTH = 64, bit 6 must be 0 (NAK 04) |
| Access rule | Inactive bank: any time. Active bank: halted only (NAK 02 while running, as today) |
| New command `0x0A SWAP` | LEN 0. Halted: switch at once, PC <= start_addr, next RUN fetches from the new bank. Running: set `swap_pending`; the switch happens at the next safe point (section 3). ACK straight away in both cases |
| STATUS flags | bit 6 = active bank, bit 7 = swap pending |
| CORE_RESET | Also clears `swap_pending`. Does NOT change the active bank |
| Pin reset | Active bank = 0, no swap pending |

## 3. When a running swap happens (the main design choice)

The swap must never land in the middle of a protocol transaction.

| Rule | Pros | Cons |
|---|---|---|
| **(a) On a taken jump to `start_addr`** (recommended) | No new opcode. Every protocol loop already returns to the top, and the top of the loop is the natural "between transactions" point | If the program never jumps to `start_addr`, the swap never happens. The host sees `swap_pending` stay set in STATUS and falls back to HALT, SWAP, RUN |
| (b) When the core stalls in PULL on an empty TX FIFO | Natural idle point for streaming programs | Not every program uses PULL. The swap timing depends on the host's data flow |
| (c) A dedicated SWAPPOINT instruction | Explicit, programmer-controlled | All 16 opcodes are used, so it means giving up JZ or DELAYR |

Mechanics for rule (a), all in one clock edge:
* The swap condition is `swap_pending && executing && adv && jump && f_tgt == start_addr`.
* On that edge `active_bank` flips. The IR loads the word from the NEW bank at `start_addr` (the read mux is selected by `active_bank_next`, so there is no bubble and no extra fetch cycle).
* GPRs, OSR, ISR, FIFOs and pins are kept. The new program must initialise any register it uses. (Alternative: clear the GPRs on swap. Costs nothing, but stops a program passing state across a swap.)
* Timing: exactly the same as a normal taken jump, so pin timing stays deterministic.

## 4. RTL change list

| File | Change |
|---|---|
| `src/imem_banks.sv` (new) | Two `imem` instances. Write port: decoded by the bank bit. Core read: `bank_sel = active_bank_next`. Host read: the other bank, or either bank while halted. Exposes `active_bank`, `swap_now` |
| `src/imem.sv` | No change (instantiated twice) |
| `src/bb_core.sv` | New input `swap_pending`, new output `swap_now` (the condition above). `imem_raddr` unchanged |
| `src/config_regs.sv` | `active_bank` and `swap_pending` flops. Inputs `swap_req` (from cmd_ctrl), `swap_now` (from core) and `halted_swap` (immediate) |
| `src/cmd_ctrl.sv` | SWAP command, bank bit in the address checks, the active/inactive bank rule, STATUS bits 6/7. READ_MEM allowed while running for the inactive bank |
| top / integration | The host-read mux in v1 (`running ? core : host`) is replaced by the bank wrapper |

## 5. Cost (IHP SG13G2, estimated from synth/area_report.txt)

| Item | Area |
|---|---|
| Second imem bank (64x16 flops + enable muxes + read mux) | ~83,000 um² |
| 16-bit 2:1 core read select + host read select | ~600 um² |
| Bank/pending flops, compare `f_tgt == start_addr`, command decode | ~800 um² |
| **Total added** | **~84,000 um²** (v1 ~136k -> ~220k, about 22% of the 8x4 allocation) |

Power: the inactive bank's flops only toggle when written. The clock tree
grows with 1024 more flops, so clock power rises by roughly 60%.
(Per-word clock gating, from the imem notes, recovers most of that.)

Cheaper variant: two banks of 32 words each (same total as v1's 64). That
adds only ~1k um², but each program is limited to 32 words.

## 6. Test plan (add to the existing suites)

* `imem_banks` block: independent banks, write decode, read select, host read of the other bank during core reads.
* `cmd_ctrl`: bank bit, NAK 02 on the active bank while running, ACK on the inactive bank while running, SWAP halted vs running, STATUS bits 6/7. Extend `HostModel`.
* `bb_core` (harness with two banks):
  - a swap happens exactly on a taken jump to `start_addr`, never on any other jump or a fall-through;
  - no bubble: pin timing around the swap is identical to a normal loop iteration;
  - `swap_pending` clears on the swap;
  - random programs: random SWAP requests while running, lock-step against a two-bank `CoreModel`.
* Protocol test: UART TX running from bank 0 while bank 1 is loaded with SPI; swap; check that the UART byte in flight completes and the next transaction is SPI.

## 7. Open questions to settle before implementing

1. Swap rule (a), (b) or (c)? (Recommended: a.)
2. Keep or clear the GPRs on swap? (Recommended: keep, and document it.)
3. 2 x 64 words (~84k um² more) or 2 x 32 words (~1k um² more)?
4. Should `start_addr` be per bank? (Not needed: the host sets `start_addr` before SWAP. But then "jump to start_addr" means the new value, so the host must write it while halted, or make it per bank.)
