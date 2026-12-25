#!/usr/bin/env python3
"""MC:LA Decal Manager for LARecomp mods.

Adds, edits and deletes custom vinyls without touching the game's own ones.
Needs Pillow, plus png2xshp.py and xshp2dds.py in the same folder.
"""
import io, json, os, queue, re, shutil, struct, sys, tempfile, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

try:
    from PIL import Image, ImageDraw, ImageTk
    import png2xshp
    from xshp2dds import convert_texture, find_textures, layout, load_rsc, swap
except ImportError as e:
    root = tk.Tk(); root.withdraw()
    messagebox.showerror('Decal Manager', '%s\n\nInstall Pillow with:\n  python -m pip install pillow\n'
                         'and keep png2xshp.py and xshp2dds.py next to this file.' % e)
    sys.exit(1)

# name in vinyl_shapes.list: (label, name in vinyls.sc.xml, number of vanilla decals)
CATEGORIES = {
    'animal': ('Animal', 'VE_Animal', 38),       'auto': ('Auto', 'VE_Auto', 21),
    'fades': ('Fades', 'VE_Fades', 28),          'flame': ('Flames', 'VE_Flames', 29),
    'flourish': ('Flourish', 'VE_Flourish', 39), 'hell': ('Hell', 'VE_Hell', 40),
    'icon': ('Icons', 'VE_Icon', 53),            'mftrtxt': ('Manufacturer text', 'VE_MftrTxt', 61),
    'shape': ('Shapes', 'VE_Shape', 26),         'stripes': ('Stripes', 'VE_Stripes', 23),
    'tattoo': ('Tattoo', 'VE_Tattoo', 22),       'tears': ('Tears', 'VE_Tears', 25),
    'techno': ('Techno', 'VE_Techno', 20),       'tribal': ('Tribal', 'VE_Tribal', 20),
    'urban': ('Urban', 'VE_Urban', 26),          'weapons': ('Weapons', 'VE_Weapons', 23),
    'ammftr': ('Aftermarket', 'VE_amMftr', 63),  'fnt_bayer': ('Font: Bayer', 'VE_fontBayer', 62),
    'fnt_railway': ('Font: Railway', 'VE_fontRailway', 62),
    'fnt_space': ('Font: Space', 'VE_fontSpace', 64),
    'fnt_simchimp': ('Font: SimChimp', 'VE_fontSimChimp', 62),
    'fnt_sdblack': ('Font: SD Black', 'VE_fontSDBlack', 62),
}
SHAPES = 'files/tune/vehicle/vinyl_shapes.list'
ASPECT = 'files/resources/vinyls/vinyl_aspect_ratios.list'
MENU = 'files/tune/ui/garage/vinyls.sc.xml'
BITMAPS = 'files/resources/vinyls/bitmap'
THUMBS = 'files/resources/ui/textures/garage/dyn_vinyls'
STREAMABLES = 'files/resources/ui/textures/streamables.xlist'
PICTURES = 'files/resources/ui/textures/'
# the folder of the EXE when packaged, of this script otherwise
APP_DIR = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, '_MEIPASS', APP_DIR))     # files packed into the EXE
VERSION = '1.3'
MOD_TOML = ('title = "Add-on Decals"\r\n'
            'description = "Custom vinyls added with Decal Manager."\r\n'
            'author = "Decal Manager"\r\n'
            'version = "1.0"\r\n')
CONFIG = Path.home() / '.mcla_decal_manager.json'
MAX_SIDE = 1024
MARGIN = 2               # clear pixels kept around the artwork
FORMATS = ('DXT5', 'DXT1', 'DXT3')
ASPECTS = {'Auto': None, 'Square (1)': '1', 'Wide (0)': '0'}


# ------------------------------------------------------------------ images
def next_pow2(n):
    p = 32
    while p < n:
        p *= 2
    return p


