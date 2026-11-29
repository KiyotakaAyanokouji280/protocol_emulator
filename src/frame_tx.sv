// ============================================================================
// frame_tx: builds the response frame and streams it to the UART TX.
//
// Response: SYNC(0x5A) STATUS LEN DATA[LEN] CSUM
//           CSUM makes (STATUS + LEN + sum(DATA) + CSUM) mod 256 == 0
//
// Request side: rsp_valid / rsp_ready handshake. On the accepting edge the
// block latches STATUS, LEN (0..3) and up to three data bytes. rsp_ready is
// high only while the block is idle. Three bytes covers every v1 response
// (STATUS returns three; READ_MEM two; POP_RX, PUSH_TX and NAK one).
//
// Output side: valid/ready byte stream (connects to host_uart_tx). The
// checksum is accumulated as bytes leave, so only one 8-bit adder is needed.
// ============================================================================
module frame_tx #(
    parameter [7:0] SYNC = 8'h5A
)(
    input  logic       clk,
    input  logic       rst,           // active high, synchronous

    input  logic       rsp_valid,
    output logic       rsp_ready,
    input  logic [7:0] rsp_status,
    input  logic [1:0] rsp_len,
    input  logic [7:0] rsp_d0,
    input  logic [7:0] rsp_d1,
    input  logic [7:0] rsp_d2,

    output logic       out_valid,
    output logic [7:0] out_data,
    input  logic       out_ready
);

    // idx: 0 SYNC, 1 STATUS, 2 LEN, 3..2+len DATA, 3+len CSUM
    logic       busy;
    logic [2:0] idx;
    logic [7:0] status_q, d0_q, d1_q, d2_q;
    logic [1:0] len_q;
    logic [7:0] acc;

    wire [2:0] last_idx = 3'd3 + {1'b0, len_q};

    assign rsp_ready = !busy;
    assign out_valid = busy;

    always_comb begin
        if (idx == last_idx)
            out_data = ~acc + 8'd1;            // -acc
        else begin
            case (idx)
                3'd0:    out_data = SYNC;
                3'd1:    out_data = status_q;
                3'd2:    out_data = {6'd0, len_q};
                3'd3:    out_data = d0_q;
                3'd4:    out_data = d1_q;
                default: out_data = d2_q;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            busy     <= 1'b0;
            idx      <= '0;
            status_q <= '0;
            len_q    <= '0;
            d0_q     <= '0;
            d1_q     <= '0;
            d2_q     <= '0;
            acc      <= '0;
        end
        else if (!busy) begin
            if (rsp_valid) begin
                busy     <= 1'b1;
                idx      <= '0;
                acc      <= '0;
                status_q <= rsp_status;
                len_q    <= rsp_len;
                d0_q     <= rsp_d0;
                d1_q     <= rsp_d1;
                d2_q     <= rsp_d2;
            end
        end
        else if (out_ready) begin
            if (idx == last_idx) begin
                busy <= 1'b0;
            end
            else begin
                if (idx != 3'd0)
                    acc <= acc + out_data;
                idx <= idx + 1'b1;
            end
        end
    end

endmodule
