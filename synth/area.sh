#!/usr/bin/env bash
# Per-block area estimate on IHP SG13G2 (yosys + ABC, typical corner).
#
#   synth/area.sh [path/to/sg13g2_stdcell_typ_1p20V_25C.lib]
#
# Without an argument the liberty file is downloaded once into synth/lib/.
# Numbers are pre-placement cell area only (no routing, no fill, no buffers
# added by placement/CTS), so treat them as a lower bound; the real flow
# typically lands 1.5-2x higher once utilisation is taken into account.
set -euo pipefail
cd "$(dirname "$0")"
LIB=${1:-lib/sg13g2_stdcell_typ_1p20V_25C.lib}
if [ ! -f "$LIB" ]; then
  mkdir -p lib
  curl -sSfL -o "$LIB" "https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/main/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/sg13g2_stdcell_typ_1p20V_25C.lib"
fi
RTL=../src
SRCS=$(ls $RTL/*.sv | tr '\n' ' ')
mkdir -p out
# block : parameters (yosys chparam form). Depth = longest path in generic
# gates between flops (a timing proxy; 50 MHz allows roughly 40+ levels).
BLOCKS="input_sync:-set WIDTH 15
reset_sync:
host_uart_rx:
host_uart_tx:
fifo:-set TXN 1
fifo:-set TXN 0
imem:
gpr_file:
delay_counter:
shift_reg:
pin_io:
config_regs:
frame_rx:
frame_tx:
cmd_ctrl:
bb_core:
tt_um_kiyotakaayanokouji280_protocol_emulator:"
printf "%-16s %-12s %10s %6s %6s %6s %6s\n" block params "area_um2" cells flops "seq%" depth
echo "$BLOCKS" | while IFS=: read -r top params; do
  tag=$top${params:+_$(echo "$params" | tr -dc 'A-Za-z0-9')}
  yosys -q -l out/$tag.log -p "
    read_verilog -sv -DSYNTHESIS $SRCS
    ${params:+chparam $params $top}
    synth -top $top -flatten
    tee -o out/$tag.ltp ltp -noff
    dfflibmap -liberty $LIB
    abc -liberty $LIB
    opt_clean -purge
    tee -o out/$tag.stat stat -liberty $LIB
  " >/dev/null 2>&1 || { echo "$top: synthesis failed (see synth/out/$tag.log)"; continue; }
  area=$(grep -i "Chip area" out/$tag.stat | awk '{print $NF}')
  cells=$(grep "Number of cells" out/$tag.stat | head -1 | awk '{print $NF}')
  flops=$(grep -E "^ +sg13g2_(s?df|dl)" out/$tag.stat | awk '{s+=$2} END{print s+0}')
  seq=$(grep "sequential elements" out/$tag.stat | grep -o "[0-9.]*%" )
  depth=$(grep -o "length=[0-9]*" out/$tag.ltp | head -1 | cut -d= -f2)
  printf "%-16s %-12s %10.0f %6s %6s %6s %6s\n" "$top" "${params#-set }" "$area" "$cells" "$flops" "${seq:-}" "${depth:-?}"
done
