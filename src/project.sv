// ============================================================================
// tt_um_kiyotakaayanokouji280_protocol_emulator: Tiny Tapeout top level of the BitBang protocol emulator.
//
// Pin map (architecture.md section 2)
//   ui_in[1]     host UART RX   (Tiny Tapeout's suggested "ui_in[1] RX / uo_out[0] TX"
//   uo_out[0]    host UART TX    pair, so the demo board's RP2350 can bridge USB)
//   ui_in[0]     emulator input in1      -> pin index 15
//   ui_in[7:2]   emulator inputs in2..in7 -> pin indexes 16..21
//   uo_out[7:1]  emulator outputs       -> pin indexes  8..14 (out1..out7)
//   uio[7:0]     emulator bidirectional -> pin indexes  0..7  (uio0..uio7)
//   ena          ignored (always 1 when the design is selected)
//
// Block diagram
//
//   ui_in[1] -> input_sync -> host_uart_rx -> frame_rx -> cmd_ctrl -> frame_tx
//                                                           |  |  |      |
//                                    config_regs <----------+  |  |  host_uart_tx -> uo_out[0]
//                                         |                    |  |
//                    imem <---- write ----+--------------------+  |
//                     | read (core when running, host when halted)
//                     v                                           |
//   TX FIFO (txn) --> bb_core --> RX FIFO ------------------------+
//                       |  ^
//                    pin_io <-- input_sync <-- ui_in[7:2], ui_in[0], uio_in
//                       |
//                       +--> uo_out[7:1], uio_out, uio_oe
//
// Resets
//   rst_pin  = reset_sync(rst_n). Clears everything.
//   core_rst = rst_pin | registered CORE_RESET pulse. Clears the core, both
//              FIFOs and the pins. Keeps memory and config.
//   The CORE_RESET pulse is registered once so the reset net of ~300 flops is
//   driven from a flop, not from the command decoder.
// ============================================================================
module tt_um_kiyotakaayanokouji280_protocol_emulator #(
    parameter integer CLK_HZ         = 50_000_000,
    parameter integer BAUD           = 115_200,
    parameter integer CLKS_PER_BIT   = (CLK_HZ + BAUD/2) / BAUD,  // 434
    parameter integer TIMEOUT_CYCLES = 131072,                    // ~2.6 ms
    parameter integer PROG_DEPTH     = 64,
    parameter integer NUM_REGS       = 16,
    parameter integer FIFO_LOG2      = 3
)(
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

    localparam integer PC_W    = $clog2(PROG_DEPTH);
    localparam integer CW      = FIFO_LOG2 + 1;
    localparam integer N_BIDIR = 8;
    localparam integer N_OUT   = 7;
    localparam integer N_IN    = 7;

    // ------------------------------------------------------------------
    // Reset
    // ------------------------------------------------------------------
    logic rst_pin;
    logic core_reset_req;          // pulse from cmd_ctrl
    logic core_reset_q;
    logic core_rst;

    reset_sync #(.STAGES(2)) u_rst (
        .clk(clk), .rst_n_async(rst_n), .rst(rst_pin)
    );

    always_ff @(posedge clk) begin
        if (rst_pin) core_reset_q <= 1'b0;
        else         core_reset_q <= core_reset_req;
    end

    assign core_rst = rst_pin | core_reset_q;

    // ------------------------------------------------------------------
    // Input synchronizers
    // ------------------------------------------------------------------
    logic             host_rx;
    logic [N_IN-1:0]  emu_in;
    logic [N_BIDIR-1:0] bidir_in;

    input_sync #(.WIDTH(1), .STAGES(2), .RESET_VAL(1'b1)) u_sync_host (
        .clk(clk), .rst(rst_pin), .async_in(ui_in[1]), .sync_out(host_rx)
    );
    input_sync #(.WIDTH(N_IN), .STAGES(2), .RESET_VAL({N_IN{1'b1}})) u_sync_in (
        .clk(clk), .rst(rst_pin), .async_in({ui_in[7:2], ui_in[0]}), .sync_out(emu_in)
    );
    input_sync #(.WIDTH(N_BIDIR), .STAGES(2), .RESET_VAL({N_BIDIR{1'b1}})) u_sync_uio (
        .clk(clk), .rst(rst_pin), .async_in(uio_in), .sync_out(bidir_in)
    );

    // ------------------------------------------------------------------
    // Host link
    // ------------------------------------------------------------------
    logic [7:0] rx_byte;
    logic       rx_valid, rx_err;

    host_uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_hrx (
        .clk(clk), .rst(rst_pin), .rx(host_rx),
        .data_out(rx_byte), .data_valid(rx_valid), .frame_err(rx_err)
    );

    logic       hdr_valid, pl_valid, end_valid, csum_ok, abort, parser_busy;
    logic [7:0] hdr_cmd, hdr_len, pl_data;

    frame_rx #(.TIMEOUT_CYCLES(TIMEOUT_CYCLES)) u_frx (
        .clk(clk), .rst(rst_pin),
        .in_valid(rx_valid), .in_data(rx_byte), .in_err(rx_err),
        .hdr_valid(hdr_valid), .hdr_cmd(hdr_cmd), .hdr_len(hdr_len),
        .pl_valid(pl_valid), .pl_data(pl_data),
        .end_valid(end_valid), .csum_ok(csum_ok), .abort(abort), .busy(parser_busy)
    );

    logic       rsp_valid, rsp_ready;
    logic [7:0] rsp_status, rsp_d0, rsp_d1, rsp_d2;
    logic [1:0] rsp_len;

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
    logic            running, ovf_sticky, push_block, ovf_pulse;
    logic [N_BIDIR-1:0] od_mask;
    logic [N_OUT-1:0]   out_idle;
    logic               out_idle_apply;
    logic [PC_W-1:0]    start_addr;

    cmd_ctrl #(.PROG_DEPTH(PROG_DEPTH), .FIFO_CW(CW)) u_cmd (
        .clk(clk), .rst(rst_pin),
        .hdr_valid(hdr_valid), .hdr_cmd(hdr_cmd), .hdr_len(hdr_len),
        .pl_valid(pl_valid), .pl_data(pl_data),
        .end_valid(end_valid), .csum_ok(csum_ok), .abort(abort),
        .rsp_valid(rsp_valid), .rsp_ready(rsp_ready), .rsp_status(rsp_status),
        .rsp_len(rsp_len), .rsp_d0(rsp_d0), .rsp_d1(rsp_d1), .rsp_d2(rsp_d2),
        .mem_we(mem_we), .mem_addr(mem_addr), .mem_wdata(mem_wdata), .mem_rdata(mem_rdata),
        .txf_wr_en(txf_wr_en), .txf_wr_data(txf_wr_data), .txf_commit(txf_commit),
        .txf_rollback(txf_rollback), .txf_full(txf_full), .txf_empty(txf_empty),
        .txf_count(txf_count),
        .rxf_rd_en(rxf_rd_en), .rxf_rd_data(rxf_rd_data), .rxf_empty(rxf_empty),
        .rxf_full(rxf_full), .rxf_count(rxf_count),
        .cfg_wr_en(cfg_wr_en), .cfg_wr_id(cfg_wr_id), .cfg_wr_data(cfg_wr_data),
        .cfg_wr_ok(cfg_wr_ok),
        .run_set(run_set), .run_clr(run_clr), .ovf_clr(ovf_clr),
        .running(running), .ovf_sticky(ovf_sticky),
        .core_reset(core_reset_req)
    );

    logic       utx_valid, utx_ready, host_tx;
    logic [7:0] utx_data;

    frame_tx u_ftx (
        .clk(clk), .rst(rst_pin),
        .rsp_valid(rsp_valid), .rsp_ready(rsp_ready), .rsp_status(rsp_status),
        .rsp_len(rsp_len), .rsp_d0(rsp_d0), .rsp_d1(rsp_d1), .rsp_d2(rsp_d2),
        .out_valid(utx_valid), .out_data(utx_data), .out_ready(utx_ready)
    );

    host_uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_htx (
        .clk(clk), .rst(rst_pin),
        .in_valid(utx_valid), .in_data(utx_data), .in_ready(utx_ready), .tx(host_tx)
    );

    config_regs #(.N_BIDIR(N_BIDIR), .N_OUT(N_OUT), .PROG_DEPTH(PROG_DEPTH)) u_cfg (
        .clk(clk), .rst(rst_pin),
        .wr_en(cfg_wr_en), .wr_id(cfg_wr_id), .wr_data(cfg_wr_data), .wr_ok(cfg_wr_ok),
        .run_set(run_set), .run_clr(run_clr), .ovf_set(ovf_pulse), .ovf_clr(ovf_clr),
        .od_mask(od_mask), .start_addr(start_addr), .push_block(push_block),
        .out_idle(out_idle), .out_idle_apply(out_idle_apply),
        .running(running), .ovf_sticky(ovf_sticky)
    );

    // ------------------------------------------------------------------
    // Program memory (read port shared: core when running, host when halted)
    // ------------------------------------------------------------------
    logic [PC_W-1:0] core_raddr;

    imem #(.DEPTH(PROG_DEPTH), .WIDTH(16)) u_imem (
        .clk(clk), .we(mem_we), .waddr(mem_addr), .wdata(mem_wdata),
        .raddr(running ? core_raddr : mem_addr), .rdata(mem_rdata)
    );

    // ------------------------------------------------------------------
    // FIFOs
    // ------------------------------------------------------------------
    logic       core_txf_rd, core_rxf_wr;
    logic [7:0] core_txf_data, core_rxf_data;
    logic       ovf_tx_unused, udf_tx_unused, ovf_rx_unused, udf_rx_unused;

    fifo #(.DEPTH_LOG2(FIFO_LOG2), .WIDTH(8), .TXN(1)) u_txf (
        .clk(clk), .rst(rst_pin), .clear(core_reset_q),
        .wr_en(txf_wr_en), .wr_data(txf_wr_data), .wr_commit(txf_commit),
        .wr_rollback(txf_rollback), .full(txf_full), .overflow(ovf_tx_unused),
        .rd_en(core_txf_rd), .rd_data(core_txf_data), .empty(txf_empty),
        .underflow(udf_tx_unused), .count(txf_count)
    );

    fifo #(.DEPTH_LOG2(FIFO_LOG2), .WIDTH(8), .TXN(0)) u_rxf (
        .clk(clk), .rst(rst_pin), .clear(core_reset_q),
        .wr_en(core_rxf_wr), .wr_data(core_rxf_data), .wr_commit(1'b0),
        .wr_rollback(1'b0), .full(rxf_full), .overflow(ovf_rx_unused),
        .rd_en(rxf_rd_en), .rd_data(rxf_rd_data), .empty(rxf_empty),
        .underflow(udf_rx_unused), .count(rxf_count)
    );

    // ------------------------------------------------------------------
    // Core and pins
    // ------------------------------------------------------------------
    logic       pin_wr_en, pin_wr_val, pin_rd_val;
    logic [4:0] pin_wr_idx, pin_rd_idx;

    // debug outputs of the core (not connected to pads)
    logic [PC_W-1:0]          dbg_pc;
    logic [15:0]              dbg_ir;
    logic                     dbg_exec, dbg_stall;
    logic [NUM_REGS*8-1:0]    dbg_regs;
    logic [7:0]               dbg_osr, dbg_isr;

    bb_core #(.PROG_DEPTH(PROG_DEPTH), .NUM_REGS(NUM_REGS)) u_core (
        .clk(clk), .rst(core_rst),
        .run(running), .start_addr(start_addr), .push_block(push_block),
        .imem_raddr(core_raddr), .imem_rdata(mem_rdata),
        .txf_rd_en(core_txf_rd), .txf_rd_data(core_txf_data), .txf_empty(txf_empty),
        .rxf_wr_en(core_rxf_wr), .rxf_wr_data(core_rxf_data), .rxf_full(rxf_full),
        .ovf_pulse(ovf_pulse),
        .pin_wr_en(pin_wr_en), .pin_wr_idx(pin_wr_idx), .pin_wr_val(pin_wr_val),
        .pin_rd_idx(pin_rd_idx), .pin_rd_val(pin_rd_val),
        .pc(dbg_pc), .ir(dbg_ir), .executing(dbg_exec), .stalled(dbg_stall),
        .regs_flat(dbg_regs), .osr_q(dbg_osr), .isr_q(dbg_isr)
    );

    logic [N_OUT-1:0] emu_out;

    pin_io #(.N_BIDIR(N_BIDIR), .N_OUT(N_OUT), .N_IN(N_IN), .PIN_BITS(5)) u_pins (
        .clk(clk), .rst(core_rst),
        .od_mask(od_mask), .out_idle(out_idle), .out_idle_apply(out_idle_apply),
        .wr_en(pin_wr_en), .wr_idx(pin_wr_idx), .wr_val(pin_wr_val),
        .rd_idx(pin_rd_idx), .rd_val(pin_rd_val),
        .bidir_in(bidir_in), .bidir_out(uio_out), .bidir_oe(uio_oe),
        .out_pins(emu_out), .in_pins(emu_in)
    );

    assign uo_out = {emu_out, host_tx};

    // unused signals (kept for debug / future status bits)
    wire unused_ok = &{1'b0, ena, parser_busy, ovf_tx_unused, udf_tx_unused,
                       ovf_rx_unused, udf_rx_unused, dbg_pc, dbg_ir, dbg_exec,
                       dbg_stall, dbg_regs, dbg_osr, dbg_isr};

endmodule
