"""Hash exported content with the encoding used by the upstream test runner."""
MASK = (1 << 64) - 1


def sip_hash(data):
    a, b, c, d = (0x736f6d6570736575, 0x646f72616e646f83,
                  0x6c7967656e657261, 0x7465646279746573)

    def rotate(x, n):
        return ((x << n) | (x >> (64 - n))) & MASK

    def round_once():
        nonlocal a, b, c, d
        a = (a + b) & MASK
        b = rotate(b, 13) ^ a
        a = rotate(a, 32)
        c = (c + d) & MASK
        d = rotate(d, 16) ^ c
        a = (a + d) & MASK
        d = rotate(d, 21) ^ a
        c = (c + b) & MASK
        b = rotate(b, 17) ^ c
        c = rotate(c, 32)

    blocks = data + bytes(7 - len(data) % 8) + bytes([len(data) % 256])
    for i in range(0, len(blocks), 8):
        word = int.from_bytes(blocks[i:i + 8], "little")
        d ^= word
        round_once()
        a ^= word
    c ^= 0xee
    for _ in range(3):
        round_once()
    lo = a ^ b ^ c ^ d
    b ^= 0xdd
    for _ in range(3):
        round_once()
    return f"{a ^ b ^ c ^ d:016x}{lo:016x}"


def typst_hash(output):
    """Rust Hash for a string appends a 0xff sentinel."""
    return sip_hash(output + b'\xff')


def typst_bytes_hash(output):
    """Typst Bytes wraps a Rust byte slice in LazyHash."""
    inner = sip_hash(len(output).to_bytes(8, "little") + output)
    return sip_hash(int(inner, 16).to_bytes(16, "little"))
