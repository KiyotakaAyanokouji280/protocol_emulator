// ============================================================================
// host_uart_rx: UART receiver for the host link. 8 data bits, no parity,
// 1 stop bit, LSB first.
//
//   * rx must already be synchronized (input_sync) and idles high.
//   * A low level in IDLE starts a frame. The start bit is re-checked at its
//     centre (HALF cycles later); a pulse shorter than half a bit is a glitch
//     and is ignored.
//   * Data bits are sampled every CLKS_PER_BIT cycles after the start-bit
//     centre, i.e. at the centre of each bit.
//   * The stop bit is sampled at its centre and the receiver returns to IDLE
//     right away (half a bit early). That leaves half a bit of margin for a
//     host whose baud rate is slightly faster than ours.
//   * data_valid pulses for one cycle with data_out when the stop bit is 1.
//     data_out holds its value until the next good byte.
//   * frame_err pulses for one cycle when the stop bit is 0 (bad baud, noise
//     or a break). The byte is discarded, and the receiver then waits for
//     the line to go high before it looks for a new start bit. Without this,
//     a long break is decoded as a string of all-zero frames, and the frame
//     in progress when the break ends gives a garbage byte with a valid
//     stop bit. With it, a break of any length gives exactly one frame_err.
//
// Area: one CNT_W-bit counter (9 bits at 434), 3-bit bit index, 8-bit shift
// register, 8-bit output register, 2-bit state, 1 wait-for-idle flag. No oversampling (16x) is
// used: centre sampling with a synchronized input is enough for a short
// USB-UART cable and costs a quarter of the counter toggles.
// ============================================================================
module host_uart_rx #(
    parameter integer CLK_HZ       = 50_000_000,
    parameter integer BAUD         = 115_200,
    parameter integer CLKS_PER_BIT = (CLK_HZ + BAUD/2) / BAUD   // 434
)(
    input  logic       clk,
    input  logic       rst,                   // active high, synchronous
    input  logic       rx,                    // synchronized, idle high
    output logic [7:0] data_out,
    output logic       data_valid,
    output logic       frame_err
);

    localparam integer HALF  = CLKS_PER_BIT / 2;
    localparam integer CNT_W = $clog2(CLKS_PER_BIT);

    localparam [1:0] S_IDLE  = 2'd0,
                     S_START = 2'd1,
                     S_DATA  = 2'd2,
                     S_STOP  = 2'd3;

    logic [1:0]       state;
    logic [CNT_W-1:0] cnt;
    logic [2:0]       bit_idx;
    logic [7:0]       shreg;
    logic             wait_high;            // after frame_err: wait for rx = 1

    wire half_tick = (cnt == CNT_W'(HALF - 1));
    wire bit_tick  = (cnt == CNT_W'(CLKS_PER_BIT - 1));

    always_ff @(posedge clk) begin
        if (rst) begin
            state      <= S_IDLE;
            cnt        <= '0;
            bit_idx    <= '0;
            shreg      <= '0;
            wait_high  <= 1'b0;
            data_out   <= '0;
            data_valid <= 1'b0;
            frame_err  <= 1'b0;
        end
        else begin
            data_valid <= 1'b0;                 // pulses last one cycle
            frame_err  <= 1'b0;

            case (state)
                S_IDLE: begin
                    cnt <= '0;
                    if (rx)
                        wait_high <= 1'b0;
                    else if (!wait_high)
                        state <= S_START;
                end

                S_START: begin
                    if (half_tick) begin
                        cnt     <= '0;
                        bit_idx <= '0;
                        state   <= rx ? S_IDLE : S_DATA;   // glitch -> IDLE
                    end
                    else
                        cnt <= cnt + 1'b1;
                end

                S_DATA: begin
                    if (bit_tick) begin
                        cnt   <= '0;
                        shreg <= {rx, shreg[7:1]};         // LSB arrives first
                        if (bit_idx == 3'd7)
                            state <= S_STOP;
                        bit_idx <= bit_idx + 1'b1;
                    end
                    else
                        cnt <= cnt + 1'b1;
                end

                S_STOP: begin
                    if (bit_tick) begin
                        cnt   <= '0;
                        state <= S_IDLE;
                        if (rx) begin
                            data_out   <= shreg;
                            data_valid <= 1'b1;
                        end
                        else begin
                            frame_err  <= 1'b1;
                            wait_high  <= 1'b1;
                        end
                    end
                    else
                        cnt <= cnt + 1'b1;
                end

                default: state <= S_IDLE;
            endcase
        end
    end

endmodule
