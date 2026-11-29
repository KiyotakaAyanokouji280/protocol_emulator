// ============================================================================
// host_uart_tx: UART transmitter for the host link. 8N1, LSB first.
//
// Interface: valid/ready byte stream.
//   * A byte is accepted on a rising edge where in_valid && in_ready.
//   * in_ready is high only when the transmitter is idle.
//   * The start bit begins on the accepting edge. Each bit lasts exactly
//     CLKS_PER_BIT cycles. in_ready goes high again exactly at the end of
//     the stop bit, so back-to-back bytes have no idle gap.
//
// Implementation: one 10-bit frame register {stop, data[7:0], start} that
// shifts right once per bit; tx is its bit 0. tx therefore comes straight
// from a flop (no glitches on the pad) and reset leaves it at 1 (idle).
// This uses the same 14 flops as a state machine + bit index + data register
// but has less next-state logic.
// ============================================================================
module host_uart_tx #(
    parameter integer CLK_HZ       = 50_000_000,
    parameter integer BAUD         = 115_200,
    parameter integer CLKS_PER_BIT = (CLK_HZ + BAUD/2) / BAUD   // 434
)(
    input  logic       clk,
    input  logic       rst,                   // active high, synchronous
    input  logic       in_valid,
    input  logic [7:0] in_data,
    output logic       in_ready,
    output logic       tx                     // idle high
);

    localparam integer CNT_W = $clog2(CLKS_PER_BIT);

    logic [9:0]       frame;                  // frame[0] is on the wire
    logic [3:0]       bits_left;              // 0 = idle
    logic [CNT_W-1:0] cnt;

    wire bit_end   = (cnt == CNT_W'(CLKS_PER_BIT - 1));
    // Ready while idle, and also in the last cycle of the stop bit so the
    // next start bit follows the stop bit with no gap.
    assign in_ready = (bits_left == 4'd0) || (bits_left == 4'd1 && bit_end);
    assign tx       = frame[0];

    always_ff @(posedge clk) begin
        if (rst) begin
            frame     <= '1;
            bits_left <= 4'd0;
            cnt       <= '0;
        end
        else if (in_ready && in_valid) begin
            frame     <= {1'b1, in_data, 1'b0};
            bits_left <= 4'd10;
            cnt       <= '0;
        end
        else if (bits_left == 4'd0) begin
            cnt <= '0;
        end
        else if (bit_end) begin
            cnt       <= '0;
            frame     <= {1'b1, frame[9:1]};
            bits_left <= bits_left - 4'd1;
        end
        else begin
            cnt <= cnt + 1'b1;
        end
    end

endmodule
