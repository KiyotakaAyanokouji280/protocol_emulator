// ============================================================================
// bb_core: the BitBang sequencer. Program counter, instruction register,
// decoder/control, and the core-private state (GPRs, delay counter, OSR, ISR).
//
// The instruction memory, the two FIFOs and the pin interface are separate
// blocks. The core talks to them through the ports below.
//
// ---------------------------------------------------------------------------
// Pipeline (one instruction per cycle, no branch penalty)
//   * IR holds the instruction at PC.
//   * Each cycle the control logic decides pc_next; imem_raddr = pc_next and
//     IR <= imem[pc_next] on the rising edge. A jump therefore costs no extra
//     cycle, and a stall just re-reads the same word.
//   * Critical path: IR -> decode -> (pin mux / FIFO flags / GPR compare)
//     -> pc_next mux -> imem read mux -> IR. Roughly 15-20 gate levels,
//     far inside 20 ns (50 MHz) on IHP SG13G2.
//
// Run / halt / fetch
//   * run = 0: the core is halted. PC, GPRs, OSR, ISR are held. No side
//     effects. The imem read port may be used by the host meanwhile.
//   * The first cycle with run = 1 after reset or after a halt is a FETCH
//     cycle: IR <= imem[PC], nothing executes. Execution starts on the next
//     cycle. This also covers memory being rewritten while halted.
//   * Halting during a multi-cycle instruction (DELAY, WAIT, stalled PULL)
//     abandons it; it restarts from the beginning on the next RUN.
//
// Reset (rst = pin reset OR host CORE_RESET)
//   * PC <= start_addr, IR <= NOP, GPRs/OSR/ISR <= 0, delay counter idle.
//
// ---------------------------------------------------------------------------
// Encoding v1 (16-bit). Opcode = [15:12]. Unused bits must be 0.
//   0000 NOP                        1 cycle
//   0001 DELAY n    [11:0]=n        max(n,2) cycles
//   0010 DRIVE p,l  [11:7]=p [0]=l  1 cycle
//   0011 WAIT  p,l  [11:7]=p [0]=l  stalls until pin == l (>= 1 cycle)
//   0100 JUMP  t    [6:0]=t         1 cycle
//   0101 JNZ   r,t  [11:8]=r [6:0]=t  jump if r != 0
//   0110 JPIN  p,t  [11:7]=p [6:0]=t  jump if pin == 1  (bit 7 is pin LSB)
//   0111 SET   r,i  [11:8]=r [7:0]=i
//   1000 DEC   r    [11:8]=r        r <= r - 1 (wraps 0 -> 255)
//   1001 POPR  r    [11:8]=r        TX FIFO -> r, stalls while empty
//   1010 PULL                       TX FIFO -> OSR, stalls while empty
//   1011 OUT   p    [11:7]=p        pin <= OSR[7], OSR <<= 1
//   1100 IN    p    [11:7]=p        ISR <= {ISR[6:0], pin}
//   1101 PUSH                       ISR -> RX FIFO, ISR <= 0
//                                   RX full: push_block ? stall : drop + ovf
//   1110 JZ    r,t  [11:8]=r [6:0]=t  jump if r == 0
//   1111 DELAYR r   [11:8]=r        max(r,2) cycles
// The jump target field is [PC_W-1:0] (6 bits for 64 words). The field can
// grow to 7 bits ([6:0]) without changing any other instruction.
// ============================================================================
module bb_core #(
    parameter integer PROG_DEPTH = 64,
    parameter integer NUM_REGS   = 16,
    parameter integer PIN_BITS   = 5,
    parameter integer DATA_W     = 8,     // GPR, OSR, ISR, FIFO width
    parameter integer DELAY_W    = 12,
    parameter integer PC_W       = $clog2(PROG_DEPTH)
)(
    input  logic                      clk,
    input  logic                      rst,          // pin reset | CORE_RESET

    // control from config_regs
    input  logic                      run,
    input  logic [PC_W-1:0]           start_addr,
    input  logic                      push_block,

    // instruction memory read port
    output logic [PC_W-1:0]           imem_raddr,
    input  logic [15:0]               imem_rdata,

    // TX FIFO (host -> core), read side, FWFT
    output logic                      txf_rd_en,
    input  logic [DATA_W-1:0]         txf_rd_data,
    input  logic                      txf_empty,

    // RX FIFO (core -> host), write side
    output logic                      rxf_wr_en,
    output logic [DATA_W-1:0]         rxf_wr_data,
    input  logic                      rxf_full,
    output logic                      ovf_pulse,    // PUSH dropped

    // pin interface
    output logic                      pin_wr_en,
    output logic [PIN_BITS-1:0]       pin_wr_idx,
    output logic                      pin_wr_val,
    output logic [PIN_BITS-1:0]       pin_rd_idx,
    input  logic                      pin_rd_val,

    // debug / status
    output logic [PC_W-1:0]           pc,
    output logic [15:0]               ir,
    output logic                      executing,    // IR is being executed
    output logic                      stalled,      // executing but not advancing
    output logic [NUM_REGS*DATA_W-1:0] regs_flat,
    output logic [DATA_W-1:0]         osr_q,
    output logic [DATA_W-1:0]         isr_q
);

    // ------------------------------------------------------------------
    // Opcodes
    // ------------------------------------------------------------------
    localparam [3:0] OP_NOP    = 4'h0,
                     OP_DELAY  = 4'h1,
                     OP_DRIVE  = 4'h2,
                     OP_WAIT   = 4'h3,
                     OP_JUMP   = 4'h4,
                     OP_JNZ    = 4'h5,
                     OP_JPIN   = 4'h6,
                     OP_SET    = 4'h7,
                     OP_DEC    = 4'h8,
                     OP_POPR   = 4'h9,
                     OP_PULL   = 4'hA,
                     OP_OUT    = 4'hB,
                     OP_IN     = 4'hC,
                     OP_PUSH   = 4'hD,
                     OP_JZ     = 4'hE,
                     OP_DELAYR = 4'hF;

    // ------------------------------------------------------------------
    // State
    // ------------------------------------------------------------------
    logic fetched;                       // IR is valid for execution

    assign executing = run && fetched;

    // ------------------------------------------------------------------
    // Instruction fields (fixed positions, no muxing needed)
    // ------------------------------------------------------------------
    wire [3:0]          op     = ir[15:12];
    wire [PIN_BITS-1:0] f_pin  = ir[7 +: PIN_BITS];
    wire                f_lvl  = ir[0];
    wire [3:0]          f_reg  = ir[11:8];
    wire [7:0]          f_imm  = ir[7:0];
    wire [PC_W-1:0]     f_tgt  = ir[PC_W-1:0];
    wire [11:0]         f_n    = ir[11:0];

    // ------------------------------------------------------------------
    // Core-private blocks
    // ------------------------------------------------------------------
    logic              gpr_we;
    logic [DATA_W-1:0] gpr_wdata;
    logic [DATA_W-1:0] gpr_rdata;

    gpr_file #(.NUM_REGS(NUM_REGS), .WIDTH(DATA_W), .AW(4)) u_gpr (
        .clk(clk), .rst(rst),
        .addr(f_reg), .we(gpr_we), .wdata(gpr_wdata), .rdata(gpr_rdata),
        .regs_flat(regs_flat)
    );

    logic               dly_en;
    logic [DELAY_W-1:0] dly_n;
    logic               dly_done;

    delay_counter #(.W(DELAY_W)) u_delay (
        .clk(clk), .rst(rst), .en(dly_en), .n(dly_n), .done(dly_done)
    );

    logic osr_load, osr_shift, osr_msb;

    shift_reg #(.W(DATA_W)) u_osr (
        .clk(clk), .rst(rst), .clear(1'b0),
        .load(osr_load), .load_data(txf_rd_data),
        .shift(osr_shift), .sin(1'b0),
        .q(osr_q), .msb(osr_msb)
    );

    logic isr_shift, isr_clear, isr_msb_unused;

    shift_reg #(.W(DATA_W)) u_isr (
        .clk(clk), .rst(rst), .clear(isr_clear),
        .load(1'b0), .load_data('0),
        .shift(isr_shift), .sin(pin_rd_val),
        .q(isr_q), .msb(isr_msb_unused)
    );

    // ------------------------------------------------------------------
    // Decode / control
    // ------------------------------------------------------------------
    logic adv;                           // instruction completes this cycle
    logic jump;                          // ...and the next PC is f_tgt

    wire reg_zero = (gpr_rdata == '0);

    assign pin_rd_idx  = f_pin;
    assign pin_wr_idx  = f_pin;
    assign rxf_wr_data = isr_q;
    assign dly_n       = (op == OP_DELAYR) ? DELAY_W'(gpr_rdata) : f_n[DELAY_W-1:0];

    always_comb begin
        adv        = 1'b1;
        jump       = 1'b0;
        gpr_we     = 1'b0;
        gpr_wdata  = f_imm[DATA_W-1:0];
        dly_en     = 1'b0;
        pin_wr_en  = 1'b0;
        pin_wr_val = f_lvl;
        txf_rd_en  = 1'b0;
        rxf_wr_en  = 1'b0;
        ovf_pulse  = 1'b0;
        osr_load   = 1'b0;
        osr_shift  = 1'b0;
        isr_shift  = 1'b0;
        isr_clear  = 1'b0;

        if (executing) begin
            case (op)
                OP_DELAY, OP_DELAYR: begin
                    dly_en = 1'b1;
                    adv    = dly_done;
                end
                OP_DRIVE: begin
                    pin_wr_en = 1'b1;
                end
                OP_WAIT: begin
                    adv = (pin_rd_val == f_lvl);
                end
                OP_JUMP: begin
                    jump = 1'b1;
                end
                OP_JNZ: begin
                    jump = !reg_zero;
                end
                OP_JZ: begin
                    jump = reg_zero;
                end
                OP_JPIN: begin
                    jump = pin_rd_val;
                end
                OP_SET: begin
                    gpr_we    = 1'b1;
                    gpr_wdata = f_imm[DATA_W-1:0];
                end
                OP_DEC: begin
                    gpr_we    = 1'b1;
                    gpr_wdata = gpr_rdata - 1'b1;
                end
                OP_POPR: begin
                    adv       = !txf_empty;
                    gpr_we    = !txf_empty;
                    gpr_wdata = txf_rd_data;
                    txf_rd_en = !txf_empty;
                end
                OP_PULL: begin
                    adv       = !txf_empty;
                    osr_load  = !txf_empty;
                    txf_rd_en = !txf_empty;
                end
                OP_OUT: begin
                    pin_wr_en  = 1'b1;
                    pin_wr_val = osr_msb;
                    osr_shift  = 1'b1;
                end
                OP_IN: begin
                    isr_shift = 1'b1;
                end
                OP_PUSH: begin
                    if (!rxf_full) begin
                        rxf_wr_en = 1'b1;
                        isr_clear = 1'b1;
                    end
                    else if (push_block) begin
                        adv = 1'b0;
                    end
                    else begin
                        ovf_pulse = 1'b1;
                        isr_clear = 1'b1;
                    end
                end
                default: ;                 // OP_NOP
            endcase
        end
    end

    assign stalled = executing && !adv;

    // Next PC. PROG_DEPTH is a power of two, so pc + 1 wraps to 0 at the end.
    always_comb begin
        if (!executing || !adv)
            imem_raddr = pc;
        else if (jump)
            imem_raddr = f_tgt;
        else
            imem_raddr = pc + 1'b1;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            pc      <= start_addr;
            ir      <= 16'h0000;           // NOP
            fetched <= 1'b0;
        end
        else begin
            fetched <= run;
            if (run) begin
                pc <= imem_raddr;
                ir <= imem_rdata;
            end
        end
    end

    `ifndef SYNTHESIS
    initial begin
        if ((1 << PC_W) != PROG_DEPTH)
            $fatal(1, "bb_core: PROG_DEPTH must be a power of two");
        if (PC_W > 7)
            $fatal(1, "bb_core: jump target field is at most 7 bits");
        if (NUM_REGS > 16)
            $fatal(1, "bb_core: register field is 4 bits");
        if (PIN_BITS != 5)
            $fatal(1, "bb_core: pin field is [11:7], 5 bits");
    end
    `endif

endmodule
