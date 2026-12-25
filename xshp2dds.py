#!/usr/bin/env python3
"""Midnight Club: Los Angeles (Xbox 360) .xshp -> .dds

Usage:  python xshp2dds.py file.xshp [more files or folders...] [-o OUTDIR]
Needs Python 3.8+, no extra packages.
"""
import argparse, os, struct, sys


EXTRA, BASE = [], []
_b = 0
for i in range(52):
    e = 0 if i < 4 else min(17, i // 2 - 1)
    EXTRA.append(e); BASE.append(_b); _b += 1 << e

class Bits:
    def __init__(s, data):
        s.d, s.p, s.buf, s.n = data, 0, 0, 0
    def peek(s, k):
        while s.n < k:
            w = s.d[s.p:s.p+2].ljust(2, b'\0'); s.p += 2
            s.buf = (s.buf << 16) | w[0] | (w[1] << 8); s.n += 16
        return s.buf >> (s.n - k)
    def skip(s, k):
        s.n -= k; s.buf &= (1 << s.n) - 1
    def read(s, k):
        if not k: return 0
        v = s.peek(k); s.skip(k); return v

def table(lens):
    mx = max(lens) if lens else 0
    if not mx: return (0, [])
    t = [None] * (1 << mx); code = 0
    for L in range(1, mx + 1):
        for sym, l in enumerate(lens):
            if l == L:
                a = code << (mx - L)
                t[a:a + (1 << (mx - L))] = [(sym, L)] * (1 << (mx - L))
                code += 1
        code <<= 1
    return (mx, t)

def dec(b, tb):
    sym, L = tb[1][b.peek(tb[0])]; b.skip(L); return sym

def read_lens(b, lens, first, last):
    pre = table([b.read(4) for _ in range(20)])
    x = first
    while x < last:
        z = dec(b, pre)
        if z in (17, 18):
            n = b.read(4) + 4 if z == 17 else b.read(5) + 20
            lens[x:x+n] = [0] * n; x += n
        elif z == 19:
            n = b.read(1) + 4
            v = (lens[x] - dec(b, pre)) % 17
            lens[x:x+n] = [v] * n; x += n
        else:
            lens[x] = (lens[x] - z) % 17; x += 1

class LZX:
    def __init__(s, window_bits=17):
        slots = {15:30,16:32,17:34,18:36,19:38,20:42,21:50}[window_bits]
        s.nmain = 256 + 8 * slots
        s.main = [0] * (s.nmain + 64); s.len = [0] * 313
        s.R = [1, 1, 1]; s.left = 0; s.type = 0; s.blen = 0
        s.out = bytearray(); s.header = False; s.pad = False

    def chunk(s, data, size):
        b = Bits(data); out = s.out; end = len(out) + size
        if not s.header:
            if b.read(1):
                b.read(16); b.read(16)
            s.header = True
        while len(out) < end:
            if not s.left:
                if s.pad:
                    b.p += 1; s.pad = False
                s.type = b.read(3)
                s.blen = s.left = (b.read(16) << 8) | b.read(8)
                if s.type in (1, 2):
                    if s.type == 2:
                        s.align = table([b.read(3) for _ in range(8)])
                    read_lens(b, s.main, 0, 256)
                    read_lens(b, s.main, 256, s.nmain)
                    s.mt = table(s.main[:s.nmain])
                    read_lens(b, s.len, 0, 249)
                    s.lt = table(s.len[:249])
                elif s.type == 3:
                    if b.n == 0: b.peek(16)
                    b.buf = b.n = 0
                    s.R = list(struct.unpack_from('<III', b.d, b.p)); b.p += 12
                else:
                    raise ValueError('bad LZX block type %d' % s.type)
            run = min(s.left, end - len(out))
            start = len(out)
            if s.type == 3:
                out += b.d[b.p:b.p+run]; b.p += run
            else:
                R = s.R
                while len(out) - start < run:
                    m = dec(b, s.mt)
                    if m < 256:
                        out.append(m); continue
                    slot, n = divmod(m - 256, 8)
                    if n == 7: n += dec(b, s.lt)
                    n += 2
                    if slot == 0: off = R[0]
                    elif slot == 1: off = R[1]; R[1] = R[0]; R[0] = off
                    elif slot == 2: off = R[2]; R[2] = R[0]; R[0] = off
                    else:
                        e = EXTRA[slot]; off = BASE[slot] - 2
                        if s.type == 2 and e >= 3:
                            off += (b.read(e - 3) << 3) + dec(b, s.align)
                        else:
                            off += b.read(e)
                        R[2], R[1], R[0] = R[1], R[0], off
                    src = len(out) - off
                    if src < 0: raise ValueError('match before start of data')
                    for i in range(n): out.append(out[src + i])
            done = len(out) - start
            s.left -= done
            if s.left < 0: raise ValueError('block overrun')
            if not s.left and s.type == 3 and s.blen & 1: s.pad = True

def load_rsc(path):
    d = open(path, 'rb').read()
    if len(d) < 20 or d[:4] != b'\x05CSR':
        raise ValueError('not a big-endian (Xbox 360) RSC5 resource')
    flags, xmagic, clen = struct.unpack_from('>3I', d, 8)
    if xmagic >> 8 != 0x0FF512:
        raise ValueError('unknown compression header %08X' % xmagic)
    vsize = (flags & 0x7FF) << (((flags >> 11) & 0xF) + 8)
    psize = ((flags >> 15) & 0x7FF) << (((flags >> 26) & 0xF) + 8)
    lz, p = LZX(17), 20
    while p < 20 + clen and len(lz.out) < vsize + psize:
        if d[p] == 0xFF:
            u, c = struct.unpack_from('>HH', d, p + 1); p += 5
        else:
            u, c = 0x8000, struct.unpack_from('>H', d, p)[0]; p += 2
        lz.chunk(d[p:p+c], u); p += c
    if len(lz.out) != vsize + psize:
        raise ValueError('decompressed size mismatch')
    return bytes(lz.out[:vsize]), bytes(lz.out[vsize:])

FORMATS = {18: (b'DXT1', 8), 19: (b'DXT3', 16), 20: (b'DXT5', 16)}

def find_textures(v):
    def ptr(x):
        return x - 0x50000000 if 0x50000000 <= x < 0x50000000 + len(v) else None
    for o in range(0, len(v) - 0x28, 16):
        name, d3d = (ptr(x) for x in struct.unpack_from('>2I', v, o + 0x18))
        if name is None or d3d is None or d3d + 0x34 > len(v):
            continue
        w, h = struct.unpack_from('>2H', v, o + 0x20)
        fc = struct.unpack_from('>6I', v, d3d + 0x1C)
        if fc[0] & 3 != 2 or (fc[2] & 0x1FFF) + 1 != w or ((fc[2] >> 13) & 0x1FFF) + 1 != h:
            continue
        text = v[name:v.index(b'\0', name)].decode('ascii', 'replace')
        yield text, w, h, fc

def tiled_index(x, y, width, bpb):
    """Position (in blocks) of block x,y inside an Xbox 360 tiled surface."""
    aligned = (width + 31) & ~31
    lb = (bpb >> 2) + ((bpb >> 1) >> (bpb >> 2))
    macro = ((x >> 5) + (y >> 5) * (aligned >> 5)) << (lb + 7)
    micro = ((x & 7) + ((y & 6) << 2)) << lb
    off = macro + ((micro & ~15) << 1) + (micro & 15) + ((y & 8) << (3 + lb)) + ((y & 1) << 4)
    return (((off & ~511) << 3) + ((off & 448) << 2) + (off & 63) + ((y & 16) << 7)
            + (((((y & 8) >> 2) + (x >> 3)) & 3) << 6)) >> lb

def swap(data, endian):
    if endian == 0:
        return data
    unit = {1: 2, 2: 4}.get(endian)
    if not unit:
        raise ValueError('unsupported endian mode %d' % endian)
    out = bytearray(len(data))
    for i in range(unit):
        out[i::unit] = data[unit-1-i::unit]
    return bytes(out)

def texture_info(fc):
    fmt = fc[1] & 0x3F
    if fmt not in FORMATS:
        raise ValueError('unsupported GPU texture format %d' % fmt)
    return FORMATS[fmt] + ((fc[1] >> 6) & 3,)       # fourcc, block bytes, endian

def layout(w, h, fc):
    """For each mip level, yield the physical offset of every block in row order."""
    bpb = texture_info(fc)[1]
    tiled = fc[0] >> 31
    base = fc[1] & 0x0FFFF000          # relative to the physical segment
    mip_off = fc[5] & 0x0FFFF000
    packed = (fc[5] >> 11) & 1
    lw, lh = (w - 1).bit_length(), (h - 1).bit_length()
    for level in range(((fc[4] >> 6) & 0xF) + 1):
        bw = (max(1, w >> level) + 3) // 4
        bh = (max(1, h >> level) + 3) // 4
        x0 = y0 = 0
        in_tail = packed and min(lw, lh) <= 4 + level
        if level == 0:
            pitch = max(bw, ((fc[0] >> 22) & 0x1FF) * 32 // 4)
            off = base
        else:
            pitch = (((1 << max(lw - level, 0)) + 3) // 4 + 31) & ~31
            off = mip_off
        if in_tail:
            pm = level - max(min(lw, lh) - 4, 0)
            if pm >= 3:      # only occurs with non-square textures
                print('  note: stopped at mip %d (unsupported packed layout)' % level)
                return
            if lw > lh: y0 = (16 >> pm) // 4
            else:       x0 = (16 >> pm) // 4
        offsets = []
        for y in range(bh):
            for x in range(bw):
                i = (tiled_index(x + x0, y + y0, pitch, bpb) if tiled
                     else (y + y0) * pitch + x + x0)
                offsets.append(off + i * bpb)
        yield offsets
        if level and not in_tail:
            rows = (((1 << max(lh - level, 0)) + 3) // 4 + 31) & ~31
            mip_off += (pitch * rows * bpb + 4095) & ~4095

def convert_texture(phys, w, h, fc):
    fourcc, bpb, endian = texture_info(fc)
    result = []
    for offsets in layout(w, h, fc):
        if max(offsets) + bpb > len(phys):
            raise ValueError('texture data out of range')
        result.append(swap(b''.join(phys[o:o+bpb] for o in offsets), endian))
    count = len(result)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000 | (0x20000 if count > 1 else 0)
    caps = 0x1000 | (0x400008 if count > 1 else 0)
    hdr = struct.pack('<4s7I44x', b'DDS ', 124, flags, h, w, len(result[0]), 0, count)
    hdr += struct.pack('<2I4s5I', 32, 4, fourcc, 0, 0, 0, 0, 0)
    hdr += struct.pack('<5I', caps, 0, 0, 0, 0)
    return hdr + b''.join(result), fourcc.decode(), count

def convert_file(path, outdir):
    virt, phys = load_rsc(path)
    found = 0
    for name, w, h, fc in find_textures(virt):
        data, fourcc, mips = convert_texture(phys, w, h, fc)
        stem = os.path.basename(name.replace('\\', '/')).split(':')[-1]
        stem = os.path.splitext(stem)[0] or os.path.splitext(os.path.basename(path))[0]
        out = os.path.join(outdir or os.path.dirname(path) or '.', stem + '.dds')
        with open(out, 'wb') as f:
            f.write(data)
        print('%s -> %s  (%dx%d %s, %d mips)' % (path, out, w, h, fourcc, mips))
        found += 1
    if not found:
        raise ValueError('no texture found inside')

def main():
    ap = argparse.ArgumentParser(description='Convert MC:LA Xbox 360 .xshp textures to DDS')
    ap.add_argument('inputs', nargs='+')
    ap.add_argument('-o', '--outdir')
    args = ap.parse_args()
    if args.outdir:
        os.makedirs(args.outdir, exist_ok=True)
    files = []
    for i in args.inputs:
        if os.path.isdir(i):
            files += [os.path.join(r, n) for r, _, ns in os.walk(i)
                      for n in ns if n.lower().endswith('.xshp')]
        else:
            files.append(i)
    failed = 0
    for f in files:
        try:
            convert_file(f, args.outdir)
        except Exception as e:
            failed += 1
            print('%s: FAILED: %s' % (f, e), file=sys.stderr)
    sys.exit(1 if failed else 0)

if __name__ == '__main__':
    main()
