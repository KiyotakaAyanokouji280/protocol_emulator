# Makefile for the chip-level tests (Tiny Tapeout template layout).
# See https://docs.cocotb.org/en/stable/quickstart.html for more info.
#
#   make                 RTL simulation (fast host baud, all tests)
#   GATES=yes make       gate-level simulation (run by the GitHub GL action;
#                        smoke tests only, at the real 115200 baud)
#   make NETLIST=1       yosys generic netlist from ../synth/netlist.sh
#                        (all tests, fast host baud)

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = project.sv \
                  input_sync.sv reset_sync.sv \
                  host_uart_rx.sv host_uart_tx.sv frame_rx.sv frame_tx.sv \
                  cmd_ctrl.sv config_regs.sv fifo.sv imem.sv \
                  bb_core.sv gpr_file.sv delay_counter.sv shift_reg.sv pin_io.sv

ifeq ($(GATES),yes)

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

else ifeq ($(NETLIST),1)

# yosys generic netlist (synth/netlist.sh 8 2000)
SIM_BUILD				= sim_build/netlist
COMPILE_ARGS    += -DNETLIST
VERILOG_SOURCES += $(PWD)/../synth/out/netlist.v

else

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

endif

# Parameter overrides for RTL runs (verif/run_all.py uses this), e.g.
#   make PARAMS="CLKS_PER_BIT=13 TIMEOUT_CYCLES=3000"
ifneq ($(PARAMS),)
SIM_BUILD := $(SIM_BUILD)_$(shell echo '$(PARAMS)' | md5sum | cut -c1-8)
COMPILE_ARGS += $(foreach p,$(PARAMS),-Ptb.$(p))
endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test

# Shared test environment (host model, device models, assembler, programs)
export PYTHONPATH := $(PWD)/../verif/common:$(PWD):$(PYTHONPATH)
export GATES

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
