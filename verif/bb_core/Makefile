VERILOG_SOURCES  = $(TB)/bb_core/tb_core.sv $(RTL)/bb_core.sv $(RTL)/imem.sv $(RTL)/fifo.sv \
                   $(RTL)/gpr_file.sv $(RTL)/delay_counter.sv $(RTL)/shift_reg.sv
COCOTB_TOPLEVEL  = tb_core
COCOTB_TEST_MODULES = test_bb_core
PARAMS ?= PROG_DEPTH=64 NUM_REGS=16 FIFO_LOG2=3
include ../common/block.mk
