// ============================================================================
// gpr_file: general-purpose registers r0..r(NUM_REGS-1).
//
//   * One address, one combinational read port, one write port. No
//     instruction reads one register and writes a different one in the same
//     cycle (DEC r reads r and writes r), so a single address is enough. That
//     halves the address decoding compared with a 1R1W file.
//   * Write: we on a rising edge stores wdata in regs[addr]. rdata shows the
//     old value until the edge (read-before-write), which is what DEC needs.
//   * Registers at or above NUM_REGS read as 0 and ignore writes, so the
//     register count can be cut (e.g. to 4 or 8) to save area without
//     changing the instruction encoding.
//   * Reset: all registers 0.
//   * regs_flat exposes every register for testbenches and debug only.
//
// Area: NUM_REGS*WIDTH flops (128 at 16x8) plus a NUM_REGS:1 read mux.
// ============================================================================
module gpr_file #(
    parameter integer NUM_REGS = 16,
    parameter integer WIDTH    = 8,
    parameter integer AW       = 4             // register field width
)(
    input  logic                      clk,
    input  logic                      rst,      // active high, synchronous
    input  logic [AW-1:0]             addr,
    input  logic                      we,
    input  logic [WIDTH-1:0]          wdata,
    output logic [WIDTH-1:0]          rdata,
    output logic [NUM_REGS*WIDTH-1:0] regs_flat
);

    logic [WIDTH-1:0] regs [0:NUM_REGS-1];

    integer i;
    always_ff @(posedge clk) begin
        if (rst) begin
            for (i = 0; i < NUM_REGS; i = i + 1)
                regs[i] <= '0;
        end
        else if (we && (addr < NUM_REGS)) begin
            regs[addr] <= wdata;
        end
    end

    assign rdata = (addr < NUM_REGS) ? regs[addr] : '0;

    genvar g;
    generate
        for (g = 0; g < NUM_REGS; g = g + 1) begin : g_flat
            assign regs_flat[g*WIDTH +: WIDTH] = regs[g];
        end
    endgenerate

    `ifndef SYNTHESIS
    initial begin
        if (NUM_REGS > (1 << AW)) $fatal(1, "gpr_file: NUM_REGS > 2**AW");
    end
    `endif

endmodule
