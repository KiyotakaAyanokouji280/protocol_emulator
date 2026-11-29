// ============================================================================
// pin_io: emulator pin interface. Output registers, output enables,
// open-drain logic, and the read mux used by WAIT / JPIN / IN.
//
// Pin index map (5-bit index, set by the parameters):
//   0               .. N_BIDIR-1              bidirectional (uio), OD capable
//   N_BIDIR         .. N_BIDIR+N_OUT-1        output only   (uo_out[7:1])
//   N_BIDIR+N_OUT   .. N_BIDIR+N_OUT+N_IN-1   input only    (ui_in[7:1])
//   remaining up to 2**PIN_BITS-1             unused: read 0, writes ignored
//
// Writes (DRIVE / OUT): wr_en on a rising edge sets the pin level; the pad
// changes on that edge (one cycle after the instruction is in the IR).
// Writes to input-only or unused indexes do nothing.
//
// Bidirectional pins, per pin: level_q (last value written, reset 1) and
// drv_q (pin has been written since reset, reset 0).
//   push-pull  (od = 0): out = level_q,  oe = drv_q
//   open-drain (od = 1): out = 0,        oe = drv_q & ~level_q
// So every bidirectional pin is released after reset in both modes, and
// becomes driven only when the program first writes it. A pin that is only
// ever read (MISO, an input on uio) is never driven. In open-drain mode the
// output data is forced to 0, so releasing the pin can never drive it high,
// even for one cycle.
//
// Output-only pins: out_q. They have no output enable in the Tiny Tapeout
// template, so they always drive. Their idle level comes from config
// register 0x03 (out_idle): out_q <= out_idle on reset and on out_idle_apply
// (the cycle after the host writes 0x03). out_idle_apply only happens while
// the core is halted, and wins over a write from the core.
//
// Reads (combinational, rd_idx -> rd_val):
//   bidirectional -> bidir_in (synchronized pad value, so open-drain lines
//                    read the real bus level, e.g. I2C ACK or clock stretch)
//   output only   -> out_q (the value the chip is driving; no latency)
//   input only    -> in_pins (synchronized)
//   unused        -> 0
//
// rst here is the pin reset OR the host CORE_RESET: both put the pins back
// in their safe state.
// ============================================================================
module pin_io #(
    parameter integer         N_BIDIR   = 8,
    parameter integer         N_OUT     = 7,
    parameter integer         N_IN      = 7,
    parameter integer         PIN_BITS  = 5
)(
    input  logic                clk,
    input  logic                rst,          // active high, synchronous

    input  logic [N_BIDIR-1:0]  od_mask,      // 1 = open-drain (config reg)
    input  logic [N_OUT-1:0]    out_idle,     // idle levels (config reg 0x03)
    input  logic                out_idle_apply,

    // from the core
    input  logic                wr_en,
    input  logic [PIN_BITS-1:0] wr_idx,
    input  logic                wr_val,
    input  logic [PIN_BITS-1:0] rd_idx,
    output logic                rd_val,

    // pads (inputs already synchronized)
    input  logic [N_BIDIR-1:0]  bidir_in,
    output logic [N_BIDIR-1:0]  bidir_out,
    output logic [N_BIDIR-1:0]  bidir_oe,
    output logic [N_OUT-1:0]    out_pins,
    input  logic [N_IN-1:0]     in_pins
);

    localparam integer OUT_BASE = N_BIDIR;
    localparam integer IN_BASE  = N_BIDIR + N_OUT;
    localparam integer N_TOTAL  = N_BIDIR + N_OUT + N_IN;

    logic [N_BIDIR-1:0] level_q;
    logic [N_BIDIR-1:0] drv_q;
    logic [N_OUT-1:0]   out_q;

    // ---------------- writes ----------------
    genvar g;
    generate
        for (g = 0; g < N_BIDIR; g = g + 1) begin : g_bidir
            always_ff @(posedge clk) begin
                if (rst) begin
                    level_q[g] <= 1'b1;
                    drv_q[g]   <= 1'b0;
                end
                else if (wr_en && (wr_idx == PIN_BITS'(g))) begin
                    level_q[g] <= wr_val;
                    drv_q[g]   <= 1'b1;
                end
            end
            assign bidir_out[g] = od_mask[g] ? 1'b0 : level_q[g];
            assign bidir_oe[g]  = drv_q[g] & (od_mask[g] ? ~level_q[g] : 1'b1);
        end

        for (g = 0; g < N_OUT; g = g + 1) begin : g_out
            always_ff @(posedge clk) begin
                if (rst || out_idle_apply)
                    out_q[g] <= out_idle[g];
                else if (wr_en && (wr_idx == PIN_BITS'(OUT_BASE + g)))
                    out_q[g] <= wr_val;
            end
        end
    endgenerate

    assign out_pins = out_q;

    // ---------------- reads ----------------
    // Concatenate all readable values in index order and pick one.
    wire [N_TOTAL-1:0] readable = {in_pins, out_q, bidir_in};

    always_comb begin
        if (rd_idx < N_TOTAL)
            rd_val = readable[rd_idx];
        else
            rd_val = 1'b0;
    end

    `ifndef SYNTHESIS
    initial begin
        if (N_TOTAL > (1 << PIN_BITS))
            $fatal(1, "pin_io: N_BIDIR+N_OUT+N_IN exceeds 2**PIN_BITS");
    end
    `endif

endmodule
