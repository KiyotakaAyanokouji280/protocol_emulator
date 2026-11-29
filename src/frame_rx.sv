// ============================================================================
// frame_rx: host frame parser.
//
// Frame: SYNC(0x5A) CMD LEN PAYLOAD[LEN] CSUM
//        valid when (CMD + LEN + sum(PAYLOAD) + CSUM) mod 256 == 0
//
// The parser does not buffer the payload (LEN can be 255). It turns the byte
// stream into events, each a one-cycle pulse in the cycle the byte arrives:
//   hdr_valid   LEN byte received.   hdr_cmd, hdr_len valid this cycle.
//   pl_valid    one payload byte.    pl_data valid this cycle.
//   end_valid   CSUM byte received.  csum_ok valid this cycle.
//   abort       frame abandoned (inter-byte timeout, or UART framing error
//               in the middle of a frame). No end_valid follows.
// The consumer (cmd_ctrl) decides what to do with the payload and only
// commits side effects on end_valid && csum_ok.
//
// Resync rules
//   * In IDLE every byte except SYNC is ignored.
//   * Inside a frame SYNC is ordinary data (payloads may contain 0x5A).
//   * If no byte arrives for TIMEOUT_CYCLES while inside a frame, the frame
//     is aborted. The host waits 50 ms before retrying; the default timeout
//     (2**17 cycles = 2.6 ms at 50 MHz, about 30 byte times) is far shorter,
//     so a half-received frame can never swallow the retry.
//   * A UART framing error inside a frame aborts it (the byte is lost, so
//     the rest of the frame would be misaligned).
//
// Event outputs are combinational from in_valid and the state flops. in_valid
// / in_data come straight from the UART receiver's registers, so this adds
// only a few gate levels and saves 17 output flops.
// ============================================================================
module frame_rx #(
    parameter [7:0]   SYNC           = 8'h5A,
    parameter integer TIMEOUT_CYCLES = 131072
)(
    input  logic       clk,
    input  logic       rst,           // active high, synchronous

    input  logic       in_valid,      // from host_uart_rx
    input  logic [7:0] in_data,
    input  logic       in_err,        // UART framing error pulse

    output logic       hdr_valid,
    output logic [7:0] hdr_cmd,
    output logic [7:0] hdr_len,
    output logic       pl_valid,
    output logic [7:0] pl_data,
    output logic       end_valid,
    output logic       csum_ok,
    output logic       abort,
    output logic       busy           // inside a frame (debug / status)
);

    localparam integer TO_W = $clog2(TIMEOUT_CYCLES + 1);

    localparam [2:0] S_IDLE = 3'd0,
                     S_CMD  = 3'd1,
                     S_LEN  = 3'd2,
                     S_PL   = 3'd3,
                     S_CSUM = 3'd4;

    logic [2:0]      state;
    logic [7:0]      cmd_q;
    logic [7:0]      remaining;       // payload bytes still expected
    logic [7:0]      sum;             // CMD + LEN + payload so far
    logic [TO_W-1:0] idle_cnt;

    wire timeout = (state != S_IDLE) && (idle_cnt == TO_W'(TIMEOUT_CYCLES - 1))
                   && !in_valid;
    wire err_abort = (state != S_IDLE) && in_err;

    assign busy      = (state != S_IDLE);
    assign abort     = timeout || err_abort;

    assign hdr_valid = in_valid && (state == S_LEN);
    assign hdr_cmd   = cmd_q;
    assign hdr_len   = in_data;
    assign pl_valid  = in_valid && (state == S_PL);
    assign pl_data   = in_data;
    assign end_valid = in_valid && (state == S_CSUM);
    assign csum_ok   = ((sum + in_data) == 8'h00);

    always_ff @(posedge clk) begin
        if (rst) begin
            state     <= S_IDLE;
            cmd_q     <= '0;
            remaining <= '0;
            sum       <= '0;
            idle_cnt  <= '0;
        end
        else if (abort) begin
            state    <= S_IDLE;
            idle_cnt <= '0;
        end
        else begin
            // inter-byte timer: counts only inside a frame
            if (in_valid || state == S_IDLE)
                idle_cnt <= '0;
            else
                idle_cnt <= idle_cnt + 1'b1;

            if (in_valid) begin
                case (state)
                    S_IDLE: begin
                        if (in_data == SYNC)
                            state <= S_CMD;
                    end
                    S_CMD: begin
                        cmd_q <= in_data;
                        sum   <= in_data;
                        state <= S_LEN;
                    end
                    S_LEN: begin
                        remaining <= in_data;
                        sum       <= sum + in_data;
                        state     <= (in_data == 8'd0) ? S_CSUM : S_PL;
                    end
                    S_PL: begin
                        remaining <= remaining - 1'b1;
                        sum       <= sum + in_data;
                        if (remaining == 8'd1)
                            state <= S_CSUM;
                    end
                    S_CSUM: begin
                        state <= S_IDLE;
                    end
                    default: state <= S_IDLE;
                endcase
            end
        end
    end

endmodule
