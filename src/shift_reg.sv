// ============================================================================
// shift_reg: left-shifting register used for both the OSR and the ISR.
//
//   OSR (output shift register):  load <- PULL, shift <- OUT, sin = 0,
//                                 msb is the bit sent on the pin.
//   ISR (input shift register):   shift <- IN, sin = sampled pin,
//                                 q is the byte sent by PUSH, clear <- PUSH.
//
// Both registers shift MSB-first (ISA decision), so one module covers both.
// Priority: clear > load > shift. Reset value is 0.
// ============================================================================
module shift_reg #(
    parameter integer W = 8
)(
    input  logic         clk,
    input  logic         rst,          // active high, synchronous
    input  logic         clear,
    input  logic         load,
    input  logic [W-1:0] load_data,
    input  logic         shift,
    input  logic         sin,          // bit shifted in at the bottom
    output logic [W-1:0] q,
    output logic         msb
);

    always_ff @(posedge clk) begin
        if (rst || clear)
            q <= '0;
        else if (load)
            q <= load_data;
        else if (shift)
            q <= {q[W-2:0], sin};
    end

    assign msb = q[W-1];

endmodule
