// ============================================================================
// cmd_ctrl: host command controller. Consumes frame_rx events, performs the
// command, and asks frame_tx for exactly one response per accepted frame.
//
// All side effects happen on the end_valid cycle, and only if the checksum is
// good, the length is right, the core state allows it and the arguments are
// in range. The only exception is PUSH_TX, whose bytes are streamed into the
// TX FIFO as tentative writes while the payload arrives, then committed on a
// good end or rolled back on a bad end or abort (fifo TXN = 1).
//
// Commands (architecture.md section 13):
//   0x01 WRITE_MEM    addr, hi, lo    LEN 3   halted only
//   0x02 READ_MEM     addr            LEN 1   halted only (shares the read mux)
//   0x03 PUSH_TX      bytes           LEN any  ACK data = bytes accepted
//   0x04 POP_RX       -               LEN 0   ACK data = byte, NAK 01 if empty
//   0x05 STATUS       -               LEN 0   ACK data = flags, txcnt, rxcnt
//   0x06 WRITE_CONFIG id, value       LEN 2   halted only
//   0x07 RUN          -               LEN 0
//   0x08 HALT         -               LEN 0
//   0x09 CORE_RESET   -               LEN 0   resets core + FIFOs, halts
//
// NAK priority (first match wins):
//   05 bad checksum > 03 unknown cmd > 06 bad length > 02 core running
//   > 04 bad address / config id / value > 01 RX FIFO empty
//
// PUSH_TX accepts the longest PREFIX of the payload that fits. Once one byte
// is refused because the FIFO is full, the rest of the frame is refused too,
// even if the core frees space meanwhile. Otherwise the host could not tell
// which bytes were taken.
//
// If a frame ends while frame_tx is still sending the previous response
// (the host broke stop-and-wait), the new frame is dropped with no side
// effects and no response; the host times out and retries.
//
// STATUS flags byte:
//   bit 0 running, bit 1 RX overflow (sticky, cleared by this read),
//   bit 2 TX FIFO full, bit 3 RX FIFO empty, bit 4 TX FIFO empty,
//   bit 5 RX FIFO full, bits 7:6 zero
// ============================================================================
module cmd_ctrl #(
    parameter integer PROG_DEPTH = 64,
    parameter integer PC_W       = $clog2(PROG_DEPTH),
    parameter integer FIFO_CW    = 4          // FIFO count width (DEPTH_LOG2+1)
)(
    input  logic               clk,
    input  logic               rst,           // pin reset

    // frame_rx events
    input  logic               hdr_valid,
    input  logic [7:0]         hdr_cmd,
    input  logic [7:0]         hdr_len,
    input  logic               pl_valid,
    input  logic [7:0]         pl_data,
    input  logic               end_valid,
    input  logic               csum_ok,
    input  logic               abort,

    // frame_tx request
    output logic               rsp_valid,
    input  logic               rsp_ready,
    output logic [7:0]         rsp_status,
    output logic [1:0]         rsp_len,
    output logic [7:0]         rsp_d0,
    output logic [7:0]         rsp_d1,
    output logic [7:0]         rsp_d2,

    // instruction memory host port (read data comes through the shared mux)
    output logic               mem_we,
    output logic [PC_W-1:0]    mem_addr,
    output logic [15:0]        mem_wdata,
    input  logic [15:0]        mem_rdata,

    // TX FIFO write side (transactional)
    output logic               txf_wr_en,
    output logic [7:0]         txf_wr_data,
    output logic               txf_commit,
    output logic               txf_rollback,
    input  logic               txf_full,
    input  logic               txf_empty,
    input  logic [FIFO_CW-1:0] txf_count,

    // RX FIFO read side
    output logic               rxf_rd_en,
    input  logic [7:0]         rxf_rd_data,
    input  logic               rxf_empty,
    input  logic               rxf_full,
    input  logic [FIFO_CW-1:0] rxf_count,

    // config_regs
    output logic               cfg_wr_en,
    output logic [7:0]         cfg_wr_id,
    output logic [7:0]         cfg_wr_data,
    input  logic               cfg_wr_ok,
    output logic               run_set,
    output logic               run_clr,
    output logic               ovf_clr,
    input  logic               running,
    input  logic               ovf_sticky,

    // core reset request (OR-ed with the pin reset for core, FIFOs, pins)
    output logic               core_reset
);

    // ------------------------------------------------------------------
    localparam [7:0] C_WRITE_MEM = 8'h01, C_READ_MEM  = 8'h02,
                     C_PUSH_TX   = 8'h03, C_POP_RX    = 8'h04,
                     C_STATUS    = 8'h05, C_WRITE_CFG = 8'h06,
                     C_RUN       = 8'h07, C_HALT      = 8'h08,
                     C_CORE_RST  = 8'h09;

    localparam [7:0] ACK = 8'h06, NAK = 8'h15;

    localparam [7:0] E_RX_EMPTY = 8'h01, E_RUNNING = 8'h02,
                     E_UNKNOWN  = 8'h03, E_BAD_ADDR = 8'h04,
                     E_CSUM     = 8'h05, E_BAD_LEN  = 8'h06;

    // ------------------------------------------------------------------
    // Per-frame state
    // ------------------------------------------------------------------
    logic [7:0] cmd_q;
    logic [7:0] len_q;
    logic [1:0] bidx;                 // payload bytes buffered (saturates at 3)
    logic [7:0] b0, b1, b2;           // first three payload bytes
    logic       push_ok;              // PUSH_TX: no byte refused yet
    logic [7:0] accepted;             // PUSH_TX: bytes written

    wire is_push = (cmd_q == C_PUSH_TX);

    // tentative TX FIFO writes while the PUSH_TX payload streams in
    assign txf_wr_data = pl_data;
    assign txf_wr_en   = pl_valid && is_push && push_ok && !txf_full;

    always_ff @(posedge clk) begin
        if (rst) begin
            cmd_q    <= '0;
            len_q    <= '0;
            bidx     <= '0;
            b0       <= '0;
            b1       <= '0;
            b2       <= '0;
            push_ok  <= 1'b0;
            accepted <= '0;
        end
        else if (hdr_valid) begin
            cmd_q    <= hdr_cmd;
            len_q    <= hdr_len;
            bidx     <= '0;
            push_ok  <= 1'b1;
            accepted <= '0;
        end
        else if (pl_valid) begin
            case (bidx)
                2'd0: b0 <= pl_data;
                2'd1: b1 <= pl_data;
                2'd2: b2 <= pl_data;
                default: ;
            endcase
            if (bidx != 2'd3)
                bidx <= bidx + 1'b1;
            if (is_push) begin
                if (txf_wr_en)
                    accepted <= accepted + 1'b1;
                else
                    push_ok  <= 1'b0;
            end
        end
    end

    // ------------------------------------------------------------------
    // End-of-frame decision (combinational, acted on in the end_valid cycle)
    // ------------------------------------------------------------------
    assign mem_addr    = b0[PC_W-1:0];
    assign mem_wdata   = {b1, b2};
    assign cfg_wr_id   = b0;
    assign cfg_wr_data = b1;

    wire addr_ok = (b0 < PROG_DEPTH);
    wire go      = end_valid && rsp_ready;      // frame can be answered

    logic       known;
    logic       len_ok;
    logic       need_halt;
    logic       ok;                // command will be executed (ACK)
    logic [7:0] err;

    always_comb begin
        known     = 1'b1;
        len_ok    = 1'b1;
        need_halt = 1'b0;
        case (cmd_q)
            C_WRITE_MEM: begin len_ok = (len_q == 8'd3); need_halt = 1'b1; end
            C_READ_MEM:  begin len_ok = (len_q == 8'd1); need_halt = 1'b1; end
            C_PUSH_TX:   begin len_ok = 1'b1;                              end
            C_POP_RX,
            C_STATUS,
            C_RUN,
            C_HALT,
            C_CORE_RST:  begin len_ok = (len_q == 8'd0);                   end
            C_WRITE_CFG: begin len_ok = (len_q == 8'd2); need_halt = 1'b1; end
            default:     begin known  = 1'b0;                              end
        endcase

        ok  = 1'b0;
        err = 8'h00;
        if (!csum_ok)                    err = E_CSUM;
        else if (!known)                 err = E_UNKNOWN;
        else if (!len_ok)                err = E_BAD_LEN;
        else if (need_halt && running)   err = E_RUNNING;
        else if ((cmd_q == C_WRITE_MEM || cmd_q == C_READ_MEM) && !addr_ok)
                                         err = E_BAD_ADDR;
        else if (cmd_q == C_WRITE_CFG && !cfg_wr_ok)
                                         err = E_BAD_ADDR;
        else if (cmd_q == C_POP_RX && rxf_empty)
                                         err = E_RX_EMPTY;
        else                             ok  = 1'b1;
    end

    wire exec = go && ok;

    // side effects
    assign mem_we       = exec && (cmd_q == C_WRITE_MEM);
    assign cfg_wr_en    = exec && (cmd_q == C_WRITE_CFG);
    assign rxf_rd_en    = exec && (cmd_q == C_POP_RX);
    assign ovf_clr      = exec && (cmd_q == C_STATUS);
    assign run_set      = exec && (cmd_q == C_RUN);
    assign run_clr      = exec && (cmd_q == C_HALT || cmd_q == C_CORE_RST);
    assign core_reset   = exec && (cmd_q == C_CORE_RST);
    assign txf_commit   = exec && is_push;
    // roll back on bad end, dropped end, or abort
    assign txf_rollback = is_push && ((end_valid && !exec) || abort);

    // response
    wire [7:0] flags = {2'b00, rxf_full, txf_empty, rxf_empty, txf_full,
                        ovf_sticky, running};

    assign rsp_valid = go;

    wire [7:0] mem_hi = mem_rdata[15:8];
    wire [7:0] mem_lo = mem_rdata[7:0];

    always_comb begin
        rsp_status = ok ? ACK : NAK;
        rsp_len    = 2'd0;
        rsp_d0     = err;
        rsp_d1     = 8'h00;
        rsp_d2     = 8'h00;
        if (!ok) begin
            rsp_len = 2'd1;
        end
        else begin
            case (cmd_q)
                C_READ_MEM: begin
                    rsp_len = 2'd2;
                    rsp_d0  = mem_hi;
                    rsp_d1  = mem_lo;
                end
                C_PUSH_TX: begin
                    rsp_len = 2'd1;
                    rsp_d0  = accepted;
                end
                C_POP_RX: begin
                    rsp_len = 2'd1;
                    rsp_d0  = rxf_rd_data;
                end
                C_STATUS: begin
                    rsp_len = 2'd3;
                    rsp_d0  = flags;
                    rsp_d1  = 8'(txf_count);
                    rsp_d2  = 8'(rxf_count);
                end
                default: begin
                    rsp_len = 2'd0;
                    rsp_d0  = 8'h00;
                end
            endcase
        end
    end

endmodule
