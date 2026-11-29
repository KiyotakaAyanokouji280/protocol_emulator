"""BitBang ISA v1: encoder, two-pass assembler and disassembler.

This is the single Python source of truth for the encoding. It must match
the opcode table in src/bb_core.sv and docs/isa.md. The core testbench runs
programs built with this assembler, so any mismatch fails the core tests.

Assembly syntax (one instruction per line, ';' or '#' starts a comment):

    start:                  ; label
        SET   r1, 8
        DRIVE uio0, 1       ; pin by name or number
        DELAY 217
        JNZ   r1, start     ; target by label or number
        PUSH

Pin names (default parameters N_BIDIR=8, N_OUT=7, N_IN=7):
    uio0..uio7  -> 0..7      (bidirectional)
    out1..out7  -> 8..14     (uo_out[1..7])
    in1..in7    -> 15..21    (in1 = ui_in[0], in2..in7 = ui_in[2..7])
    p0..p31     -> raw index
"""
import re

OPCODES = {
    "NOP": 0x0, "DELAY": 0x1, "DRIVE": 0x2, "WAIT": 0x3,
    "JUMP": 0x4, "JNZ": 0x5, "JPIN": 0x6, "SET": 0x7,
    "DEC": 0x8, "POPR": 0x9, "PULL": 0xA, "OUT": 0xB,
    "IN": 0xC, "PUSH": 0xD, "JZ": 0xE, "DELAYR": 0xF,
}
MNEMONIC = {v: k for k, v in OPCODES.items()}

PIN_SHIFT = 7        # pin field [11:7]
REG_SHIFT = 8        # reg field [11:8]
TGT_BITS = 7         # target field [6:0] (v1 uses [5:0] with 64 words)


def pin_names(n_bidir=8, n_out=7, n_in=7):
    names = {}
    for i in range(n_bidir):
        names[f"uio{i}"] = i
    for i in range(n_out):
        names[f"out{i + 1}"] = n_bidir + i
    for i in range(n_in):
        names[f"in{i + 1}"] = n_bidir + n_out + i
    for i in range(32):
        names[f"p{i}"] = i
    return names


PINS = pin_names()


class AsmError(Exception):
    pass


def _check(val, lo, hi, what):
    if not lo <= val <= hi:
        raise AsmError(f"{what} {val} out of range {lo}..{hi}")
    return val


# ---------------------------------------------------------------- encoders
def nop():                return 0x0000
def delay(n):             return (0x1 << 12) | _check(n, 0, 4095, "delay")
def drive(pin, lvl):      return (0x2 << 12) | (_check(pin, 0, 31, "pin") << PIN_SHIFT) | (lvl & 1)
def wait(pin, lvl):       return (0x3 << 12) | (_check(pin, 0, 31, "pin") << PIN_SHIFT) | (lvl & 1)
def jump(t):              return (0x4 << 12) | _check(t, 0, 127, "target")
def jnz(r, t):            return (0x5 << 12) | (_check(r, 0, 15, "reg") << REG_SHIFT) | _check(t, 0, 127, "target")
def jpin(pin, t):         return (0x6 << 12) | (_check(pin, 0, 31, "pin") << PIN_SHIFT) | _check(t, 0, 127, "target")
def set_(r, imm):         return (0x7 << 12) | (_check(r, 0, 15, "reg") << REG_SHIFT) | _check(imm, 0, 255, "imm")
def dec(r):               return (0x8 << 12) | (_check(r, 0, 15, "reg") << REG_SHIFT)
def popr(r):              return (0x9 << 12) | (_check(r, 0, 15, "reg") << REG_SHIFT)
def pull():               return 0xA000
def out(pin):             return (0xB << 12) | (_check(pin, 0, 31, "pin") << PIN_SHIFT)
def in_(pin):             return (0xC << 12) | (_check(pin, 0, 31, "pin") << PIN_SHIFT)
def push():               return 0xD000
def jz(r, t):             return (0xE << 12) | (_check(r, 0, 15, "reg") << REG_SHIFT) | _check(t, 0, 127, "target")
def delayr(r):            return (0xF << 12) | (_check(r, 0, 15, "reg") << REG_SHIFT)


