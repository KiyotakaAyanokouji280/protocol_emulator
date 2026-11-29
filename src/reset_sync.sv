// ============================================================================
// reset_sync: turns the external rst_n pin into the internal reset.
//
//   * Assertion is asynchronous: rst goes high as soon as rst_n_async goes
//     low, even if the clock is stopped.
//   * Release is synchronous: rst goes low STAGES clock edges after
//     rst_n_async goes high, and always on a clock edge. Every other flop in
//     the design uses a synchronous reset driven from this output, so all of
//     them leave reset on the same edge and none sees a release that violates
//     recovery/removal timing.
//   * These STAGES flops are the only asynchronous-reset flops in the design.
// ============================================================================
module reset_sync #(
    parameter integer STAGES = 2                 // >= 2
)(
    input  logic clk,
    input  logic rst_n_async,                    // from the rst_n pin
    output logic rst                             // active high, to the design
);

    logic [STAGES-1:0] q;

    always_ff @(posedge clk or negedge rst_n_async) begin
        if (!rst_n_async)
            q <= '0;
        else
            q <= {q[STAGES-2:0], 1'b1};
    end

    assign rst = ~q[STAGES-1];

    `ifndef SYNTHESIS
    initial begin
        if (STAGES < 2) $fatal(1, "reset_sync: STAGES must be >= 2");
    end
    `endif

endmodule
