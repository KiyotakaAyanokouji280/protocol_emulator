// ============================================================================
// imem: instruction memory. One synchronous write port, one combinational
// read port.
//
//   * Write: we on a rising edge stores wdata at waddr. Only the host link
//     writes, and only while the core is halted.
//   * Read: rdata = mem[raddr], combinational. The core registers it into its
//     instruction register (IR), so the memory itself has no output flop.
//     The read address is shared between the core (running) and the host
//     READ_MEM command (halted); the mux sits outside this block. Sharing one
//     read mux instead of building a second one saves ~12k um2 on IHP SG13G2
//     (289 mux4 + glue at 64x16).
//   * Addresses >= DEPTH read as 0 (NOP) and writes to them are ignored.
//   * The array is not reset. Power-up content is random; the host must load
//     the program before RUN.
//
// Implementation: flops (DEPTH*WIDTH = 1024 at 64x16). This is the largest
// block in the design: ~83k um2 on IHP SG13G2, of which ~50k is the flops,
// ~19k the per-bit write-enable muxes (the library has no enable flop) and
// ~12k the read mux. Alternatives, to revisit after the first hardening run:
//   * per-word clock gating (sg13g2_lgcp ICG cells): removes the ~19k of
//     enable muxes and most of the clock power of the array, at the cost of
//     64 gated clocks for CTS to balance.
//   * latch-based array (dlhq 30.8 um2 vs flop 49 um2): ~40% smaller storage,
//     but needs a glitch-free write pulse and makes STA harder.
//   * SRAM macro: only pays off at much larger depths.
//   * DEPTH = 32 halves the block (41k um2) if the protocols fit.
// ============================================================================
module imem #(
    parameter integer DEPTH = 64,
    parameter integer WIDTH = 16,
    parameter integer AW    = $clog2(DEPTH)
)(
    input  logic             clk,

    input  logic             we,
    input  logic [AW-1:0]    waddr,
    input  logic [WIDTH-1:0] wdata,

    input  logic [AW-1:0]    raddr,
    output logic [WIDTH-1:0] rdata
);

    logic [WIDTH-1:0] mem [0:DEPTH-1];

    always_ff @(posedge clk) begin
        if (we && (waddr < DEPTH))
            mem[waddr] <= wdata;
    end

    assign rdata = (raddr < DEPTH) ? mem[raddr] : '0;

endmodule
