"""Bit-level UART line driver and decoder used by the UART testbenches."""
from cocotb.triggers import FallingEdge, RisingEdge, Timer


async def uart_send(sig, byte, bit_ns, stop_level=1, stop_bits=1.0):
    """Drive one 8N1 frame on `sig` (LSB first). bit_ns may be fractional."""
    bits = [0] + [(byte >> i) & 1 for i in range(8)]
    for b in bits:
        sig.value = b
        await Timer(round(bit_ns * 1000), unit="ps")
    sig.value = stop_level
    await Timer(round(bit_ns * 1000 * stop_bits), unit="ps")
    sig.value = 1


async def uart_capture_cycles(dut, sig, cpb, max_cycles):
    """Sample `sig` once per clock (after each rising edge) and decode frames
    with exact cycle timing. Returns list of (start_cycle, byte, stop_ok).
    Decoding samples each bit at its centre, like a real receiver."""
    trace = []
    for _ in range(max_cycles):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        trace.append(int(sig.value))
    return decode_trace(trace, cpb)


def decode_trace(trace, cpb):
    frames, i = [], 0
    while i < len(trace):
        if trace[i] == 0:
            start = i
            centre = start + cpb // 2
            if centre + 9 * cpb >= len(trace):
                break
            byte = 0
            for k in range(8):
                byte |= trace[centre + (k + 1) * cpb] << k
            stop_ok = trace[centre + 9 * cpb] == 1
            frames.append((start, byte, stop_ok))
            i = centre + 9 * cpb
        else:
            i += 1
    return frames
