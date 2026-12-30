"""Minimal VCDIFF (RFC 3284) decoder for xdelta3 patches, so no external xdelta3 is needed.

Supports what `xdelta3 -e -S none` produces: default code table, no secondary
compression, and the xdelta3 per-window Adler-32 checksum.
"""
import zlib

NOOP, ADD, RUN, COPY = range(4)


def _build_code_table():
    table = [((RUN, 0, 0), (NOOP, 0, 0))]
    table += [((ADD, size, 0), (NOOP, 0, 0)) for size in range(18)]
    for mode in range(9):
        table += [((COPY, size, mode), (NOOP, 0, 0)) for size in [0, *range(4, 19)]]
    for mode in range(9):
        for add_size in range(1, 5):
            for copy_size in (range(4, 7) if mode < 6 else (4,)):
                table.append(((ADD, add_size, 0), (COPY, copy_size, mode)))
    table += [((COPY, 4, mode), (ADD, 1, 0)) for mode in range(9)]
    return table


_CODE_TABLE = _build_code_table()


def _read_int(data, pos):
    value = 0
    while True:
        byte = data[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, pos


def decode(source: bytes, patch: bytes) -> bytearray:
    if patch[:4] != b"\xd6\xc3\xc4\x00":
        raise ValueError("Not an xdelta3 (VCDIFF) patch.")
    header = patch[4]
    pos = 5
    if header & 0x03:
        raise ValueError("Unsupported patch: rebuild it with `xdelta3 -e -S none`.")
    if header & 0x04:  # application header
        length, pos = _read_int(patch, pos)
        pos += length

    source = memoryview(source)
    output = bytearray()
    while pos < len(patch):
        indicator = patch[pos]
        pos += 1
        if indicator & 0x02:
            raise ValueError("Unsupported patch: window copies from the target file.")
        segment = source[0:0]
        if indicator & 0x01:
            length, pos = _read_int(patch, pos)
            offset, pos = _read_int(patch, pos)
            segment = source[offset:offset + length]
            if len(segment) != length:
                raise ValueError("Base ROM is too small for this patch.")

        _, pos = _read_int(patch, pos)  # length of the delta encoding
        target_length, pos = _read_int(patch, pos)
        if patch[pos]:
            raise ValueError("Unsupported patch: secondary compression.")
        pos += 1
        data_length, pos = _read_int(patch, pos)
        inst_length, pos = _read_int(patch, pos)
        addr_length, pos = _read_int(patch, pos)
        checksum = None
        if indicator & 0x04:
            checksum = int.from_bytes(patch[pos:pos + 4], "big")
            pos += 4

        data_pos = pos
        inst_pos = data_pos + data_length
        addr_pos = inst_pos + inst_length
        inst_end = addr_pos
        pos = addr_pos + addr_length

        near, next_near, same = [0] * 4, 0, [0] * (3 * 256)
        window = bytearray()
        segment_length = len(segment)

        while inst_pos < inst_end:
            code = patch[inst_pos]
            inst_pos += 1
            for kind, size, mode in _CODE_TABLE[code]:
                if kind == NOOP:
                    continue
                if not size:
                    size, inst_pos = _read_int(patch, inst_pos)
                if kind == ADD:
                    window += patch[data_pos:data_pos + size]
                    data_pos += size
                elif kind == RUN:
                    window += patch[data_pos:data_pos + 1] * size
                    data_pos += 1
                else:
                    here = segment_length + len(window)
                    if mode >= 6:
                        address = same[(mode - 6) * 256 + patch[addr_pos]]
                        addr_pos += 1
                    else:
                        address, addr_pos = _read_int(patch, addr_pos)
                        if mode == 1:
                            address = here - address
                        elif mode >= 2:
                            address += near[mode - 2]
                    near[next_near] = address
                    next_near = (next_near + 1) % 4
                    same[address % (3 * 256)] = address

                    if address < segment_length:
                        chunk = segment[address:address + size]
                        window += chunk
                        size -= len(chunk)
                        address += len(chunk)
                    if size:
                        start = address - segment_length
                        available = len(window) - start
                        if size <= available:
                            window += window[start:start + size]
                        else:  # overlapping copy repeats the pattern
                            window += (window[start:] * (size // available + 1))[:size]

        if len(window) != target_length:
            raise ValueError("Patch is corrupt: wrong output length.")
        if checksum is not None and zlib.adler32(window) != checksum:
            raise ValueError("Patched data failed its checksum. Is the base ROM the US release?")
        output += window

    return output
