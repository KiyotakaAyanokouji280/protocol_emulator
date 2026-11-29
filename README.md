![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

# Protocol Emulator

A programmable, cycle-accurate bit-banging chip for the
[Jane Street protocol emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/),
built on [Tiny Tapeout](https://tinytapeout.com) (IHP 130 nm CMOS5L, 8x4 tiles).

A PC loads a short program over UART. The program then drives and samples the
emulator pins with exact clock-cycle timing, so one chip can act as a UART,
an SPI master, an I2C master or any custom serial protocol.

- Datasheet (Tiny Tapeout): [docs/info.md](docs/info.md)
- Architecture, host protocol and design decisions: [docs/architecture.md](docs/architecture.md)
- Instruction set: [docs/isa.md](docs/isa.md)

## Repository layout

```
src/            RTL (SystemVerilog, yosys-compatible subset); top = project.sv
test/           chip-level cocotb tests through the real pins (Tiny Tapeout layout,
                run by the GitHub "test" and "gl_test" actions)
verif/          block-level cocotb tests, one folder per block
verif/common/   shared test code: assembler (bb_isa.py), core reference model,
                host/device world model (sysenv.py), protocol programs
verif/run_all.py  full regression: every block x every parameter set + chip tests
synth/          yosys scripts: area per block on IHP cells, gate netlist for simulation
docs/           datasheet, architecture, ISA, progress log
options/        parked design options (dual-bank instruction memory)
```

## Running the tests locally

Requires Icarus Verilog 12+, Python 3.11+ with `pip install -r test/requirements.txt`, and yosys.

```bash
cd test && make                       # chip-level tests (RTL)
python3 verif/run_all.py              # everything: blocks + chip, all parameter sets
python3 verif/run_all.py --netlist    # plus the chip tests on a yosys gate netlist
python3 verif/run_all.py --full       # plus the slow 115200-baud UART block runs
synth/area.sh                         # area per block on IHP standard cells
```

## Status

- All blocks pass their block-level tests (random + directed, checked against reference models).
- The integrated chip passes 23 chip-level tests through its pins, covering:
  - the host protocol, including error handling and noise;
  - UART TX/RX, SPI and I2C end to end against device models;
  - an RX overflow test and a random command soak.
- Synthesis estimate on IHP cells: about 134k um² of cells (about 14% of 8x4 tiles); critical path about 11 ns without wires, against a 20 ns budget.
- Next step: Tiny Tapeout hardening (GDS action) and timing closure.
