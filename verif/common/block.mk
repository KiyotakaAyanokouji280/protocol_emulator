# Shared cocotb Makefile fragment for the block testbenches.
#
# A block Makefile sets VERILOG_SOURCES (using $(RTL) and $(TB)),
# COCOTB_TOPLEVEL, COCOTB_TEST_MODULES and optional PARAMS, then includes this
# file:
#
#   PARAMS = DEPTH_LOG2=3 TXN=1
#   include ../common/block.mk
#
# Each NAME=VALUE in PARAMS becomes an iverilog -P override on the toplevel.

COMMON := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
TB     := $(abspath $(COMMON)/..)
RTL    := $(abspath $(COMMON)/../../src)

SIM           ?= icarus
TOPLEVEL_LANG ?= verilog
WAVES         ?= 0

# One build directory per parameter set, so changing PARAMS always rebuilds.
SIM_BUILD ?= sim_build/$(shell echo '$(PARAMS)' | md5sum | cut -c1-8)

COMPILE_ARGS += $(foreach p,$(PARAMS),-P$(COCOTB_TOPLEVEL).$(p))

export PYTHONPATH := $(COMMON):$(CURDIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
