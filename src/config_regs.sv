// ============================================================================
// config_regs: host-visible configuration and status state.
//
// Config registers (written by WRITE_CONFIG through the command controller):
//   ID 0x00  od_mask     one bit per bidirectional pin, 1 = open-drain
//   ID 0x01  start_addr  first instruction after CORE_RESET (< PROG_DEPTH)
//   ID 0x02  ctrl        bit 0 = push_block: PUSH stalls the core when the
//                        RX FIFO is full (default 0 = drop + overflow flag)
//   ID 0x03  out_idle    idle level of each output-only pin, bit i = pin
//                        index N_BIDIR+i (uo_out[i+1]). The pins take this
//                        level on every reset (pin reset, CORE_RESET) and
//                        also one cycle after the register is written, so
//                        an idle-high line (UART TX, active-low CS) goes high
//                        as soon as the host configures it, before RUN.
//                        Bits at or above N_OUT are ignored.
//
// wr_ok is combinational: it says whether (wr_id, wr_data) is a legal write.
// The command controller uses it to choose ACK or NAK, and the register is
// written only if wr_en && wr_ok. The ID map therefore lives in one place.
//
// Status state:
//   running     set by run_set (RUN), cleared by run_clr (HALT, CORE_RESET)
//   ovf_sticky  set by ovf_set (core dropped a PUSH), cleared by ovf_clr
//               (STATUS read). If both happen in one cycle, set wins, so an
//               overflow is never lost between two STATUS reads.
//
// Reset: only the pin reset clears this block. CORE_RESET keeps the config
// (that is the point of having two resets).
// ============================================================================
module config_regs #(
    parameter integer         N_BIDIR        = 8,
    parameter integer         N_OUT          = 7,
    parameter integer         PROG_DEPTH     = 64,
    parameter integer         PC_W           = $clog2(PROG_DEPTH),
    parameter [N_OUT-1:0]     OUT_IDLE_RESET = {N_OUT{1'b0}}  // level before the host writes 0x03
)(
    input  logic                clk,
    input  logic                rst,          // pin reset only

    input  logic                wr_en,
    input  logic [7:0]          wr_id,
    input  logic [7:0]          wr_data,
    output logic                wr_ok,

    input  logic                run_set,
    input  logic                run_clr,      // wins over run_set
    input  logic                ovf_set,
    input  logic                ovf_clr,

    output logic [N_BIDIR-1:0]  od_mask,
    output logic [PC_W-1:0]     start_addr,
    output logic                push_block,
    output logic [N_OUT-1:0]    out_idle,
    output logic                out_idle_apply, // 1-cycle pulse after a 0x03 write
    output logic                running,
    output logic                ovf_sticky
);

    localparam [7:0] ID_OD_MASK = 8'h00,
                     ID_START   = 8'h01,
                     ID_CTRL    = 8'h02,
                     ID_OUT_IDLE = 8'h03;

    always_comb begin
        case (wr_id)
            ID_OD_MASK: wr_ok = 1'b1;
            ID_START:   wr_ok = (wr_data < PROG_DEPTH);
            ID_CTRL:    wr_ok = 1'b1;
            ID_OUT_IDLE: wr_ok = 1'b1;
            default:    wr_ok = 1'b0;
        endcase
    end

    wire do_wr = wr_en && wr_ok;

    always_ff @(posedge clk) begin
        if (rst) begin
            od_mask    <= '0;
            start_addr <= '0;
            push_block <= 1'b0;
            out_idle   <= OUT_IDLE_RESET;
            out_idle_apply <= 1'b0;
            running    <= 1'b0;
            ovf_sticky <= 1'b0;
        end
        else begin
            if (do_wr && wr_id == ID_OD_MASK) od_mask    <= wr_data[N_BIDIR-1:0];
            if (do_wr && wr_id == ID_START)   start_addr <= wr_data[PC_W-1:0];
            if (do_wr && wr_id == ID_CTRL)    push_block <= wr_data[0];
            if (do_wr && wr_id == ID_OUT_IDLE) out_idle  <= wr_data[N_OUT-1:0];
            out_idle_apply <= do_wr && (wr_id == ID_OUT_IDLE);

            if (run_clr)      running <= 1'b0;
            else if (run_set) running <= 1'b1;

            if (ovf_set)      ovf_sticky <= 1'b1;
            else if (ovf_clr) ovf_sticky <= 1'b0;
        end
    end

endmodule
