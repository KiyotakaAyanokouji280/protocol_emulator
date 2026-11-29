// ============================================================================
// delay_counter: timing for DELAY n and DELAY r.
//
// Contract with the core:
//   * The core holds en high in every execute cycle of a DELAY instruction
//     and keeps n stable for the whole instruction.
//   * done is high in the LAST cycle of the delay. The core advances the PC
//     in that cycle.
//   * The instruction takes max(n, 2) cycles in total:
//       cycle 1      : load cnt = n - 2 (0 if n < 2)
//       cycles 2..   : count down
//       cycle with cnt == 0 (after the load): done
//   * Back-to-back DELAYs work without any "same instruction" detection:
//     done clears active, so the next cycle with en high starts a new load.
//   * If en drops before done (core halted, core reset) the count is
//     abandoned. The next DELAY starts from scratch.
//
// Why minimum 2: cycle 1 is used to load the counter, so the earliest the
// counter can say "done" is cycle 2. A 1-cycle DELAY would need a bypass
// comparator on n for no real benefit (use NOP for a 1-cycle pause).
//
// Power: the counter only toggles while a DELAY is executing.
// ============================================================================
module delay_counter #(
    parameter integer W = 12
)(
    input  logic         clk,
    input  logic         rst,         // active high, synchronous
    input  logic         en,
    input  logic [W-1:0] n,
    output logic         done
);

    logic         active;
    logic [W-1:0] cnt;

    wire [W-1:0] load_val = (n < W'(2)) ? '0 : (n - W'(2));

    assign done = en && active && (cnt == '0);

    always_ff @(posedge clk) begin
        if (rst || !en) begin
            active <= 1'b0;
            cnt    <= '0;
        end
        else if (!active) begin
            active <= 1'b1;
            cnt    <= load_val;
        end
        else if (cnt == '0) begin
            active <= 1'b0;               // done this cycle
        end
        else begin
            cnt <= cnt - 1'b1;
        end
    end

endmodule