def pad(img, w, h):
    canvas = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    canvas.paste(img, ((w - img.width) // 2, (h - img.height) // 2))
    return canvas


def prepare_texture(img):
    """Images whose sides are already powers of two are not cropped or padded, only
    scaled down evenly if a side is over MAX_SIDE. Others are cropped to the visible pixels, given a clear MARGIN and
    expanded to powers of two, at most MAX_SIDE."""
    img = img.convert('RGBA')
    shrink = max(1, max(img.size) // MAX_SIDE)
    if all(n == next_pow2(n) and n // shrink >= 32 for n in img.size):
        if shrink > 1:
            img = img.resize((img.width // shrink, img.height // shrink), Image.LANCZOS)
        return img
    box = img.getchannel('A').getbbox()         # None if fully transparent
    if box:
        img = img.crop(box)
    # The power of two is chosen from the artwork alone, so that the margin never
    # doubles a side (512 stays 512); the artwork shrinks by a few pixels instead.
    room = [min(next_pow2(n), MAX_SIDE) - 2 * MARGIN for n in img.size]
    scale = min(1, room[0] / img.width, room[1] / img.height)
    if scale < 1:
        size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        img = img.resize(size, Image.LANCZOS)
    return pad(img, next_pow2(img.width + 2 * MARGIN), next_pow2(img.height + 2 * MARGIN))


def file_size(path):
    if not path.is_file():
        return '—'
    kb = path.stat().st_size / 1024
    return f'{kb:.0f} KB' if kb >= 100 else f'{kb:.1f} KB'


def name_hash(text):
    h = 0
    for c in text.lower().encode('ascii'):
        h = (h + c) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


def write_thumbnail(img, name, path):
    """64x64 DXT5 texture dictionary. `name` is the full internal name."""
    img = img.convert('RGBA')
    side = next_pow2(max(img.size))
    img = pad(img, side, side).resize((64, 64), Image.LANCZOS)
    fetch = (0x81000002, 0x60000054, 63 | 63 << 13, 0x00000D10, 0, 0x200)
    phys = bytearray(16384)
    blocks = swap(png2xshp.compress(img, b'DXT5'), 1)
    for i, o in enumerate(next(layout(64, 64, fetch))):
        phys[o:o+16] = blocks[i*16:(i+1)*16]

    text = name.encode('ascii') + b'\0'
    hashes = png2xshp.align(0x2B0 + len(text), 16)
    virt = bytearray(b'\xcd' * 4096)

    def put(off, *words):
        struct.pack_into('>%dI' % len(words), virt, off, *words)

    put(0x000, 0x44365500, 0x50000020, 0, 1,
        0x50000000 + hashes, 0x00010001, 0x50000000 + hashes + 16, 0x00010001)
    put(0x020, 0)
    put(0x230, 0x14415800, 0, 1, 0, 0, 0, 0x500002B0, 0x50000270)
    put(0x250, 64 << 16 | 64, 1, 0x3F800000, 0x3F800000, 0x3F800000, 0, 0, 0)
    put(0x270, 0x00200003, 1, 0, 0, 0, 0xFFFF0000, 0xFFFF0000, *fetch)
    virt[0x2B0:0x2B0 + len(text)] = text
    put(hashes, name_hash(name))
    put(hashes + 16, 0x50000230)

    body = bytearray()
    for size, comp in png2xshp.lzx_compress(bytes(virt) + bytes(phys)):
        if size == 0x8000:
            body += struct.pack('>H', len(comp))
        else:
            body += struct.pack('>BHH', 0xFF, size, len(comp))
        body += comp
    header = struct.pack('>4I', 0x05435352, 9, 0xC8080010, 0x0FF512EF)
    path.write_bytes(header + struct.pack('>I', len(body)) + body)


def read_texture(path):
    """(PIL image, format, internal name) of the first texture in a resource."""
    virt, phys = load_rsc(str(path))
    for name, w, h, fc in find_textures(virt):
        dds, fmt, _ = convert_texture(phys, w, h, fc)
        return Image.open(io.BytesIO(dds)).convert('RGBA'), fmt, name
    raise ValueError('no texture in %s' % path.name)


# ------------------------------------------------------------------ mod
def block_re(category):
    return re.compile(r'(?m)^(%s[ \t]*\r?\n\{[ \t]*\r?\n)(.*?)(^\})' % category, re.S)


def menu_re(view):
    return re.compile(r'(<include src="elements/vinyl/Shape\.sc" arg="\d+,\d+,\d+,)(\d+)'
                      r"(,\d+,'%s'\")" % view)


class NoVinylMod(ValueError):
    pass


def packed_originals():
    """The folder holding all three game files: beside the app first, then inside
    the EXE. None if neither has them."""
    for folder in (APP_DIR, BUNDLE_DIR):
        if all((folder / Path(rel).name).is_file() for rel in (SHAPES, ASPECT, MENU)):
            return folder
    return None


def create_mod(folder, originals):
    """Make a new vinyl mod from the game's own three files, found anywhere under
    `originals`. Existing files are never overwritten. Returns the mod's path."""
    folder = Path(folder)
    if (folder / 'mod.toml').is_file() and folder.name != 'custom_vinyls':
        folder = folder.parent                      # another mod was picked
    root = folder if folder.name == 'custom_vinyls' else folder / 'custom_vinyls'

    files = {}
    for rel in (SHAPES, ASPECT, MENU):
        name = Path(rel).name
        found = [Path(originals) / name]            # directly there, else search below
        if not found[0].is_file():
            found = sorted(p for p in Path(originals).rglob('*')
                           if p.is_file() and p.name.lower() == name)
        if not found:
            raise ValueError('%s was not found in that folder.' % name)
        if len({p.read_bytes() for p in found}) > 1:
            raise ValueError('There are different copies of %s in that folder. Keep only '
                             'the game\'s original.' % name)
        files[rel] = found[0].read_bytes()

    # they must be the unmodified originals, or added decals would count as vanilla
    shapes = files[SHAPES].decode('latin-1')
    aspect = files[ASPECT].decode('latin-1')
    menu = files[MENU].decode('latin-1')
    for cat, (label, view, vanilla) in CATEGORIES.items():
        s, a, m = (block_re(cat).search(shapes), block_re(cat).search(aspect),
                   menu_re(view).search(menu))
        if not (s and a and m):
            raise ValueError('Category "%s" is missing from those files.' % label)
        if len(s.group(2).split()) - 1 != vanilla or int(m.group(2)) != vanilla:
            raise ValueError('"%s" does not have the game\'s %d entries. Use unmodified '
                             'files from the game.' % (label, vanilla))

    for rel, data in files.items():
        path = root / rel
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if not (root / 'mod.toml').is_file():
        (root / 'mod.toml').write_bytes(MOD_TOML.encode('ascii'))
    return root


def find_mod(folder):
    """Accept the mod itself, or the mods folder that holds it."""
    folder = Path(folder)
    if (folder / SHAPES).is_file():
        return folder
    found = sorted(p for p in folder.glob('*') if (p / SHAPES).is_file())
    for p in found:
        if p.name == 'custom_vinyls':
            return p
    if len(found) == 1:
        return found[0]
    if found:
        raise ValueError('Several mods there change the vinyl list. Pick one of them:\n'
                         + '\n'.join(p.name for p in found))
    raise NoVinylMod('No vinyl mod found there.\n\nChoose your LARecomp mods folder or the '
                     'vinyl mod inside it. The mod must contain:\n  %s\n  %s\n  %s'
                     % (SHAPES, ASPECT, MENU))


class Mod:
    def __init__(self, folder):
        self.root = find_mod(folder)
        missing = [f for f in (SHAPES, ASPECT, MENU) if not (self.root / f).is_file()]
        if missing:
            raise ValueError('The mod is missing:\n' + '\n'.join(missing))
        self.data = self.root / '_manager'
        self.state = {'decals': {}, 'thumb_folders': {}}
        if (self.data / 'manager.json').is_file():
            self.state.update(json.loads((self.data / 'manager.json').read_text('utf-8')))
        self.load()

    def read(self, rel):
        return (self.root / rel).read_bytes().decode('latin-1')

    def load(self):
        shapes, aspect, menu = self.read(SHAPES), self.read(ASPECT), self.read(MENU)
        self.names, self.flags = {}, {}
        for cat, (label, view, vanilla) in CATEGORIES.items():
            s, a = block_re(cat).search(shapes), block_re(cat).search(aspect)
            if not (s and a and menu_re(view).search(menu)):
                raise ValueError('Category "%s" is missing from one of the mod files.' % label)
            names = s.group(2).split()[1:]
            if len(names) < vanilla:
                raise ValueError('"%s" has %d entries but the game has %d. Restore the original '
                                 'list first.' % (label, len(names), vanilla))
            flags = a.group(2).split()[:len(names)]
            self.names[cat] = names
            self.flags[cat] = flags + ['1'] * (len(names) - len(flags))

    def custom(self, cat):
        return self.names[cat][CATEGORIES[cat][2]:]

    def check_custom(self, cat, name):
        if name not in self.custom(cat) or any(
                name in n[:CATEGORIES[c][2]] for c, n in self.names.items()):
            raise ValueError('%s is a vanilla decal and cannot be changed.' % name)

    def new_name(self, cat):
        used = {n.lower() for names in self.names.values() for n in names}
        numbered = re.compile(r'vnyl_%s_(\d+)$' % cat)
        series = self.names[cat][0] == 'vnyl_%s_00' % cat      # not e.g. "mftrtxt_302"
        nums = [int(m.group(1)) for m in map(numbered.match, self.names[cat]) if m] if series else []
        # categories with word names (fonts, brands) get their own series
        pattern = 'vnyl_%s_%02d' if nums else 'vnyl_%s_custom_%02d'
        i = max(nums, default=-1) + 1
        while pattern % (cat, i) in used:
            i += 1
        return pattern % (cat, i)

    def thumb_folder(self, cat):
        return self.state['thumb_folders'].get(cat, cat)

    def xshp(self, name):
        return self.root / BITMAPS / (name + '.xshp')

    def xtd(self, cat, name):
        return self.root / THUMBS / self.thumb_folder(cat) / (name + '.xtd')

    def thumb_name(self, cat, name):
        # Always derived from the file name, so the two can never disagree.
        return 'garage/dyn_vinyls/%s/%s.dds' % (self.thumb_folder(cat), name)

    def source(self, name):
        saved = self.data / 'sources' / (name + '.png')
        if saved.is_file():
            with Image.open(saved) as im:
                return im.convert('RGBA')
        return read_texture(self.xshp(name))[0]

    def status(self, cat, name):
        if not self.xshp(name).is_file():
            return 'texture missing'
        if not self.xtd(cat, name).is_file():
            return 'thumbnail missing'
        try:
            virt = load_rsc(str(self.xtd(cat, name)))[0]
            internal = next(find_textures(virt))[0]
        except Exception:
            return 'thumbnail unreadable'
        return 'OK' if internal == self.thumb_name(cat, name) else 'thumbnail name wrong'

    # -- streamables.xlist: the game only loads a garage picture that is named in it
    def base_list(self):
        """The game's own list, kept inside the mod once it has been found."""
        saved = self.data / 'streamables.base.xlist'
        if saved.is_file():
            return saved
        # a file beside the app wins, then the mod's own, then the packed-in copy
        for path in (APP_DIR / 'streamables.xlist', self.root / STREAMABLES,
                     BUNDLE_DIR / 'streamables.xlist'):
            if path.is_file():
                self.set_base_list(path)
                return saved
        return None

    def set_base_list(self, path):
        data = Path(path).read_bytes()
        if rb'garage\dyn_vinyls\animal\vnyl_animal_00' not in data or b'}' not in data:
            raise ValueError('That is not the game\'s streamables.xlist.')
        self.data.mkdir(exist_ok=True)
        (self.data / 'streamables.base.xlist').write_bytes(data)

    def sync_streamables(self):
        """Write the mod's list: the game's, plus every new picture. Returns how
        many names were added, or None when the game's list is not available."""
        base = self.base_list()
        if not base:
            return None
        lines = base.read_bytes().decode('latin-1').splitlines()
        close = max(i for i, l in enumerate(lines) if l.strip().startswith('}'))
        ours = {n.lower() for n in self.state.get('listed', [])}
        head = [l for l in lines[:close] if l.strip().lower() not in ours]
        listed = {l.strip().lower() for l in head}

        # A mod that ships this file stops the loader adding other mods' pictures
        # itself, so collect those from the neighbouring mods too.
        wanted = []
        others = [p for p in self.root.parent.glob('*') if p != self.root and (p / 'mod.toml').is_file()]
        for mod in [self.root] + sorted(others):
            for folder in ('garage/dyn_vinyls', 'garage/dyntextures'):
                for xtd in sorted((mod / PICTURES / folder).rglob('*.xtd')):
                    rel = xtd.relative_to(mod / PICTURES).with_suffix('')
                    wanted.append('\\'.join(rel.parts))
            theirs = mod / STREAMABLES
            if mod != self.root and theirs.is_file():
                wanted += [l.strip() for l in theirs.read_bytes().decode('latin-1').splitlines()
                           if '\\' in l]
        new = []
        for name in wanted:
            if name.lower() not in listed:
                listed.add(name.lower())
                new.append(name)

        path = self.root / STREAMABLES
        if new:
            text = ''.join(l + '\r\n' for l in head + [n + ' ' for n in new] + lines[close:])
            data = text.encode('latin-1')
            if not path.is_file() or path.read_bytes() != data:
                self.replace_file(path, data)
        elif path.is_file() and ours:
            path.unlink()                        # nothing new left to list
        self.state['listed'] = new
        self.save_state()
        return len(new)

    # -- writing
    def replace_file(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():                       # keep the very first version
            backup = self.data / 'backup' / path.relative_to(self.root)
            if not backup.exists():
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, backup)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def save_lists(self):
        shapes, aspect, menu = self.read(SHAPES), self.read(ASPECT), self.read(MENU)
        for cat, (_, view, vanilla) in CATEGORIES.items():
            names, flags = self.names[cat], self.flags[cat]
            old = block_re(cat).search(shapes).group(2).split()
            if old[1:] == names and old[0] == str(len(names)) \
                    and menu_re(view).search(menu).group(2) == str(len(names)):
                continue                         # untouched categories stay byte-identical
            body = '%d\r\n' % len(names) + ''.join('\t%s\r\n' % n for n in names)
            shapes = block_re(cat).sub(lambda m: m[1] + body + m[3], shapes, count=1)
            body = ''.join('\t%s \r\n' % f for f in flags)
            aspect = block_re(cat).sub(lambda m: m[1] + body + m[3], aspect, count=1)
            menu = menu_re(view).sub(lambda m: m[1] + str(len(names)) + m[3], menu)
        for rel, text in ((SHAPES, shapes), (ASPECT, aspect), (MENU, menu)):
            data = text.encode('latin-1')
            if data != (self.root / rel).read_bytes():
                self.replace_file(self.root / rel, data)

    def save_state(self):
        self.data.mkdir(exist_ok=True)
        (self.data / 'manager.json').write_text(json.dumps(self.state, indent=2), 'utf-8')

    def build(self, cat, name, img, fmt):
        """Generate both files. Nothing in the mod changes unless both succeed."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            tex = prepare_texture(img)
            tex.save(tmp / 'in.png')
            png2xshp.build(str(tmp / 'in.png'), 'vehicle/shared_vinyl/bitmap/' + name,
                           fmt, str(tmp / 'out.xshp'), limit=False)
            write_thumbnail(tex, self.thumb_name(cat, name), tmp / 'out.xtd')
            self.replace_file(self.xshp(name), (tmp / 'out.xshp').read_bytes())
            self.replace_file(self.xtd(cat, name), (tmp / 'out.xtd').read_bytes())
        (self.data / 'sources').mkdir(parents=True, exist_ok=True)
        img.save(self.data / 'sources' / (name + '.png'))
        return tex.size

    def add(self, cat, image_path, fmt, aspect=None):
        with Image.open(image_path) as im:
            img = im.convert('RGBA')
        self.load()
        name = self.new_name(cat)
        w, h = self.build(cat, name, img, fmt)
        self.names[cat].append(name)
        self.flags[cat].append(aspect or ('1' if w == h else '0'))
        self.state['decals'][name] = {'format': fmt, 'aspect': aspect}
        self.save_lists()
        self.save_state()
        self.sync_streamables()
        return name

    def edit(self, cat, name, image_path, fmt, aspect=None):
        self.load()
        self.check_custom(cat, name)
        if image_path:
            with Image.open(image_path) as im:
                img = im.convert('RGBA')
        else:
            img = self.source(name)
        w, h = self.build(cat, name, img, fmt)
        self.flags[cat][self.names[cat].index(name)] = aspect or ('1' if w == h else '0')
        self.state['decals'][name] = {'format': fmt, 'aspect': aspect}
        # the flag may change without the names changing, so write it directly
        text = self.read(ASPECT)
        body = ''.join('\t%s \r\n' % f for f in self.flags[cat])
        text = block_re(cat).sub(lambda m: m[1] + body + m[3], text, count=1)
        self.replace_file(self.root / ASPECT, text.encode('latin-1'))
        self.save_lists()
        self.save_state()
        self.sync_streamables()

    def delete(self, cat, name):
        self.load()
        self.check_custom(cat, name)
        i = self.names[cat].index(name)
        del self.names[cat][i], self.flags[cat][i]
        self.save_lists()
        for path in (self.xshp(name), self.xtd(cat, name),
                     self.data / 'sources' / (name + '.png')):
            if path.is_file():
                path.unlink()
        self.state['decals'].pop(name, None)
        self.save_state()
        self.sync_streamables()


# ------------------------------------------------------------------ GUI
def enable_dpi_awareness():
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def checkerboard(img, box=288, light=False):
    img = img.copy()
    img.thumbnail((box, box), Image.LANCZOS)
    c1 = (230, 232, 236, 255) if light else (58, 58, 64, 255)
    c2 = (205, 209, 216, 255) if light else (84, 84, 92, 255)
    bg = Image.new('RGBA', (box, box), c1)
    draw = ImageDraw.Draw(bg)
    step = max(8, round(box / 18))
    for y in range(0, box, step):
        for x in range((y // step % 2) * step, box, step * 2):
            draw.rectangle((x, y, x + step - 1, y + step - 1), fill=c2)
    bg.alpha_composite(img, ((box - img.width) // 2, (box - img.height) // 2))
    return ImageTk.PhotoImage(bg)


class App(tk.Tk):
    def __init__(self):
        enable_dpi_awareness()
        super().__init__()
        self._scale = min(max(1.0, self.winfo_fpixels('1i') / 96.0), 2.0)
        self.preview_box = self.px(288)

        self.title('MC:LA Decal Manager ' + VERSION)
        w = min(self.px(1160), self.winfo_screenwidth() - 40)
        h = min(self.px(640), self.winfo_screenheight() - 80)
        self.geometry(f'{w}x{h}')
        self.minsize(min(self.px(1052), w), min(self.px(590), h))
        self.protocol('WM_DELETE_WINDOW', self.on_close)

        self.mod = None
        self.jobs = queue.Queue()
        self.busy = False
        self.photo = None
        self.current_img = None
        self._last_cat = None
        self._last_decal = None

        self.setup_style()
        self.build_ui()

        try:
            saved = json.loads(CONFIG.read_text('utf-8')).get('mod_folder', '')
        except (OSError, ValueError):
            saved = ''
        self.folder.set(saved)
        if saved:
            self.after(50, self.open_mod)

    def px(self, value):
        return round(value * self._scale)

    def setup_style(self):
        style = ttk.Style(self)
        if 'vista' in style.theme_names():
            style.theme_use('vista')
        elif 'clam' in style.theme_names():
            style.theme_use('clam')

        self.base_font = tkfont.nametofont('TkDefaultFont')
        self.bold_font = self.base_font.copy()
        self.bold_font.configure(weight='bold')
        self.small_font = self.base_font.copy()
        base_size = self.base_font.cget('size')
        if base_size > 0:
            self.small_font.configure(size=max(7, base_size - 1))
        else:
            self.small_font.configure(size=base_size + 1)

        row_h = self.base_font.metrics('linespace') + self.px(8)
        style.configure('Treeview', rowheight=row_h)
        style.configure('TButton', padding=(self.px(10), self.px(4)))
        style.configure('Heading.TLabel', font=self.bold_font)
        style.configure('Muted.TLabel', foreground='#5f6672', font=self.small_font)
        style.configure('Warn.TLabel', foreground='#b91c1c')
        style.configure('TLabelframe.Label', font=self.bold_font)

    def build_ui(self):
        pad = self.px(10)

        # -- top bar
        top = ttk.Frame(self, padding=(pad, pad, pad, self.px(8)))
        top.pack(fill='x')
        ttk.Label(top, text='LARecomp mod folder:').pack(side='left')
        self.folder = tk.StringVar()
        self.folder_entry = ttk.Entry(top, textvariable=self.folder)
        self.folder_entry.pack(side='left', fill='x', expand=True, padx=self.px(8))
        self.folder_entry.bind('<Return>', lambda e: self.open_mod())
        self.browse_btn = ttk.Button(top, text='Browse…', command=self.browse)
        self.browse_btn.pack(side='left')
        self.reload_btn = ttk.Button(top, text='Reload', command=self.open_mod)
        self.reload_btn.pack(side='left', padx=(self.px(6), 0))

        ttk.Separator(self, orient='horizontal').pack(fill='x')

        # -- status bar (packed before main so it never clips on resize)
        ttk.Separator(self, orient='horizontal').pack(side='bottom', fill='x')
        status_bar = ttk.Frame(self, padding=(pad, self.px(4)))
        status_bar.pack(side='bottom', fill='x')
        self.status = tk.StringVar(value='Choose your mod folder to begin.')
        self.status_label = ttk.Label(status_bar, textvariable=self.status, anchor='w')
        self.status_label.pack(side='left', fill='x', expand=True)
        self.progress = ttk.Progressbar(status_bar, mode='indeterminate', length=self.px(130))

        # -- main 3-column layout
        main = ttk.Frame(self, padding=pad)
        main.pack(fill='both', expand=True)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # left: categories
        cats_frame = ttk.Frame(main)
        cats_frame.grid(row=0, column=0, sticky='ns')
        cats_frame.rowconfigure(0, weight=1)
        self.cats = ttk.Treeview(
            cats_frame, columns=('count',), show='tree headings', selectmode='browse'
        )
        self.cats.heading('#0', text='Category', anchor='w')
        self.cats.column('#0', width=self.px(158), minwidth=self.px(120), stretch=False)
        self.cats.heading('count', text='Custom', anchor='e')
        self.cats.column('count', width=self.px(60), minwidth=self.px(52), anchor='e', stretch=False)
        self.cats.tag_configure('empty', foreground='#6b7280')
        cats_scroll = ttk.Scrollbar(cats_frame, orient='vertical', command=self.cats.yview)
        self.cats.configure(yscrollcommand=cats_scroll.set)
        self.cats.grid(row=0, column=0, sticky='ns')
        cats_scroll.grid(row=0, column=1, sticky='ns')
        self.cats.bind('<<TreeviewSelect>>', self.on_cat_select)

        # middle: decals + action bar
        mid = ttk.Frame(main, padding=(pad, 0))
        mid.grid(row=0, column=1, sticky='nsew')
        mid.columnconfigure(0, weight=1)
        mid.rowconfigure(1, weight=1)

        mid_hdr = ttk.Frame(mid)
        mid_hdr.grid(row=0, column=0, sticky='ew', pady=(0, self.px(6)))
        self.cat_title = tk.StringVar(value='Custom decals')
        ttk.Label(mid_hdr, textvariable=self.cat_title, style='Heading.TLabel').pack(side='left')
        self.heading = tk.StringVar()
        ttk.Label(mid_hdr, textvariable=self.heading, style='Muted.TLabel').pack(side='right')

        list_frame = ttk.Frame(mid)
        list_frame.grid(row=1, column=0, sticky='nsew')
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.decals = ttk.Treeview(
            list_frame, columns=('format', 'aspect', 'size', 'status'), selectmode='browse'
        )
        for col, text, width, anchor, stretch in (
            ('#0', 'Custom decal', 190, 'w', True),
            ('format', 'Format', 64, 'center', False),
            ('aspect', 'Aspect', 66, 'center', False),
            ('size', 'Size', 72, 'e', False),
            ('status', 'Status', 136, 'w', False),
        ):
            self.decals.heading(col, text=text, anchor=anchor)
            self.decals.column(col, width=self.px(width), anchor=anchor, stretch=stretch)
        self.decals.tag_configure('warn', foreground='#b91c1c')
        decals_scroll = ttk.Scrollbar(list_frame, orient='vertical', command=self.decals.yview)
        self.decals.configure(yscrollcommand=decals_scroll.set)
        self.decals.grid(row=0, column=0, sticky='nsew')
        decals_scroll.grid(row=0, column=1, sticky='ns')
        self.decals.bind('<<TreeviewSelect>>', self.on_decal_select)

        bar = ttk.Frame(mid)
        bar.grid(row=2, column=0, sticky='ew', pady=(self.px(8), 0))
        gap = self.px(6)
        self.add_btn = ttk.Button(bar, text='Add images…', command=self.add)
        self.add_btn.pack(side='left')
        ttk.Separator(bar, orient='vertical').pack(side='left', fill='y', padx=self.px(8), pady=self.px(2))
        self.apply_btn = ttk.Button(bar, text='Apply options', command=lambda: self.edit(False))
        self.apply_btn.pack(side='left', padx=(0, gap))
        self.replace_btn = ttk.Button(bar, text='Replace image…', command=lambda: self.edit(True))
        self.replace_btn.pack(side='left', padx=(0, gap))
        self.delete_btn = ttk.Button(bar, text='Delete', command=self.delete)
        self.delete_btn.pack(side='left')
        self.rebuild_btn = ttk.Button(bar, text='Rebuild all', command=self.rebuild)
        self.rebuild_btn.pack(side='right')

        # right: fixed-width inspector sidebar
        side_w = self.preview_box + 2
        side = ttk.Frame(main, width=side_w)
        side.grid(row=0, column=2, sticky='ns')
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)

        prev_hdr = ttk.Frame(side)
        prev_hdr.grid(row=0, column=0, sticky='ew', pady=(0, self.px(4)))
        ttk.Label(prev_hdr, text='Preview', style='Heading.TLabel').pack(side='left')
        self.light_grid = tk.BooleanVar(value=False)
        self.light_check = ttk.Checkbutton(
            prev_hdr, text='Light grid', variable=self.light_grid, command=self.redraw_preview
        )
        self.light_check.pack(side='right')

        preview_border = tk.Frame(side, bg='#9ca3af', padx=1, pady=1)
        preview_border.grid(row=1, column=0, pady=(0, self.px(6)))
        self.preview_canvas = tk.Canvas(
            preview_border, width=self.preview_box, height=self.preview_box,
            highlightthickness=0, bd=0,
        )
        self.preview_canvas.pack()

        self.info_title = tk.StringVar()
        self.info_meta = tk.StringVar()
        ttk.Label(
            side, textvariable=self.info_title, style='Heading.TLabel',
            wraplength=self.preview_box, justify='left',
        ).grid(row=2, column=0, sticky='w')
        ttk.Label(
            side, textvariable=self.info_meta, style='Muted.TLabel',
            wraplength=self.preview_box, justify='left',
        ).grid(row=3, column=0, sticky='w', pady=(self.px(2), self.px(8)))

        opts = ttk.LabelFrame(side, text='Decal options', padding=self.px(6))
        opts.grid(row=4, column=0, sticky='ew')
        opts.columnconfigure(1, weight=1)
        self.fmt = tk.StringVar(value='DXT5')
        self.aspect = tk.StringVar(value='Auto')
        self.fmt_box = ttk.Combobox(opts, textvariable=self.fmt, values=FORMATS, state='readonly')
        self.aspect_box = ttk.Combobox(
            opts, textvariable=self.aspect, values=list(ASPECTS), state='readonly'
        )
        ttk.Label(opts, text='Format').grid(row=0, column=0, sticky='w', padx=(0, self.px(8)), pady=self.px(2))
        self.fmt_box.grid(row=0, column=1, sticky='ew', pady=self.px(2))
        ttk.Label(opts, text='Aspect').grid(row=1, column=0, sticky='w', padx=(0, self.px(8)), pady=self.px(2))
        self.aspect_box.grid(row=1, column=1, sticky='ew', pady=self.px(2))

        # block treeview mouse/key changes while a worker thread runs
        for tree in (self.cats, self.decals):
            for seq in ('<Button-1>', '<Up>', '<Down>', '<space>', '<Return>'):
                tree.bind(seq, self._block_if_busy)

        # keyboard shortcuts
        self.bind('<Control-o>', lambda e: None if self.busy else self.browse())
        self.bind('<Control-r>', lambda e: None if self.busy else self.open_mod())
        self.bind('<F5>', lambda e: None if self.busy else self.open_mod())
        self.decals.bind('<Delete>', lambda e: self.delete() if self.decal() else None)

        self.draw_preview(message='Open a mod folder')
        self.update_controls()

    # -- helpers & state
    def _block_if_busy(self, _event=None):
        return 'break' if self.busy else None

    def set_status(self, text, warn=False):
        self.status.set(text)
        self.status_label.configure(style='Warn.TLabel' if warn else 'TLabel')

    def on_close(self):
        if self.busy and not messagebox.askyesno(
            'Operation in progress',
            'A conversion is still running. Close Decal Manager anyway?',
        ):
            return
        self.destroy()

    def draw_preview(self, img=None, message=None):
        box = self.preview_box
        light = self.light_grid.get()
        self.preview_canvas.delete('all')
        if img is None:
            self.photo = None
            bg = '#e5e7eb' if light else '#3f3f46'
            fg = '#4b5563' if light else '#d4d4d8'
            self.preview_canvas.configure(bg=bg)
            if message:
                self.preview_canvas.create_text(
                    box // 2, box // 2, text=message, fill=fg,
                    width=box - self.px(24), justify='center', font=self.base_font,
                )
            return
        self.photo = checkerboard(img, box=box, light=light)
        self.preview_canvas.create_image(0, 0, anchor='nw', image=self.photo)

    def redraw_preview(self):
        if self.current_img is not None:
            self.draw_preview(self.current_img)
        else:
            msg = 'No decal selected' if self.mod else 'Open a mod folder'
            self.draw_preview(message=msg)

    def update_controls(self):
        def set_enabled(widget, on):
            widget.state(['!disabled' if on else 'disabled'])

        has_mod = self.mod is not None
        has_cat = has_mod and self.category() is not None
        has_decal = has_cat and self.decal() is not None
        has_any_custom = has_mod and any(self.mod.custom(c) for c in CATEGORIES)
        idle = not self.busy

        for w in (self.folder_entry, self.browse_btn, self.reload_btn, self.light_check):
            set_enabled(w, idle)
        for w in (self.add_btn, self.fmt_box, self.aspect_box):
            set_enabled(w, idle and has_cat)
        for w in (self.apply_btn, self.replace_btn, self.delete_btn):
            set_enabled(w, idle and has_decal)
        set_enabled(self.rebuild_btn, idle and has_any_custom)

    # -- selection
    def category(self):
        sel = self.cats.selection()
        return sel[0] if sel else None

    def decal(self):
        sel = self.decals.selection()
        return sel[0] if sel else None

    def on_cat_select(self, _event=None):
        if self.busy:
            return
        cat = self.category()
        if cat and cat != self._last_cat:
            self.show_category()

    def on_decal_select(self, _event=None):
        if self.busy:
            return
        name = self.decal()
        if name and name != self._last_decal:
            self.show_decal()
        self.update_controls()

    def clear_view(self):
        self._last_cat = None
        self._last_decal = None
        self.current_img = None
        self.cats.delete(*self.cats.get_children())
        self.decals.delete(*self.decals.get_children())
        self.cat_title.set('Custom decals')
        self.heading.set('')
        self.info_title.set('')
        self.info_meta.set('')
        self.draw_preview(message='Open a mod folder')

    def browse(self):
        folder = filedialog.askdirectory(initialdir=self.folder.get() or None)
        if folder:
            self.folder.set(folder)
            self.open_mod()

    def open_mod(self):
        if self.busy:
            return
        path = self.folder.get().strip().strip('"').strip()     # "Copy as path" adds quotes
        self.folder.set(path)
        try:
            try:
                self.mod = Mod(path)
            except NoVinylMod:
                if not path:
                    raise ValueError('Choose your LARecomp mods folder first.')
                folder = Path(path)
                # a mods folder that does not exist yet can be created along with the mod
                if not folder.is_dir() and not (folder.name.lower() in ('mods', 'custom_vinyls')
                                                and folder.parent.is_dir()):
                    raise ValueError('This folder does not exist:\n' + path)
                if not self.offer_new_mod(folder):
                    self.mod = None
                    self.clear_view()
                    self.set_status('No mod was created. Press Reload to be asked again.', warn=True)
                    self.update_controls()
                    return
                self.mod = Mod(path)
        except Exception as e:
            self.mod = None
            self.clear_view()
            self.set_status('Could not open mod.', warn=True)
            self.update_controls()
            messagebox.showerror('Cannot open mod', str(e))
            return
        try:
            CONFIG.write_text(json.dumps({'mod_folder': path}), 'utf-8')
        except OSError:
            pass
        self._last_cat = None
        self._last_decal = None
        self.refresh(self.category() or 'animal')
        try:
            added = self.update_list()
        except Exception as e:
            messagebox.showerror('streamables.xlist', str(e))
            added = None
        if added is None:
            self.set_status(
                f'Opened {self.mod.root} — WARNING: without streamables.xlist new thumbnails will not show.',
                warn=True,
            )
        else:
            self.set_status(f'Opened {self.mod.root} — {added} new picture(s) listed for the game.')

    def offer_new_mod(self, folder):
        """Ask to create a vinyl mod. True if one was made."""
        originals = packed_originals()
        question = 'There is no vinyl mod in that folder. Create one?'
        if not originals:
            question += ('\n\nYou will need to choose a folder holding these three original game '
                         'files, extracted from the game archives:\n\n'
                         '  vinyl_shapes.list\n  vinyl_aspect_ratios.list\n  vinyls.sc.xml')
        if not messagebox.askyesno('No vinyl mod yet', question):
            return False
        originals = originals or filedialog.askdirectory(
            title='Folder with the three original game files')
        if not originals:
            return False
        create_mod(folder, originals)
        return True

    def update_list(self):
        if not self.mod.base_list():
            messagebox.showinfo(
                'streamables.xlist needed',
                "Choose the game's own streamables.xlist (resources/ui/textures/ in the game archive).\n\n"
                'A copy is kept in the mod, so this is only asked once.',
            )
            path = filedialog.askopenfilename(filetypes=[('streamables.xlist', '*.xlist')])
            if not path:
                return None
            self.mod.set_base_list(path)
        return self.mod.sync_streamables()

    def refresh(self, cat, select=None):
        self.cats.delete(*self.cats.get_children())
        for key, (label, _, _) in CATEGORIES.items():
            n = len(self.mod.custom(key))
            self.cats.insert(
                '', 'end', iid=key, text=label,
                values=(f'+{n}' if n else '—',),
                tags=('custom' if n else 'empty',),
            )
        self.cats.selection_set(cat)
        self.cats.see(cat)
        self.show_category(select)

    def show_category(self, select=None):
        cat = self.category()
        if not self.mod or not cat:
            return
        self._last_cat = cat
        self._last_decal = None
        self.decals.delete(*self.decals.get_children())

        label, _, vanilla = CATEGORIES[cat]
        names = self.mod.custom(cat)
        flags = self.mod.flags[cat]
        self.cat_title.set(label)
        self.heading.set(f'{vanilla} vanilla locked · {len(names)} custom')

        for offset, name in enumerate(names):
            fmt = self.mod.state['decals'].get(name, {}).get('format')
            if not fmt:                    # added by hand: read it from the file
                try:
                    fmt = read_texture(self.mod.xshp(name))[1]
                except Exception:
                    fmt = '?'
            aspect_label = 'Square' if flags[vanilla + offset] == '1' else 'Wide'
            st = self.mod.status(cat, name)
            self.decals.insert(
                '', 'end', iid=name, text=name,
                values=(fmt, aspect_label, file_size(self.mod.xshp(name)), st),
                tags=('ok' if st == 'OK' else 'warn',),
            )

        self.current_img = None
        self.info_title.set('')
        self.info_meta.set('')
        self.draw_preview(message='No decal selected' if names else 'No custom decals yet')

        if select and self.decals.exists(select):
            self.decals.selection_set(select)
            self.decals.see(select)
            self.show_decal()
        self.update_controls()

    def show_decal(self):
        cat, name = self.category(), self.decal()
        if not cat or not name:
            return
        self._last_decal = name
        st = self.decals.set(name, 'status')
        try:
            img, fmt, _ = read_texture(self.mod.xshp(name))
        except Exception as e:
            self.current_img = None
            self.draw_preview(message=f'Cannot preview:\n{e}')
            self.info_title.set(name)
            self.info_meta.set(f'Status: {st}')
            return
        self.current_img = img
        self.draw_preview(img)
        flag = self.mod.flags[cat][self.mod.names[cat].index(name)]
        aspect_text = 'Square (1)' if flag == '1' else 'Wide (0)'
        self.info_title.set(name)
        self.info_meta.set(f'{img.width} × {img.height}  ·  {fmt}  ·  {aspect_text}\nStatus: {st}')
        self.fmt.set(fmt)
        saved = self.mod.state['decals'].get(name, {}).get('aspect')
        self.aspect.set(next((k for k, v in ASPECTS.items() if v == saved), 'Auto'))

    # -- actions
    def run(self, message, work, cat, select=None):
        """Run slow work off the UI thread. `work` must not touch any widget."""
        def thread():
            try:
                self.jobs.put((work(), None))
            except Exception as e:
                self.jobs.put((None, e))

        def poll():
            if not self.winfo_exists():
                return
            try:
                result, error = self.jobs.get_nowait()
            except queue.Empty:
                self.after(50, poll)
                return
            self.set_busy(False)
            try:
                self.mod.load()
                self.refresh(cat, result or select)
            except Exception as e:
                error = error or e
            if error:
                self.set_status('Failed.', warn=True)
                messagebox.showerror('Failed', str(error))
            else:
                self.set_status('Done. Restart the game to see the changes.')

        self.set_busy(True)
        self.set_status(message)
        threading.Thread(target=thread, daemon=True).start()
        self.after(50, poll)

    def set_busy(self, busy):
        self.busy = busy
        self.configure(cursor='watch' if busy else '')
        if busy:
            self.progress.pack(side='right', padx=(self.px(8), 0))
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()
        self.update_controls()

    def ready(self, need_decal=False):
        if self.busy or not self.mod or not self.category():
            return False
        if need_decal and not self.decal():
            messagebox.showinfo('Decal Manager', 'Select a custom decal first.')
            return False
        return True

    def pick(self, many):
        ask = filedialog.askopenfilenames if many else filedialog.askopenfilename
        return ask(filetypes=[('PNG or TGA', '*.png *.tga *.PNG *.TGA')])

    def add(self):
        if not self.ready():
            return
        files = self.pick(True)
        if not files:
            return
        cat, fmt, aspect = self.category(), self.fmt.get(), ASPECTS[self.aspect.get()]

        def work():
            name = None
            for f in files:
                name = self.mod.add(cat, f, fmt, aspect)
            return name
        self.run(f'Converting {len(files)} image(s)…', work, cat)

    def edit(self, new_image):
        if not self.ready(need_decal=True):
            return
        cat, name = self.category(), self.decal()
        path = self.pick(False) if new_image else None
        if new_image and not path:
            return
        fmt, aspect = self.fmt.get(), ASPECTS[self.aspect.get()]

        def work():
            self.mod.edit(cat, name, path, fmt, aspect)
            return name
        self.run(f'Rebuilding {name}…', work, cat)

    def delete(self):
        if not self.ready(need_decal=True):
            return
        cat, name = self.category(), self.decal()
        if messagebox.askyesno(
            'Delete decal',
            f'Delete {name}?\n\nCustom decals listed after it move up one place, '
            'which may affect saved paint jobs that use them.',
        ):
            self.run(f'Deleting {name}…', lambda: self.mod.delete(cat, name), cat)

    def rebuild(self):
        if not self.ready():
            return
        todo = [(c, n) for c in CATEGORIES for n in self.mod.custom(c)]
        if not todo:
            return
        cat, keep = self.category(), self.decal()

        def work():
            failed = []
            for c, n in todo:
                saved = self.mod.state['decals'].get(n, {})
                try:
                    fmt = saved.get('format') or read_texture(self.mod.xshp(n))[1]
                    self.mod.edit(c, n, None, fmt, saved.get('aspect'))
                except Exception as e:
                    failed.append(f'{n}: {e}')
            if failed:
                raise ValueError('\n'.join(failed))
            return keep
        self.run(f'Rebuilding {len(todo)} decal(s)…', work, cat)


if __name__ == '__main__':
    App().mainloop()
