VERILOG_SOURCES  = $(TB)/cmd_ctrl/tb_cmd_ctrl.sv $(RTL)/cmd_ctrl.sv $(RTL)/imem.sv \
                   $(RTL)/fifo.sv $(RTL)/config_regs.sv
COCOTB_TOPLEVEL  = tb_cmd_ctrl
COCOTB_TEST_MODULES = test_cmd_ctrl
PARAMS ?= PROG_DEPTH=64 FIFO_LOG2=3
include ../common/block.mk
