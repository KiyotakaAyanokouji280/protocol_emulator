// ============================================================================
// input_sync: multi-flop synchronizer for asynchronous inputs.
//
//   * One chain of STAGES flops per bit. STAGES = 2 is the usual choice;
//     use 3 if the MTBF at the target clock is not good enough.
//   * Latency: STAGES clock cycles from async_in to sync_out.
//   * Synchronous reset to RESET_VAL (idle level of the line). This keeps a
//     line that idles high (UART RX) from looking like a start bit while the
//     chain fills after reset.
//   * Each bit is synchronized independently. Do NOT use this for a multi-bit
//     bus whose bits must be seen together (they can arrive on different
//     cycles). All users in this design are independent single-bit pins.
// ============================================================================
module input_sync #(
    parameter integer         WIDTH     = 1,
    parameter integer         STAGES    = 2,             // >= 2
    parameter [WIDTH-1:0]     RESET_VAL = {WIDTH{1'b1}}
)(
    input  logic             clk,
    input  logic             rst,        // active high, synchronous
    input  logic [WIDTH-1:0] async_in,
    output logic [WIDTH-1:0] sync_out
);

    // Flat shift chain: bits [WIDTH-1:0] are the first (metastable) stage,
    // the top WIDTH bits are the output stage.
    logic [STAGES*WIDTH-1:0] chain;

    always_ff @(posedge clk) begin
        if (rst)
            chain <= {STAGES{RESET_VAL}};
        else
            chain <= {chain[(STAGES-1)*WIDTH-1:0], async_in};
    end

    assign sync_out = chain[STAGES*WIDTH-1 -: WIDTH];

    // Elaboration-time parameter check (simulation only)
    `ifndef SYNTHESIS
    initial begin
        if (STAGES < 2) $fatal(1, "input_sync: STAGES must be >= 2");
    end
    `endif

endmodule
