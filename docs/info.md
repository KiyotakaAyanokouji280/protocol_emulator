<!---
This file is used to generate the project datasheet.
-->

## How it works

The chip is a small programmable sequencer for **cycle-accurate bit-banging**.
Instead of hard-wiring one protocol, a PC loads a short program (up to 64
16-bit instructions) over a UART link, and the program drives and samples the
emulator pins with exact clock-cycle timing. The same silicon can then act as
a UART, an SPI master, an I2C master, or any custom serial protocol.

Main blocks:

- **Host link**: a 115200-baud UART (`ui[1]` RX, `uo[0]` TX, Tiny Tapeout's standard USB-UART pins) carrying framed
  commands: `SYNC 0x5A, CMD, LEN, PAYLOAD, CSUM`. Each frame gets exactly one
  ACK/NAK response. Commands: write/read program memory, push data to the
  program, pop results, read status, write config, run, halt, core reset.
- **Sequencer core**: a one-instruction-per-cycle machine with no branch
  penalty, 16 8-bit registers, an output shift register (OSR) and an input
  shift register (ISR). Its 16 instructions include `DRIVE`, `WAIT`, `DELAY`,
  `OUT`, `IN`, `PULL`, `PUSH`, loops and conditional jumps (see the ISA in
  `docs/isa.md`).
- **FIFOs**: 8-byte TX (PC to program) and RX (program to PC). PC data only
  reaches the program once its frame's checksum has been verified.
- **Pins**: 7 dedicated outputs, 7 dedicated inputs and 8 bidirectional pins.
  Each bidirectional pin can be set to push-pull or open-drain (for I2C-style
  buses), and each output's idle level is configurable.

All inputs pass through 2-flop synchronizers. Every instruction has a fixed,
documented cycle count, so waveforms are deterministic.

## How to test

1. Set the project clock to 50 MHz and reset the design.
2. Connect the host UART at 115200 8N1: either the demo board's RP2350 as a
   USB-serial bridge on `ui[1]` / `uo[0]`, or a 3.3 V USB-UART adapter
   (adapter TX to `ui[1]`, adapter RX to `uo[0]`). In the adapter case, keep
   the RP2350 from driving the inputs.
3. From the PC: write config `0x03` (output idle levels) and, if needed, config
   `0x00` (open-drain mask). Then send `WRITE_MEM` for each program word,
   then `RUN`.
4. Stream data with `PUSH_TX` / `POP_RX`, and poll `STATUS`.

Example frames (hex):

| Action | Bytes |
|---|---|
| Write word `0x1021` at address 0 | `5A 01 03 00 10 21 CB` |
| Push one byte `0x55` | `5A 03 01 55 A7` |
| ACK response, no data | `5A 06 00 FA` |

Example program, UART TX on `OUT1` at 16 clocks per bit (the PC sends bytes
bit-reversed because `OUT` is MSB-first):

```
        DRIVE out1, 1
next:   PULL
        DRIVE out1, 0
        SET   r1, 8
        DELAY 14
bit:    OUT   out1
        DELAY 13
        DEC   r1
        JNZ   r1, bit
        DRIVE out1, 1
        DELAY 13
        JUMP  next
```

## External hardware

- The host link: the demo board's RP2350 (USB) or a 3.3 V USB-UART adapter.
- The device under emulation (any UART/SPI/I2C peripheral) on the emulator pins.
- Pull-up resistors on open-drain lines (I2C). Bidirectional pins are released
  (high-Z) from reset until the program first drives them, so an external
  pull-up or pull-down also sets each line's level before configuration.
