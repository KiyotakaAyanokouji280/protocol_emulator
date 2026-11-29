"""Protocol programs in BitBang assembly (docs/isa.md), parameterised by
timing. They are real programs: the chip-level tests load them over the host
link and check the waveforms with device models. All timing comments are in
clock cycles; B = cycles per bit.
"""


def rev8(b):
    """Bit-reverse a byte (the host does this for LSB-first protocols)."""
    return int(f"{b:08b}"[::-1], 2)


def blink(pin="out1", d=5):
    """High for d+1 cycles, low for d+2 cycles, forever."""
    return f"""
loop:   DRIVE {pin}, 1
        DELAY {d}
        DRIVE {pin}, 0
        DELAY {d}
        JUMP  loop
"""


def uart_tx(pin="out1", B=16):
    """8N1 transmitter. Every bit is exactly B cycles (B >= 5). The host sends
    bit-reversed bytes because OUT is MSB-first. The line idles high between
    bytes while PULL waits for data."""
    assert B >= 5
    return f"""
        DRIVE {pin}, 1
next:   PULL                    ; stall here between bytes (line idle high)
        DRIVE {pin}, 0          ; start bit: DRIVE + SET + DELAY = B
        SET   r1, 8
        DELAY {B - 2}
bit:    OUT   {pin}             ; data bit: OUT + DELAY + DEC + JNZ = B
        DELAY {B - 3}
        DEC   r1
        JNZ   r1, bit
        DRIVE {pin}, 1          ; stop bit: DRIVE + DELAY + JUMP + PULL = B
        DELAY {B - 3}
        JUMP  next
"""


def uart_rx(pin="in1", B=16):
    """8N1 receiver. WAIT finds the start edge (seen 2 cycles late through
    the input synchronizer), then IN samples every bit near its centre. JPIN
    checks the stop bit; a frame with a bad stop bit is dropped and the
    program waits for the line to return high before the next WAIT. The pushed
    byte is bit-reversed (first bit = LSB lands in ISR bit 7)."""
    assert B >= 8
    d_first = (3 * B) // 2 - 4
    return f"""
start:  WAIT  {pin}, 0
        SET   r1, 8
        DELAY {d_first}
bit:    IN    {pin}
        DELAY {B - 3}
        DEC   r1
        JNZ   r1, bit
        JPIN  {pin}, ok         ; stop-bit centre
        WAIT  {pin}, 1          ; framing error: drop the byte and wait for idle,
        JUMP  start             ; otherwise a long low line looks like a new start
ok:     PUSH
        JUMP  start
"""


def spi_master_mode0(cs="uio0", sck="uio1", mosi="uio2", miso="uio3", h=3):
    """SPI mode 0 master, full duplex, one byte per CS assertion. MOSI changes
    while SCK is low; MISO is sampled right after the SCK rising edge."""
    return f"""
        DRIVE {cs}, 1
        DRIVE {sck}, 0
        DRIVE {mosi}, 0
next:   PULL
        DRIVE {cs}, 0
        SET   r1, 8
bit:    OUT   {mosi}
        DELAY {h}
        DRIVE {sck}, 1
        IN    {miso}
        DELAY {h}
        DRIVE {sck}, 0
        DEC   r1
        JNZ   r1, bit
        PUSH
        DRIVE {cs}, 1
        JUMP  next
"""


def i2c_master_write(scl="uio4", sda="uio5", q=4, h=8):
    """I2C master, write transactions, open-drain on both lines (set the mask
    in config 0x00). The host pushes N, then N bytes (address byte first).
    WAIT on SCL after every release supports clock stretching. After STOP the
    program PUSHes one byte holding the N ACK bits (0 = ACK, last byte in
    bit 0)."""
    return f"""
        DRIVE {scl}, 1
        DRIVE {sda}, 1
next:   POPR  r2                ; bytes in this transaction
        DRIVE {sda}, 0          ; START
        DELAY {h}
        DRIVE {scl}, 0
byte:   PULL
        SET   r1, 8
bit:    OUT   {sda}
        DELAY {q}
        DRIVE {scl}, 1
        WAIT  {scl}, 1          ; clock stretching
        DELAY {h}
        DRIVE {scl}, 0
        DEC   r1
        JNZ   r1, bit
        DRIVE {sda}, 1          ; release SDA for the ACK bit
        DELAY {q}
        DRIVE {scl}, 1
        WAIT  {scl}, 1
        IN    {sda}             ; ACK (0) / NACK (1)
        DELAY {h}
        DRIVE {scl}, 0
        DEC   r2
        JNZ   r2, byte
        DRIVE {sda}, 0          ; STOP
        DELAY {q}
        DRIVE {scl}, 1
        WAIT  {scl}, 1
        DELAY {h}
        DRIVE {sda}, 1
        PUSH
        JUMP  next
"""


def pin_map_probe():
    """Drives a fixed pattern on every output and bidirectional pin, then
    reads all input pins (in1..in7) and all uio pins back into two pushed
    bytes. Used to check the top-level pin wiring."""
    lines = []
    for k in range(1, 8):                                     # out1..out7 = 1010101
        lines.append(f"DRIVE out{k}, {k & 1}")
    for k in range(8):                                        # uio0..7 = 0110 1001 pattern
        lines.append(f"DRIVE uio{k}, {(0x96 >> k) & 1}")
    lines.append("DELAY 6")                                   # let the readback settle
    for k in range(1, 8):
        lines.append(f"IN in{k}")
    lines.append("IN out3")                                   # output readback (= 1)
    lines.append("PUSH")
    for k in range(8):
        lines.append(f"IN uio{k}")
    lines.append("PUSH")
    lines.append("h: JUMP h")
    return "\n".join(lines)
