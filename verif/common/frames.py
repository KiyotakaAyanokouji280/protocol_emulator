"""Host link frame helpers (architecture.md section 13)."""
SYNC = 0x5A
ACK, NAK = 0x06, 0x15

CMD = dict(WRITE_MEM=0x01, READ_MEM=0x02, PUSH_TX=0x03, POP_RX=0x04, STATUS=0x05,
           WRITE_CONFIG=0x06, RUN=0x07, HALT=0x08, CORE_RESET=0x09)
ERR = dict(RX_EMPTY=0x01, RUNNING=0x02, UNKNOWN=0x03, BAD_ADDR=0x04, CSUM=0x05, BAD_LEN=0x06)


def csum(body):
    """Checksum byte that makes sum(body) + csum == 0 mod 256."""
    return (-sum(body)) & 0xFF


def host_frame(cmd, payload=(), bad_csum=False):
    body = [cmd, len(payload)] + list(payload)
    c = csum(body)
    if bad_csum:
        c = (c + 1) & 0xFF
    return [SYNC] + body + [c]


def response(status, data=()):
    body = [status, len(data)] + list(data)
    return [SYNC] + body + [csum(body)]
