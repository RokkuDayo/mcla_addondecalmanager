#!/usr/bin/env python3
"""PNG/TGA -> Midnight Club: Los Angeles (Xbox 360) .xshp

Usage:  python png2xshp.py image.png [-n internal/name] [-f DXT1|DXT3|DXT5] [-o out.xshp]

Anything not given on the command line is asked for. The result goes to a
"converted" folder next to the image. Width and height become powers of two
(32 to 2048). No original .xshp is needed. Large images are halved until they
fit the memory the game's own vinyls use (--no-limit turns that off).
Needs Pillow (pip install pillow) and xshp2dds.py in the same folder.
"""
import argparse, heapq, os, struct, sys
try:
    from PIL import Image
except ImportError:
    sys.exit('Pillow is missing. Install it with:  python -m pip install pillow')
from xshp2dds import BASE, EXTRA, layout, swap

# ---------------------------------------------------------------- DXT blocks
def rgb565(c):
    r, g, b = ((c[0]*31 + 127)//255, (c[1]*63 + 127)//255, (c[2]*31 + 127)//255)
    return r << 11 | g << 5 | b

def expand(v):
    r, g, b = v >> 11, v >> 5 & 63, v & 31
    return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)

def dist(a, b):
    return (a[0]-b[0])**2 + (a[1]-b[1])**2 + (a[2]-b[2])**2

