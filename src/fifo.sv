// ============================================================================
// fifo: synchronous FIFO, first-word fall-through (FWFT), optional
// transactional write side.
//
// Read side
//   * rd_data always shows the oldest committed entry. It is valid when
//     empty == 0 (it is X/stale when empty).
//   * rd_en && !empty pops on the rising edge.
//
// Write side
//   * wr_en && !full writes wr_data on the rising edge.
//   * TXN = 0: every write is visible to the reader on the next cycle.
//   * TXN = 1: writes are tentative. The reader cannot see them until
//     wr_commit is pulsed; wr_rollback throws them away. The host link uses
//     this so the bytes of a PUSH_TX frame only reach the core once the
//     frame's checksum has been checked.
//       - wr_commit in the same cycle as a write commits that write too.
//       - wr_rollback in the same cycle as a write discards that write too.
//       - wr_rollback wins if both are pulsed.
//     Tentative entries count towards full, so a long transaction cannot
//     overwrite data the reader has not taken yet.
//
// Decisions are made on the state before the edge:
//   * A write to a full FIFO is rejected even if a read happens in the same
//     cycle. A read of an empty FIFO is rejected even if a write happens.
//     (Simpler and shorter path; costs at most one cycle of throughput.)
//   * overflow / underflow are combinational flags for "request rejected
//     this cycle". They can drive a sticky error bit.
//
// clear empties the FIFO (CORE_RESET). It wins over everything else.
//
// Storage is plain flops without reset (DEPTH*WIDTH flops, 64 for 8x8).
// Resetting them would add a gate per bit and buy nothing, because rd_data
// is only meaningful when the FIFO is not empty.
//
// Pointers carry one extra wrap bit, so DEPTH must be a power of two.
// ============================================================================
module fifo #(
    parameter integer DEPTH_LOG2 = 3,         // depth = 2**DEPTH_LOG2
    parameter integer WIDTH      = 8,
    parameter integer TXN        = 0          // 1 = commit/rollback writes
)(
    input  logic                 clk,
    input  logic                 rst,         // active high, synchronous
    input  logic                 clear,       // synchronous flush

    // write side
    input  logic                 wr_en,
    input  logic [WIDTH-1:0]     wr_data,
    input  logic                 wr_commit,   // used only when TXN = 1
    input  logic                 wr_rollback, // used only when TXN = 1
    output logic                 full,
    output logic                 overflow,

    // read side
    input  logic                 rd_en,
    output logic [WIDTH-1:0]     rd_data,
    output logic                 empty,
    output logic                 underflow,

    output logic [DEPTH_LOG2:0]  count        // committed entries, 0..DEPTH
);

    localparam integer DEPTH = 1 << DEPTH_LOG2;
    localparam integer AW    = DEPTH_LOG2;

    logic [WIDTH-1:0] mem [0:DEPTH-1];

    logic [AW:0] wr_ptr;                      // next slot to write (tentative)
    logic [AW:0] cm_ptr;                      // end of committed data
    logic [AW:0] rd_ptr;                      // oldest entry

    wire do_write = wr_en && !full;
    wire do_read  = rd_en && !empty;

    // Writer is limited by everything it has written, committed or not.
    assign full      = (wr_ptr[AW-1:0] == rd_ptr[AW-1:0]) &&
                       (wr_ptr[AW]     != rd_ptr[AW]);
    // Reader only sees committed data.
    assign empty     = (cm_ptr == rd_ptr);
    assign count     = cm_ptr - rd_ptr;
    assign rd_data   = mem[rd_ptr[AW-1:0]];
    assign overflow  = wr_en && full;
    assign underflow = rd_en && empty;

    // storage
    always_ff @(posedge clk) begin
        if (do_write)
            mem[wr_ptr[AW-1:0]] <= wr_data;
    end

    // read pointer
    always_ff @(posedge clk) begin
        if (rst || clear)
            rd_ptr <= '0;
        else if (do_read)
            rd_ptr <= rd_ptr + 1'b1;
    end

    // write pointers
    wire [AW:0] wr_ptr_inc = wr_ptr + {{AW{1'b0}}, do_write};

    generate
        if (TXN != 0) begin : g_txn
            always_ff @(posedge clk) begin
                if (rst || clear) begin
                    wr_ptr <= '0;
                    cm_ptr <= '0;
                end
                else if (wr_rollback) begin
                    wr_ptr <= cm_ptr;
                end
                else begin
                    wr_ptr <= wr_ptr_inc;
                    if (wr_commit)
                        cm_ptr <= wr_ptr_inc;
                end
            end
        end
        else begin : g_plain
            always_ff @(posedge clk) begin
                if (rst || clear)
                    wr_ptr <= '0;
                else
                    wr_ptr <= wr_ptr_inc;
            end
            assign cm_ptr = wr_ptr;
            // commit/rollback are unused in this configuration
            wire unused_ok = wr_commit ^ wr_rollback;
        end
    endgenerate

    `ifndef SYNTHESIS
    initial begin
        if (DEPTH_LOG2 < 1) $fatal(1, "fifo: DEPTH_LOG2 must be >= 1");
    end
    `endif

endmodule
