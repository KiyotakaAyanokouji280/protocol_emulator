// Test harness for bb_core: the core plus a real imem (with a load port for
// the test), a TX FIFO the test pushes into, an RX FIFO the test pops, and a
// flat 32-bit pin vector the test drives (pin_rd_val = pins_in[pin_rd_idx]).
// Pin writes are observed directly on the core's pin_wr_* outputs.
module tb_core #(
    parameter integer PROG_DEPTH = 64,
    parameter integer NUM_REGS   = 16,
    parameter integer FIFO_LOG2  = 3,
    parameter integer PC_W       = $clog2(PROG_DEPTH)
)(
    input  logic        clk,
    input  logic        rst,
    input  logic        run,
    input  logic [PC_W-1:0] start_addr,
    input  logic        push_block,

    input  logic        prog_we,
    input  logic [PC_W-1:0] prog_addr,
    input  logic [15:0] prog_data,

    input  logic        tx_push,
    input  logic [7:0]  tx_data,
    output logic        tx_full,
    input  logic        rx_pop,
    output logic [7:0]  rx_data,
    output logic        rx_empty,

    input  logic [31:0] pins_in,

    output logic [PC_W-1:0] pc,
    output logic [15:0] ir,
    output logic        executing,
    output logic        stalled,
    output logic        pin_wr_en,
    output logic [4:0]  pin_wr_idx,
    output logic        pin_wr_val,
    output logic        txf_rd_en,
    output logic        rxf_wr_en,
    output logic [7:0]  rxf_wr_data,
    output logic        ovf_pulse,
    output logic [NUM_REGS*8-1:0] regs_flat,
    output logic [7:0]  osr_q,
    output logic [7:0]  isr_q
);
    logic [PC_W-1:0] imem_raddr;
    logic [15:0]     imem_rdata;
    logic [7:0]      txf_rd_data;
    logic            txf_empty, rxf_full;
    logic [4:0]      pin_rd_idx;
    logic            u0, u1, u2, u3;
    logic [FIFO_LOG2:0] c0, c1;

    bb_core #(.PROG_DEPTH(PROG_DEPTH), .NUM_REGS(NUM_REGS)) u_core (
        .clk, .rst, .run, .start_addr, .push_block,
        .imem_raddr, .imem_rdata,
        .txf_rd_en, .txf_rd_data, .txf_empty,
        .rxf_wr_en, .rxf_wr_data, .rxf_full, .ovf_pulse,
        .pin_wr_en, .pin_wr_idx, .pin_wr_val, .pin_rd_idx,
        .pin_rd_val(pins_in[pin_rd_idx]),
        .pc, .ir, .executing, .stalled, .regs_flat, .osr_q, .isr_q
    );

    imem #(.DEPTH(PROG_DEPTH), .WIDTH(16)) u_mem (
        .clk, .we(prog_we), .waddr(prog_addr), .wdata(prog_data),
        .raddr(imem_raddr), .rdata(imem_rdata)
    );

    fifo #(.DEPTH_LOG2(FIFO_LOG2), .WIDTH(8), .TXN(0)) u_txf (
        .clk, .rst, .clear(1'b0),
        .wr_en(tx_push), .wr_data(tx_data), .wr_commit(1'b0), .wr_rollback(1'b0),
        .full(tx_full), .overflow(u0),
        .rd_en(txf_rd_en), .rd_data(txf_rd_data), .empty(txf_empty), .underflow(u1),
        .count(c0)
    );

    fifo #(.DEPTH_LOG2(FIFO_LOG2), .WIDTH(8), .TXN(0)) u_rxf (
        .clk, .rst, .clear(1'b0),
        .wr_en(rxf_wr_en), .wr_data(rxf_wr_data), .wr_commit(1'b0), .wr_rollback(1'b0),
        .full(rxf_full), .overflow(u2),
        .rd_en(rx_pop), .rd_data(rx_data), .empty(rx_empty), .underflow(u3),
        .count(c1)
    );
endmodule
