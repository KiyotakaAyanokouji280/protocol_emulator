// Test harness for cmd_ctrl. Wires the controller to the real imem, TX FIFO
// (transactional), RX FIFO and config_regs, exactly as the top level will.
// The core side of every block is exposed as plain ports so the cocotb test
// can act as the core.
module tb_cmd_ctrl #(
    parameter integer PROG_DEPTH = 64,
    parameter integer FIFO_LOG2  = 3,
    parameter integer PC_W       = $clog2(PROG_DEPTH)
)(
    input  logic        clk,
    input  logic        rst,

    // frame_rx events (driven by the test)
    input  logic        hdr_valid,
    input  logic [7:0]  hdr_cmd,
    input  logic [7:0]  hdr_len,
    input  logic        pl_valid,
    input  logic [7:0]  pl_data,
    input  logic        end_valid,
    input  logic        csum_ok,
    input  logic        abort,

    // frame_tx request (captured by the test)
    output logic        rsp_valid,
    input  logic        rsp_ready,
    output logic [7:0]  rsp_status,
    output logic [1:0]  rsp_len,
    output logic [7:0]  rsp_d0,
    output logic [7:0]  rsp_d1,
    output logic [7:0]  rsp_d2,

    // core side (driven by the test)
    input  logic        core_tx_pop,
    output logic [7:0]  core_tx_data,
    output logic        core_tx_empty,
    input  logic        core_rx_push,
    input  logic [7:0]  core_rx_data,
    output logic        core_rx_full,
    input  logic        core_ovf,
    input  logic [PC_W-1:0] core_raddr,
    output logic [15:0] core_rdata,

    // observation
    output logic        running,
    output logic [7:0]  od_mask,
    output logic [PC_W-1:0] start_addr,
    output logic        push_block,
    output logic        ovf_sticky,
    output logic [6:0]  out_idle,
    output logic        out_idle_apply,
    output logic        core_reset
);
    localparam integer CW = FIFO_LOG2 + 1;

    logic            mem_we;
    logic [PC_W-1:0] mem_addr;
    logic [15:0]     mem_wdata, mem_rdata;
    logic            txf_wr_en, txf_commit, txf_rollback, txf_full, txf_empty;
    logic [7:0]      txf_wr_data;
    logic [CW-1:0]   txf_count, rxf_count;
    logic            rxf_rd_en, rxf_empty, rxf_full;
    logic [7:0]      rxf_rd_data;
    logic            cfg_wr_en, cfg_wr_ok, run_set, run_clr, ovf_clr;
    logic [7:0]      cfg_wr_id, cfg_wr_data;

    cmd_ctrl #(.PROG_DEPTH(PROG_DEPTH), .FIFO_CW(CW)) u_cmd (
        .clk, .rst,
        .hdr_valid, .hdr_cmd, .hdr_len, .pl_valid, .pl_data, .end_valid, .csum_ok, .abort,
        .rsp_valid, .rsp_ready, .rsp_status, .rsp_len, .rsp_d0, .rsp_d1, .rsp_d2,
        .mem_we, .mem_addr, .mem_wdata, .mem_rdata,
        .txf_wr_en, .txf_wr_data, .txf_commit, .txf_rollback, .txf_full, .txf_empty, .txf_count,
        .rxf_rd_en, .rxf_rd_data, .rxf_empty, .rxf_full, .rxf_count,
        .cfg_wr_en, .cfg_wr_id, .cfg_wr_data, .cfg_wr_ok,
        .run_set, .run_clr, .ovf_clr, .running, .ovf_sticky,
        .core_reset
    );

    // shared read port: core when running, host otherwise
    wire [PC_W-1:0] raddr = running ? core_raddr : mem_addr;
    imem #(.DEPTH(PROG_DEPTH), .WIDTH(16)) u_mem (
        .clk, .we(mem_we), .waddr(mem_addr), .wdata(mem_wdata),
        .raddr(raddr), .rdata(mem_rdata)
    );
    assign core_rdata = mem_rdata;

    logic unused_ovf_tx, unused_udf_tx, unused_ovf_rx, unused_udf_rx;

    fifo #(.DEPTH_LOG2(FIFO_LOG2), .WIDTH(8), .TXN(1)) u_txf (
        .clk, .rst, .clear(core_reset),
        .wr_en(txf_wr_en), .wr_data(txf_wr_data), .wr_commit(txf_commit),
        .wr_rollback(txf_rollback), .full(txf_full), .overflow(unused_ovf_tx),
        .rd_en(core_tx_pop), .rd_data(core_tx_data), .empty(txf_empty),
        .underflow(unused_udf_tx), .count(txf_count)
    );
    assign core_tx_empty = txf_empty;

    fifo #(.DEPTH_LOG2(FIFO_LOG2), .WIDTH(8), .TXN(0)) u_rxf (
        .clk, .rst, .clear(core_reset),
        .wr_en(core_rx_push), .wr_data(core_rx_data), .wr_commit(1'b0),
        .wr_rollback(1'b0), .full(rxf_full), .overflow(unused_ovf_rx),
        .rd_en(rxf_rd_en), .rd_data(rxf_rd_data), .empty(rxf_empty),
        .underflow(unused_udf_rx), .count(rxf_count)
    );
    assign core_rx_full = rxf_full;

    logic [7:0] od_full;
    config_regs #(.N_BIDIR(8), .N_OUT(7), .PROG_DEPTH(PROG_DEPTH)) u_cfg (
        .clk, .rst,
        .wr_en(cfg_wr_en), .wr_id(cfg_wr_id), .wr_data(cfg_wr_data), .wr_ok(cfg_wr_ok),
        .run_set, .run_clr, .ovf_set(core_ovf), .ovf_clr,
        .od_mask(od_full), .start_addr, .push_block, .out_idle, .out_idle_apply,
        .running, .ovf_sticky
    );
    assign od_mask = od_full;
endmodule
