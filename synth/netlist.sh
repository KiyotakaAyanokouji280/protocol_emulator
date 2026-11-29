#!/usr/bin/env bash
# Synthesize tt_um_kiyotakaayanokouji280_protocol_emulator to a generic gate netlist for netlist simulation.
#   synth/netlist.sh [CLKS_PER_BIT] [TIMEOUT_CYCLES]   (defaults 8 2000 = test values)
# Output: synth/out/netlist.v, run with: cd test && make NETLIST=1
set -euo pipefail
cd "$(dirname "$0")"
CPB=${1:-8}; TO=${2:-2000}
mkdir -p out
SRCS=$(ls ../src/*.sv | tr '\n' ' ')
yosys -q -l out/netlist.log -p "read_verilog -sv -DSYNTHESIS $SRCS; \
  chparam -set CLKS_PER_BIT $CPB -set TIMEOUT_CYCLES $TO tt_um_kiyotakaayanokouji280_protocol_emulator; \
  synth -top tt_um_kiyotakaayanokouji280_protocol_emulator -flatten; check -assert; write_verilog -noattr out/netlist.v"
if grep -q "Latch inferred" out/netlist.log; then echo "ERROR: latch inferred"; exit 1; fi
echo "synth/out/netlist.v (CLKS_PER_BIT=$CPB TIMEOUT_CYCLES=$TO)"