# ---------------------------------------------------------------- decode
def fields(word):
    return {
        "op": (word >> 12) & 0xF,
        "pin": (word >> PIN_SHIFT) & 0x1F,
        "lvl": word & 1,
        "reg": (word >> REG_SHIFT) & 0xF,
        "imm": word & 0xFF,
        "n": word & 0xFFF,
        "tgt7": word & 0x7F,
    }


def disasm(word):
    f = fields(word)
    m = MNEMONIC[f["op"]]
    if m in ("NOP", "PULL", "PUSH"):
        return m
    if m == "DELAY":
        return f"DELAY {f['n']}"
    if m in ("DRIVE", "WAIT"):
        return f"{m} p{f['pin']}, {f['lvl']}"
    if m == "JUMP":
        return f"JUMP {f['tgt7']}"
    if m in ("JNZ", "JZ"):
        return f"{m} r{f['reg']}, {f['tgt7']}"
    if m == "JPIN":
        return f"JPIN p{f['pin']}, {f['tgt7']}"
    if m == "SET":
        return f"SET r{f['reg']}, {f['imm']}"
    if m in ("DEC", "POPR", "DELAYR"):
        return f"{m} r{f['reg']}"
    if m in ("OUT", "IN"):
        return f"{m} p{f['pin']}"
    return f"?{word:04x}"


# ---------------------------------------------------------------- assembler
_LABEL = re.compile(r"^([A-Za-z_]\w*):$")


def _num(tok):
    return int(tok, 0)


def assemble(text, prog_depth=64, pins=None):
    """Assemble `text` into a list of 16-bit words. Two passes for labels."""
    pins = pins or PINS
    lines = []
    for raw in text.splitlines():
        line = re.split(r"[;#]", raw, maxsplit=1)[0].strip()
        if not line:
            continue
        # allow "label: INSTR" on one line
        while True:
            m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
            if not m:
                break
            lines.append((m.group(1) + ":", raw))
            line = m.group(2).strip()
            if not line:
                break
        if line:
            lines.append((line, raw))

    labels, addr = {}, 0
    for line, raw in lines:
        m = _LABEL.match(line)
        if m:
            if m.group(1) in labels:
                raise AsmError(f"duplicate label {m.group(1)}")
            labels[m.group(1)] = addr
        else:
            addr += 1
    if addr > prog_depth:
        raise AsmError(f"program is {addr} words, memory holds {prog_depth}")

    def pin(tok):
        tok = tok.lower()
        if tok in pins:
            return pins[tok]
        return _check(_num(tok), 0, 31, "pin")

    def reg(tok):
        tok = tok.lower()
        if not tok.startswith("r"):
            raise AsmError(f"expected register, got {tok}")
        return _check(int(tok[1:]), 0, 15, "reg")

    def tgt(tok):
        t = labels[tok] if tok in labels else _num(tok)
        return _check(t, 0, prog_depth - 1, "target")

    words = []
    for line, raw in lines:
        if _LABEL.match(line):
            continue
        parts = line.replace(",", " ").split()
        m, a = parts[0].upper(), parts[1:]
        try:
            if m == "NOP":      w = nop()
            elif m == "DELAY":  w = delay(_num(a[0]))
            elif m == "DRIVE":  w = drive(pin(a[0]), _num(a[1]))
            elif m == "WAIT":   w = wait(pin(a[0]), _num(a[1]))
            elif m == "JUMP":   w = jump(tgt(a[0]))
            elif m == "JNZ":    w = jnz(reg(a[0]), tgt(a[1]))
            elif m == "JZ":     w = jz(reg(a[0]), tgt(a[1]))
            elif m == "JPIN":   w = jpin(pin(a[0]), tgt(a[1]))
            elif m == "SET":    w = set_(reg(a[0]), _num(a[1]))
            elif m == "DEC":    w = dec(reg(a[0]))
            elif m == "POPR":   w = popr(reg(a[0]))
            elif m == "PULL":   w = pull()
            elif m == "OUT":    w = out(pin(a[0]))
            elif m == "IN":     w = in_(pin(a[0]))
            elif m == "PUSH":   w = push()
            elif m == "DELAYR": w = delayr(reg(a[0]))
            else:
                raise AsmError(f"unknown mnemonic {m}")
        except (IndexError, ValueError, KeyError) as e:
            raise AsmError(f"bad operands in '{raw.strip()}': {e}") from e
        words.append(w)
    return words
