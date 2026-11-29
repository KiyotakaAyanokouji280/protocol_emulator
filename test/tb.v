`default_nettype none
`timescale 1ns / 1ps

/* Chip-level testbench wrapper (Tiny Tapeout template style).
   cocotb (test.py) drives clk, rst_n, ena, ui_in, uio_in and reads the outputs.

   RTL runs override two parameters to keep simulation fast: an 8-cycle host
   UART bit and a 2000-cycle frame timeout. A gate-level netlist has its
   parameters fixed at hardening time (434 cycles/bit = 115200 baud at 50 MHz,
   131072-cycle timeout), so in GL_TEST / NETLIST mode the tb parameters only
   tell test.py which values the netlist was built with. */
module tb #(
`ifdef GL_TEST
    parameter integer CLKS_PER_BIT   = 434,
    parameter integer TIMEOUT_CYCLES = 131072
`else
    parameter integer CLKS_PER_BIT   = 8,
    parameter integer TIMEOUT_CYCLES = 2000
`endif
) ();

  // Dump the signals to an FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

`ifdef GL_TEST
  tt_um_kiyotakaayanokouji280_protocol_emulator user_project (
`elsif NETLIST
  tt_um_kiyotakaayanokouji280_protocol_emulator user_project (
`else
  tt_um_kiyotakaayanokouji280_protocol_emulator #(
      .CLKS_PER_BIT  (CLKS_PER_BIT),
      .TIMEOUT_CYCLES(TIMEOUT_CYCLES)
  ) user_project (
`endif
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

endmodule