def colour_block(px, punch):
    """px: 16 RGBA tuples. punch: DXT1 with transparent pixels."""
    clear = [punch and p[3] < 128 for p in px]
    cols = [p[:3] for p, c in zip(px, clear) if not c] or [(0, 0, 0)]
    mean = [sum(c[i] for c in cols) / len(cols) for i in range(3)]
    axis = max(cols, key=lambda c: dist(c, mean))
    axis = [axis[i] - mean[i] for i in range(3)]
    dot = lambda c: sum(c[i] * axis[i] for i in range(3))
    a, b = rgb565(max(cols, key=dot)), rgb565(min(cols, key=dot))
    three = any(clear)
    if (a > b) == three:
        a, b = b, a
    p0, p1 = expand(a), expand(b)
    pal = [p0, p1]
    if a > b:
        pal += [tuple((2*x + y)//3 for x, y in zip(p0, p1)),
                tuple((x + 2*y)//3 for x, y in zip(p0, p1))]
    else:
        pal += [tuple((x + y)//2 for x, y in zip(p0, p1))]
    bits = 0
    for i, p in enumerate(px):
        k = 3 if clear[i] else min(range(len(pal)), key=lambda j: dist(p, pal[j]))
        bits |= k << 2*i
    return struct.pack('<HHI', a, b, bits)

def alpha_block(al):
    mid = [v for v in al if 0 < v < 255] or [0]
    best = None
    for a, b in ((max(al), min(al)), (min(mid), max(mid))):
        if a > b:       # 8 interpolated values
            pal = [a, b] + [((7-i)*a + i*b)//7 for i in range(1, 7)]
        else:           # 6 values plus exact 0 and 255
            pal = [a, b] + [((5-i)*a + i*b)//5 for i in range(1, 5)] + [0, 255]
        bits = err = 0
        for i, v in enumerate(al):
            k = min(range(8), key=lambda j: abs(pal[j] - v))
            bits |= k << 3*i
            err += (pal[k] - v) ** 2
        if best is None or err < best[0]:
            best = (err, bytes((a, b)) + bits.to_bytes(6, 'little'))
    return best[1]

def compress(img, fourcc):
    w, h = img.size
    data, out, cache = img.tobytes(), bytearray(), {}
    for by in range(0, h, 4):
        for bx in range(0, w, 4):
            raw = b''.join(data[o:o+4] for o in
                           (4*(min(by+y, h-1)*w + min(bx+x, w-1))
                            for y in range(4) for x in range(4)))
            if raw not in cache:
                px = [tuple(raw[i:i+4]) for i in range(0, 64, 4)]
                al = [p[3] for p in px]
                if fourcc == b'DXT1':
                    block = colour_block(px, True)
                elif fourcc == b'DXT3':
                    bits = sum((v*15 + 127)//255 << 4*i for i, v in enumerate(al))
                    block = bits.to_bytes(8, 'little') + colour_block(px, False)
                else:
                    block = alpha_block(al) + colour_block(px, False)
                cache[raw] = block
            out += cache[raw]
    return bytes(out)

# ---------------------------------------------------------------- LZX
class Writer:
    def __init__(s):
        s.out, s.buf, s.n = bytearray(), 0, 0
    def put(s, value, bits):
        s.buf = (s.buf << bits) | value; s.n += bits
        while s.n >= 16:
            s.n -= 16
            s.out += struct.pack('<H', (s.buf >> s.n) & 0xFFFF)
        s.buf &= (1 << s.n) - 1
    def finish(s):
        if s.n: s.put(0, 16 - s.n)
        return bytes(s.out)

def huff_lengths(freq, limit):
    freq = list(freq)
    used = [i for i, f in enumerate(freq) if f]
    if len(used) == 1:                      # a tree needs at least two codes
        freq[0 if used[0] else 1] = 1
    while True:
        lens = [0] * len(freq)
        heap = [(f, i, [i]) for i, f in enumerate(freq) if f]
        heapq.heapify(heap)
        while len(heap) > 1:
            a, b = heapq.heappop(heap), heapq.heappop(heap)
            for sym in a[2] + b[2]:
                lens[sym] += 1
            heapq.heappush(heap, (a[0]+b[0], min(a[1], b[1]), a[2]+b[2]))
        if max(lens) <= limit:
            return lens
        freq = [(f + 1) // 2 for f in freq]

def codes(lens):
    out, code = {}, 0
    for L in range(1, 17):
        for sym, l in enumerate(lens):
            if l == L:
                out[sym] = (code, L); code += 1
        code <<= 1
    return out

def write_lens(bw, old, new):
    """Send code lengths as deltas, using a small 'pretree'."""
    items, i = [], 0                        # (symbol, extra value, extra bits)
    while i < len(new):
        run = 0
        while i + run < len(new) and not new[i + run] and run < 51:
            run += 1
        if run >= 20:   items.append((18, run - 20, 5)); i += run
        elif run >= 4:  items.append((17, run - 4, 4)); i += run
        else:           items.append(((old[i] - new[i]) % 17, 0, 0)); i += 1
    freq = [0] * 20
    for sym, _, _ in items:
        freq[sym] += 1
    pre = huff_lengths(freq, 15)
    for l in pre:
        bw.put(l, 4)
    c = codes(pre)
    for sym, val, n in items:
        bw.put(*c[sym])
        if n: bw.put(val, n)

def lzx_compress(data):
    """Return a list of (uncompressed size, compressed bytes), one per 32K."""
    main_old, len_old = [0] * 528, [0] * 249
    R, heads, chunks = [1, 1, 1], {}, []
    max_off = (1 << 17) - 3
    for start in range(0, len(data), 0x8000):
        end = min(start + 0x8000, len(data))
        tokens, pos = [], start
        while pos < end:
            limit = min(257, end - pos)
            def match(src):
                n = 0
                while n < limit and data[src + n] == data[pos + n]:
                    n += 1
                return n
            best, off = 0, 0
            for r in R:                     # recently used offsets are cheap
                if r <= pos:
                    n = match(pos - r)
                    if n > best: best, off = n, r
            if best < limit:
                for src in reversed(heads.get(data[pos:pos+3], ())):
                    if pos - src > max_off: break
                    n = match(src)
                    if n > best + 1 or (not best and n >= 3):
                        best, off = n, pos - src
                        if n == limit: break
            step = best if best >= 3 or (best == 2 and off in R) else 1
            if step == 1:
                tokens.append((data[pos], None, None))
            else:
                if off == R[0]:   slot, extra = 0, None
                elif off == R[1]: slot, extra = 1, None; R[0], R[1] = R[1], R[0]
                elif off == R[2]: slot, extra = 2, None; R[0], R[2] = R[2], R[0]
                else:
                    f = off + 2
                    slot = next(i for i in range(33, 2, -1) if BASE[i] <= f)
                    extra = (f - BASE[slot], EXTRA[slot])
                    R = [off, R[0], R[1]]
                length = step - 2
                sym = 256 + slot * 8 + min(length, 7)
                tokens.append((sym, length - 7 if length >= 7 else None, extra))
            for p in range(pos, pos + step):
                lst = heads.setdefault(data[p:p+3], [])
                lst.append(p)
                if len(lst) > 32: del lst[0]
            pos += step
        mf, lf = [0] * 528, [0] * 249
        for sym, ls, _ in tokens:
            mf[sym] += 1
            if ls is not None: lf[ls] += 1
        ml = huff_lengths(mf, 16)
        ll = huff_lengths(lf, 16) if any(lf) else [0] * 249
        bw, size = Writer(), end - start
        if not start:
            bw.put(0, 1)                    # no x86 call translation
        bw.put(1, 3)                        # verbatim block
        bw.put(size >> 8, 16); bw.put(size & 255, 8)
        write_lens(bw, main_old[:256], ml[:256])
        write_lens(bw, main_old[256:], ml[256:])
        write_lens(bw, len_old, ll)
        main_old, len_old = ml, ll
        mc, lc = codes(ml), codes(ll)
        for sym, ls, extra in tokens:
            bw.put(*mc[sym])
            if ls is not None: bw.put(*lc[ls])
            if extra and extra[1]: bw.put(*extra)
        chunks.append((size, bw.finish()))
    return chunks

# ---------------------------------------------------------------- build
GPU_FORMAT = {'DXT1': (18, 8), 'DXT3': (19, 16), 'DXT5': (20, 16)}
NAME_PREFIX = 'vehicle/shared_vinyl/bitmap/'

def align(n, a):
    return (n + a - 1) // a * a

def make_resource(name, w, h, fmt):
    """Build the header, metadata segment and empty pixel segment."""
    code, bpb = GPU_FORMAT[fmt]
    lw, lh = w.bit_length() - 1, h.bit_length() - 1
    levels = min(lw, lh) - 1                        # down to 4 pixels

    def surface(tw, th):                            # bytes used by one tiled level
        return align(align((tw+3)//4, 32) * align((th+3)//4, 32) * bpb, 4096)

    base_size = surface(w, h)
    total = base_size
    for level in range(1, levels):
        if min(lw, lh) <= 4 + level:
            total += surface(w >> level, h >> level)    # one tail holds the rest
            break
        total += surface(w >> level, h >> level)

    # The largest level must fit inside one memory page, or the game shows noise.
    shift = max(4, base_size.bit_length() - 9)
    pages = align(total, 256 << shift) // (256 << shift)
    psize = pages * (256 << shift)
    flags = 0xC0000000 | shift << 26 | pages << 15 | 16     # 16 x 256 byte metadata

    pitch = align((w+3)//4, 32) * 4
    fetch = (0x80000002 | (pitch // 32) << 22,      # tiled, pitch
             0x60000000 | 1 << 6 | code,            # address, 8-in-16 swap, format
             (w - 1) | (h - 1) << 13,
             0x00000D10,                            # channel order, filtering
             (levels - 1) << 6,
             (0x60000000 + base_size) | 1 << 11 | 1 << 9)           # mips, packed tail, 2D

    virt = bytearray(b'\xcd' * 4096)
    def put(off, *words):
        struct.pack_into('>%dI' % len(words), virt, off, *words)
    put(0x000, 0x40CC5600, 0x50000010, 0x50000220)
    put(0x010, 0)
    put(0x220, 0x948A5400, 0, 1, 0, 0, 0, 0x500002A0, 0x50000260)
    put(0x240, w << 16 | h, levels, 0x3F800000, 0x3F800000, 0x3F800000, 0, 0, 0)
    put(0x260, 0x00200003, 1, 0, 0, 0, 0xFFFF0000, 0xFFFF0000, *fetch)
    text = name.encode('ascii') + b'\0'
    virt[0x2A0:0x2A0 + len(text)] = text
    header = struct.pack('>4I', 0x05435352, 1, flags, 0x0FF512EF)
    return header, bytes(virt), bytes(psize), fetch

def nearest_size(n):
    return min((1 << i for i in range(5, 12)), key=lambda p: abs(p - n))

MAX_PIXEL_BYTES = 384 * 1024      # what 512x512 and 1024x256 DXT5 vinyls use

def build(image_path, name, fmt, out_path, limit=True):
    img = Image.open(image_path).convert('RGBA')
    w, h = nearest_size(img.width), nearest_size(img.height)
    while limit and len(make_resource(name, w, h, fmt)[2]) > MAX_PIXEL_BYTES:
        w, h = w // 2, h // 2
    if img.size != (w, h):
        print('  note: resizing %dx%d -> %dx%d' % (img.size + (w, h)))
        img = img.resize((w, h), Image.LANCZOS)
    if fmt == 'DXT1' and img.getextrema()[3][0] < 255:
        print('  note: DXT1 only keeps on/off transparency; use DXT5 for soft edges')

    header, virt, phys, fc = make_resource(name, w, h, fmt)
    new = bytearray(phys)
    bpb = GPU_FORMAT[fmt][1]
    print('  converting, large images can take a while...')
    for level, offsets in enumerate(layout(w, h, fc)):
        size = (max(1, w >> level), max(1, h >> level))
        mip = img if not level else Image.merge(   # filter channels separately so
            'RGBA', [c.resize(size, Image.BOX)     # colour under alpha=0 is kept
                     for c in img.split()])
        blocks = swap(compress(mip, fmt.encode()), 1)
        for i, o in enumerate(offsets):
            new[o:o+bpb] = blocks[i*bpb:(i+1)*bpb]

    body = bytearray()
    for size, comp in lzx_compress(virt + bytes(new)):
        if size == 0x8000:
            body += struct.pack('>H', len(comp))
        else:
            body += struct.pack('>BHH', 0xFF, size, len(comp))
        body += comp
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, 'wb') as f:
        f.write(header + struct.pack('>I', len(body)) + body)

def ask(question, default):
    try:
        return input('  %s [%s]: ' % (question, default)).strip() or default
    except EOFError:
        print()
        return default

def main():
    ap = argparse.ArgumentParser(description='Convert PNG/TGA to MC:LA .xshp')
    ap.add_argument('image')
    ap.add_argument('-n', '--name', help='internal texture name')
    ap.add_argument('-f', '--format', type=str.upper, choices=GPU_FORMAT)
    ap.add_argument('-o', '--output')
    ap.add_argument('--no-limit', action='store_true',
                    help='allow textures larger than the game\'s vinyls')
    args = ap.parse_args()
    if not os.path.isfile(args.image):
        sys.exit('Image not found: %s' % args.image)
    folder = os.path.dirname(os.path.abspath(args.image))
    stem = os.path.splitext(os.path.basename(args.image))[0]
    print(os.path.basename(args.image))

    name = args.name or ask('Internal name', NAME_PREFIX + stem)
    while not (name.isascii() and 0 < len(name) <= 255):
        if args.name:
            sys.exit('The name must be 1-255 plain ASCII characters.')
        name = ask('Use 1-255 plain ASCII characters', 'texture')
    fmt = args.format or ask('Format: DXT1, DXT3 or DXT5', 'DXT5').upper()
    while fmt not in GPU_FORMAT:
        fmt = ask('Please type DXT1, DXT3 or DXT5', 'DXT5').upper()

    out = args.output or os.path.join(folder, 'converted', stem + '.xshp')
    try:
        build(args.image, name, fmt, out, not args.no_limit)
    except Exception as e:
        sys.exit('FAILED: %s' % e)
    print('%s -> %s' % (args.image, out))

if __name__ == '__main__':
    main()
