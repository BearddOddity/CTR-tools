# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""Crash Team Racing model files (.ctr): read and write, no Blender needed.

The layout is the one formats/txt_ctr.txt and ctr_ctr.ksy describe and the game reads (struct Model,
ModelHeader, ModelFrame and ModelAnim in the decompiled source):

    u32 data_size            (bit 31 set = no pointer map)
    data[data_size]          the Model at offset 0, every pointer an offset into data
    u32 map_bytes
    u32 offsets[map_bytes/4] each one names a pointer field in data, which the game relocates

A mesh (one level of detail) draws with a command list: each 32 bit command pushes a vertex (a new one
from the frame's vertex array, or one kept in a stack slot) and every vertex after the second of a strip
makes a triangle. Animated meshes keep one vertex array per frame, raw or delta compressed.
"""

import struct

# Command bits (the high byte of each command word).
CMD_NEW_STRIP = 0x80   # s: this vertex starts a new strip
CMD_SWAP = 0x40        # l: the strip's older vertex is replaced by the one before it
CMD_FLIP = 0x20        # n: the triangle faces the other way
CMD_CULL = 0x10        # d: back faces culled (else double sided)
CMD_COLOR_CACHE = 0x08 # k: color read from the scratchpad copy of the color table
CMD_STACK = 0x04       # v: the vertex is read from a stack slot, not the vertex array

COMMAND_END = 0xFFFFFFFF

MODEL_SIZE = 0x18
MESH_SIZE = 0x40
FRAME_HEADER = 0x1C
ANIM_HEADER = 0x18
LAYOUT_SIZE = 0x0C

# The game copies the color table to scratchpad 0x140 and keeps each stack slot's packed vertex at
# 0x140 + slot * 8, inside the 1 KB scratchpad: slots 0..87 are the ones that fit.
STACK_SLOTS = 88
MAX_COLORS = 128       # 7 bits of color index
MAX_LAYOUTS = 511      # 9 bits of texture index, 0 = untextured

# A vertex is three bytes (x, z, y: the second byte is the model's Z, the third its Y) and the model's
# position is (byte + frame offset) * mesh scale / MODEL_UNIT on each axis. The renderer packs
# (x + pos.x, z byte + pos.y, y byte + pos.z) << 2 and loads scale >> 2 into a 4.12 GTE matrix
# (RenderBucket_PackModelVertexXY, RenderBucket_ModelVertexZ).
MODEL_UNIT = 4096.0

CHARACTERS = (
    "crash", "cortex", "tiny", "coco", "ngin", "dingo", "polar", "pura",
    "pinstripe", "papu", "roo", "joe", "ntropy", "pen", "fake", "oxide",
)


class CtrError(Exception):
    pass


# --------------------------------------------------------------------------------------------- data

class TextureLayout:
    """One triangle's texture: three UVs in a 256x256 texture page, the page and the palette."""

    __slots__ = ("uv", "pal_x", "pal_y", "page_x", "page_y", "blend", "bpp", "rest")

    def __init__(self, uv=((0, 0), (0, 0), (0, 0), (0, 0)), pal_x=0, pal_y=0, page_x=0, page_y=0,
                 blend=3, bpp=0, rest=0):
        self.uv = [tuple(u) for u in uv]
        self.pal_x, self.pal_y = pal_x, pal_y
        self.page_x, self.page_y = page_x, page_y
        self.blend, self.bpp, self.rest = blend, bpp, rest

    @classmethod
    def unpack(cls, b, at):
        u0, v0, pal, u1, v1, page, u2, v2, u3, v3 = struct.unpack_from("<BBHBBHBBBB", b, at)
        return cls(((u0, v0), (u1, v1), (u2, v2), (u3, v3)),
                   pal & 0x3F, pal >> 6, page & 0xF, (page >> 4) & 1, (page >> 5) & 3, (page >> 7) & 3, page >> 9)

    def pack(self):
        pal = (self.pal_x & 0x3F) | ((self.pal_y & 0x3FF) << 6)
        page = ((self.page_x & 0xF) | ((self.page_y & 1) << 4) | ((self.blend & 3) << 5) | ((self.bpp & 3) << 7)
                | ((self.rest & 0x7F) << 9))
        (u0, v0), (u1, v1), (u2, v2), (u3, v3) = self.uv
        return struct.pack("<BBHBBHBBBB", u0, v0, pal, u1, v1, page, u2, v2, u3, v3)

    def material_key(self):
        """What a material stands for: everything but the UVs."""
        return (self.page_x, self.page_y, self.pal_x, self.pal_y, self.bpp, self.blend)

    def __eq__(self, other):
        return isinstance(other, TextureLayout) and self.pack() == other.pack()

    def __hash__(self):
        return hash(self.pack())


class Frame:
    """One vertex array: byte coordinates and the frame's offset (origin)."""

    __slots__ = ("offset", "verts", "unknown")

    def __init__(self, offset=(0, 0, 0), verts=None, unknown=b"\0" * 16):
        self.offset = tuple(offset)
        self.verts = verts if verts is not None else []
        self.unknown = unknown

    def positions(self, scale):
        sx, sy, sz = scale
        ox, oy, oz = self.offset
        return [((x + ox) * sx / MODEL_UNIT, (zb + oy) * sy / MODEL_UNIT, (yb + oz) * sz / MODEL_UNIT)
                for x, yb, zb in self.verts]


class Anim:
    __slots__ = ("name", "num_frames_raw", "frames", "compressed")

    def __init__(self, name, num_frames_raw, frames, compressed=False):
        self.name = name
        self.num_frames_raw = num_frames_raw
        self.frames = frames
        self.compressed = compressed

    @property
    def interpolated(self):
        """Bit 15: only every other frame is stored, the game makes the ones between."""
        return bool(self.num_frames_raw & 0x8000)


class Mesh:
    """One ModelHeader: a level of detail."""

    def __init__(self, name="mesh"):
        self.name = name
        self.unk0 = 0
        self.lod_distance = 0xFFFF
        self.flags = 0
        self.scale = (4096, 4096, 4096)
        self.unk3 = 0
        self.unk4 = 0
        self.color_cache = 0          # commandList[0]: colors the game copies to the scratchpad
        self.commands = []
        self.colors = []              # (r, g, b, x)
        self.layouts = []             # TextureLayout, texture index i+1
        self.frame = None             # static meshes
        self.anims = []               # animated meshes

    @property
    def animated(self):
        return bool(self.anims)

    def frames(self):
        """Every vertex array in order: the static one, or each animation's frames."""
        if self.frame is not None:
            return [self.frame]
        return [f for a in self.anims for f in a.frames]

    def vertex_count(self):
        return sum(1 for c in self.commands if (c >> 16) and not (c >> 24) & CMD_STACK)


class Model:
    def __init__(self, name="model"):
        self.name = name
        self.event = 0
        self.meshes = []


# ------------------------------------------------------------------------------------------ helpers

def _cstr(b, at, size=16):
    raw = b[at:at + size]
    return raw.split(b"\0", 1)[0].decode("ascii", "replace")


def _name16(name):
    raw = name.encode("ascii", "replace")[:16]
    return raw + b"\0" * (16 - len(raw))


def _u32(b, at):
    if at < 0 or at + 4 > len(b):
        raise CtrError(f"pointer 0x{at:X} is outside the file")
    return struct.unpack_from("<I", b, at)[0]


def _bits(stream, index, count):
    """count bits, most significant first, from little endian 32 bit words; signed."""
    value = 0
    for i in range(count):
        bit = index + i
        word_at = (bit >> 5) * 4
        word = struct.unpack_from("<I", stream, word_at)[0] if word_at + 4 <= len(stream) else 0
        value = (value << 1) | ((word >> (31 - (bit & 31))) & 1)
    if value & (1 << (count - 1)):
        value -= 1 << count
    return value


def _sext(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def decompress_frame(stream, deltas):
    """Delta compressed vertices, as RenderBucket_UncompressAnimationFrame reads them."""
    verts = []
    acc = [0, 0, 0]
    bit = 0
    for d in deltas:
        # Low 9 bits: bit counts for the three components in stream order (x, then z, then y).
        counts = ((d >> 6) & 7, (d >> 3) & 7, d & 7)
        bases = (_sext(d >> 25, 7) * 2, _sext(d >> 17, 8), _sext(d >> 9, 8))
        for c in range(3):
            n = counts[c]
            value = _bits(stream, bit, n + 1)
            bit += n + 1
            # A 7 bit count (8 bits read) sets the coordinate outright.
            acc[c] = _sext(value if n == 7 else acc[c] + value + bases[c], 8)
        # Stored as x, y, z bytes where the stream's second component is z and its third y.
        verts.append((acc[0] & 0xFF, acc[2] & 0xFF, acc[1] & 0xFF))
    return verts


# ------------------------------------------------------------------------------------------- reading

def read_container(data):
    """The file's data block and the set of its pointer offsets."""
    if len(data) < 4:
        raise CtrError("file too short")
    size = struct.unpack_from("<I", data, 0)[0]
    has_map = not (size >> 31)
    size &= 0x7FFFFFFF
    if size + 4 > len(data):
        raise CtrError("data size runs past the end of the file")
    block = data[4:4 + size]
    ptrs = set()
    if has_map and len(data) >= 8 + size:
        n = struct.unpack_from("<I", data, 4 + size)[0]
        for i in range(n // 4):
            at = 8 + size + i * 4
            if at + 4 <= len(data):
                ptrs.add(struct.unpack_from("<I", data, at)[0] & ~3)
    return block, ptrs


def _read_frame(b, at, nverts, deltas=None, end=None):
    ox, oy, oz, _pad = struct.unpack_from("<hhhh", b, at)
    unknown = bytes(b[at + 8:at + 24])
    vert_at = at + _u32(b, at + 24)
    if deltas is None:
        if vert_at + nverts * 3 > len(b):
            raise CtrError("vertex array runs past the end of the file")
        verts = [tuple(b[vert_at + i * 3:vert_at + i * 3 + 3]) for i in range(nverts)]
    else:
        stop = len(b) if end is None else min(len(b), end)
        verts = decompress_frame(bytes(b[vert_at:stop]), deltas)
    return Frame((ox, oy, oz), verts, unknown)


def read_model(data):
    """Parse a .ctr file (bytes) into a Model."""
    b, _ptrs = read_container(data)
    if len(b) < MODEL_SIZE:
        raise CtrError("no model header")
    model = Model(_cstr(b, 0))
    model.event, count = struct.unpack_from("<hh", b, 0x10)
    meshes_at = _u32(b, 0x14)
    if count <= 0 or count > 64:
        raise CtrError(f"{count} meshes: not a model")
    for m in range(count):
        at = meshes_at + m * MESH_SIZE
        if at + MESH_SIZE > len(b):
            raise CtrError("mesh header outside the file")
        mesh = Mesh(_cstr(b, at))
        mesh.unk0, mesh.lod_distance, mesh.flags, sx, sy, sz, _pad = struct.unpack_from("<iHHhhhh", b, at + 0x10)
        mesh.scale = (sx, sy, sz)
        (ptr_cmd, ptr_frame, ptr_tex, ptr_clut, mesh.unk3, num_anims, ptr_anims,
         mesh.unk4) = struct.unpack_from("<IIIIIIII", b, at + 0x20)

        mesh.color_cache = _u32(b, ptr_cmd)
        p = ptr_cmd + 4
        while True:
            c = _u32(b, p)
            p += 4
            if c == COMMAND_END:
                break
            mesh.commands.append(c)

        nverts = mesh.vertex_count()
        max_color = max(((c >> 9) & 0x7F for c in mesh.commands), default=0)
        max_color = max([max_color] + [(c >> 2) & 0x7F for c in mesh.commands if is_color_only(c)])
        max_tex = max((c & 0x1FF for c in mesh.commands if not is_color_only(c)), default=0)

        mesh.colors = [tuple(b[ptr_clut + i * 4:ptr_clut + i * 4 + 4]) for i in range(max_color + 1)]
        for i in range(max_tex):
            mesh.layouts.append(TextureLayout.unpack(b, _u32(b, ptr_tex + i * 4)))

        if num_anims and ptr_anims:
            for a in range(num_anims):
                anim_at = _u32(b, ptr_anims + a * 4)
                name = _cstr(b, anim_at)
                raw_frames, frame_size, ptr_deltas = struct.unpack_from("<HhI", b, anim_at + 0x10)
                stored = raw_frames & 0x7FFF
                if raw_frames & 0x8000:
                    stored = ((stored - 1) >> 1) + 1 if stored else 0
                deltas = None
                if ptr_deltas:
                    deltas = [_u32(b, ptr_deltas + i * 4) for i in range(nverts)]
                frames = []
                for f in range(stored):
                    f_at = anim_at + ANIM_HEADER + f * frame_size
                    frames.append(_read_frame(b, f_at, nverts, deltas, f_at + frame_size if frame_size > 0 else None))
                mesh.anims.append(Anim(name, raw_frames, frames, deltas is not None))
        else:
            deltas = None
            if mesh.unk3:  # a static mesh's delta array (the game reads ModelHeader +0x30 for it)
                deltas = [_u32(b, mesh.unk3 + i * 4) for i in range(nverts)]
                mesh.unk3 = 0
            mesh.frame = _read_frame(b, ptr_frame, nverts, deltas)
        model.meshes.append(mesh)
    return model


def read_model_file(path):
    with open(path, "rb") as f:
        return read_model(f.read())


# ------------------------------------------------------------------------------------------ geometry

class Triangle:
    """A drawn triangle: three corners of (vertex array index, color index), face order, a layout."""

    __slots__ = ("corners", "tex", "cull", "uv")

    def __init__(self, corners, tex, cull, uv):
        self.corners = corners
        self.tex = tex      # 0 = untextured, else layouts[tex - 1]
        self.cull = cull
        self.uv = uv        # per corner (u, v) pixels in the page, or None


def is_color_only(c):
    """A command with no flags and stack slot 0 only sets the next triangle's colors."""
    return (c >> 16) == 0


def triangles(mesh):
    """Walk the command list as RenderBucket_DrawFunc_Normal does and give each triangle it draws.

    The first triangle of a strip takes its texture and flags from the strip's first command, each later one
    from its own (the command that adds its last vertex). The swap flag counts from the fourth vertex on.
    """
    stack = [None] * 256
    temp = [None] * 4
    vindex = 0
    strip = 0
    prim = 0
    out = []
    for c in mesh.commands:
        if is_color_only(c):
            a, b = (c >> 9) & 0x7F, (c >> 2) & 0x7F
            for i, col in ((1, a), (2, a), (3, b)):
                if temp[i] is not None:
                    temp[i] = (temp[i][0], col)
            continue
        flags = c >> 24
        slot = (c >> 16) & 0xFF
        color = (c >> 9) & 0x7F
        if not flags & CMD_STACK:
            stack[slot] = vindex
            vindex += 1
        temp = temp[1:] + [None if stack[slot] is None else (stack[slot], color)]
        if flags & CMD_NEW_STRIP or strip == 0:
            prim = c
        if flags & CMD_NEW_STRIP:
            strip = 0
        if strip > 2 and flags & CMD_SWAP:
            temp[1] = temp[0]
        if strip < 2:
            strip += 1
            continue
        draw = prim if strip == 2 else c
        strip += 1
        if None in temp[1:]:
            continue
        dflags = draw >> 24
        tex = draw & 0x1FF
        layout = mesh.layouts[tex - 1] if 0 < tex <= len(mesh.layouts) else None
        c0, c1, c2 = temp[1], temp[2], temp[3]
        # Face order as CTR-tools' OBJ export writes it (c0, c2, c1); the flip flag reverses it.
        order = (1, 2, 0) if dflags & CMD_FLIP else (0, 2, 1)
        corners = [(c0, c1, c2)[i] for i in order]
        uv = [layout.uv[i] for i in order] if layout is not None else None
        out.append(Triangle(corners, tex if layout else 0, bool(dflags & CMD_CULL), uv))
    return out


# ------------------------------------------------------------------------------------------- writing

class _Writer:
    def __init__(self):
        self.buf = bytearray()
        self.ptrs = []

    def align(self, n=4):
        while len(self.buf) % n:
            self.buf.append(0)

    def tell(self):
        return len(self.buf)

    def put(self, raw):
        at = len(self.buf)
        self.buf += raw
        return at

    def reserve(self, n):
        return self.put(b"\0" * n)

    def pointer(self, at, value):
        """Write a pointer field; a non-null one goes in the map."""
        struct.pack_into("<I", self.buf, at, value)
        if value:
            self.ptrs.append(at)


def _frame_bytes(frame):
    head = struct.pack("<hhhh", *frame.offset, 0) + (frame.unknown or b"\0" * 16)[:16].ljust(16, b"\0")
    head += struct.pack("<I", FRAME_HEADER)
    body = b"".join(bytes(v) for v in frame.verts)
    raw = head + body
    return raw + b"\0" * (-len(raw) % 4)


def write_model(model):
    """A Model as .ctr bytes (raw vertex frames; compressed ones are written raw)."""
    if not model.meshes:
        raise CtrError("a model needs at least one mesh")
    w = _Writer()
    w.put(_name16(model.name) + struct.pack("<hhI", model.event, len(model.meshes), 0))
    w.pointer(0x14, MODEL_SIZE)
    heads = [w.reserve(MESH_SIZE) for _ in model.meshes]

    for mesh, at in zip(model.meshes, heads):
        nverts = mesh.vertex_count()
        for f in mesh.frames():
            if len(f.verts) != nverts:
                raise CtrError(f"{mesh.name}: a frame holds {len(f.verts)} vertices, the commands use {nverts}")
        if len(mesh.colors) > MAX_COLORS:
            raise CtrError(f"{mesh.name}: {len(mesh.colors)} colors, at most {MAX_COLORS}")
        if len(mesh.layouts) > MAX_LAYOUTS:
            raise CtrError(f"{mesh.name}: {len(mesh.layouts)} texture layouts, at most {MAX_LAYOUTS}")

        w.align()
        ptr_cmd = w.put(struct.pack("<I", mesh.color_cache) + b"".join(struct.pack("<I", c) for c in mesh.commands)
                        + struct.pack("<I", COMMAND_END))
        w.align()
        ptr_tex = 0
        if mesh.layouts:
            ptr_tex = w.reserve(4 * len(mesh.layouts))
            for i, lay in enumerate(mesh.layouts):
                w.pointer(ptr_tex + i * 4, w.put(lay.pack()))
            w.align()
        ptr_frame = 0
        if not mesh.animated:
            ptr_frame = w.put(_frame_bytes(mesh.frame or Frame()))
        w.align()
        ptr_clut = w.put(b"".join(bytes(c[:3]) + bytes([c[3] if len(c) > 3 else 0]) for c in mesh.colors) or b"\0" * 4)
        if not ptr_tex:
            ptr_tex = ptr_clut  # no textures: still a valid pointer, as the game's own files have
        ptr_anims = 0
        if mesh.animated:
            ptr_anims = w.reserve(4 * len(mesh.anims))
            for i, anim in enumerate(mesh.anims):
                frames = [_frame_bytes(f) for f in anim.frames]
                size = max((len(f) for f in frames), default=FRAME_HEADER)
                raw = anim.num_frames_raw
                stored = len(anim.frames)
                if raw & 0x8000 and ((((raw & 0x7FFF) - 1) >> 1) + 1) == stored:
                    count = raw
                else:
                    count = stored
                head = _name16(anim.name) + struct.pack("<HhI", count, size, 0)
                w.align()
                w.pointer(ptr_anims + i * 4, w.put(head + b"".join(f.ljust(size, b"\0") for f in frames)))

        struct.pack_into("<16siHHhhhh", w.buf, at, _name16(mesh.name), mesh.unk0, mesh.lod_distance & 0xFFFF,
                         mesh.flags & 0xFFFF, *mesh.scale, 0)
        w.pointer(at + 0x20, ptr_cmd)
        w.pointer(at + 0x24, ptr_frame)
        w.pointer(at + 0x28, ptr_tex)
        w.pointer(at + 0x2C, ptr_clut)
        struct.pack_into("<I", w.buf, at + 0x30, mesh.unk3)
        struct.pack_into("<I", w.buf, at + 0x34, len(mesh.anims))
        w.pointer(at + 0x38, ptr_anims)
        struct.pack_into("<I", w.buf, at + 0x3C, mesh.unk4)

    w.align()
    ptrs = sorted(w.ptrs)
    return (struct.pack("<I", len(w.buf)) + bytes(w.buf) + struct.pack("<I", 4 * len(ptrs))
            + b"".join(struct.pack("<I", p) for p in ptrs))


def write_model_file(path, model):
    raw = write_model(model)
    with open(path, "wb") as f:
        f.write(raw)
    return raw


# ------------------------------------------------------------------------------------- building

def quantize(positions_per_frame):
    """Byte vertices for float positions: one scale for every frame, an offset per frame.

    positions_per_frame: [[(x, y, z), ...], ...] in world units. Returns (scale, [Frame, ...]).
    """
    scale = []
    for a in range(3):
        # The widest frame decides: every frame's own extent must fit in 0..255, with one step spare
        # for the offset's rounding down.
        extent = max((max(p[a] for p in ps) - min(p[a] for p in ps) for ps in positions_per_frame if ps), default=0.0)
        s = int(-(-extent * MODEL_UNIT // 254))
        if s > 32767:
            limit = 254 * 32767 / MODEL_UNIT
            raise CtrError(f"the model is {extent:.1f} units across on one axis; a mesh holds at most {limit:.1f}")
        scale.append(max(s, 1))
    frames = []
    for ps in positions_per_frame:
        offset = []
        for a in range(3):
            low = min((p[a] for p in ps), default=0.0)
            o = int(low * MODEL_UNIT / scale[a] // 1)
            if not -32768 <= o <= 32767:
                raise CtrError("the model sits too far from its origin; move it nearer")
            offset.append(o)
        verts = []
        for p in ps:
            q = [min(255, max(0, int(round(p[a] * MODEL_UNIT / scale[a] - offset[a])))) for a in range(3)]
            verts.append((q[0], q[2], q[1]))   # stored x, z, y
        frames.append(Frame(tuple(offset), verts))
    return tuple(scale), frames


def layout_for(corners, uvs, key, layouts, index):
    """A textured face's layout, sharing one already made where a turn of the face's corners fits it.

    corners/uvs: per face corner, in face order; key: TextureLayout.material_key() order (page_x, page_y,
    pal_x, pal_y, bpp, blend). Returns (corners turned, texture index); layouts and index grow.
    """
    page_x, page_y, pal_x, pal_y, bpp, blend = key
    first = None
    for r in range(3):
        cs = corners[r:] + corners[:r]
        a, b, c = uvs[r:] + uvs[:r]
        # Commands draw face (a, b, c) as a, c, b, and layout UV i belongs to command corner i.
        lay = TextureLayout((a, c, b, b), pal_x, pal_y, page_x, page_y, blend, bpp)
        raw = lay.pack()
        if raw in index:
            return tuple(cs), index[raw] + 1
        if first is None:
            first = (tuple(cs), lay, raw)
    cs, lay, raw = first
    index[raw] = len(layouts)
    layouts.append(lay)
    return cs, len(layouts)


def encode_commands(faces, slots=STACK_SLOTS):
    """Commands for triangles, reusing stack slots for vertices drawn lately.

    faces: [(corners, tex, cull)] where corners = ((vertex key, color index), x3) in face order.
    Returns (commands, vertex keys in vertex array order).
    """
    slot_of = {}      # vertex key -> slot
    holder = [None] * slots
    last_use = [-1] * slots
    order = []
    commands = []
    tick = 0
    for corners, tex, cull in faces:
        # Face order (a, b, c) is drawn as commands a, c, b (see triangles()).
        a, b, c = corners
        in_use = set()
        for i, (key, color) in enumerate((a, c, b)):
            tick += 1
            flags = (CMD_NEW_STRIP if i == 0 else 0) | (CMD_CULL if cull else 0)
            slot = slot_of.get(key)
            if slot is not None:
                flags |= CMD_STACK
            else:
                # The least recently used slot that this triangle does not hold.
                # Slot 0 is never used: flags 0 in slot 0 would read as a color-only command.
                slot = min((s for s in range(1, slots) if s not in in_use), key=lambda s: last_use[s])
                if holder[slot] is not None:
                    del slot_of[holder[slot]]
                holder[slot] = key
                slot_of[key] = slot
                order.append(key)
            in_use.add(slot)
            last_use[slot] = tick
            commands.append((flags << 24) | (slot << 16) | ((color & 0x7F) << 9) | (tex & 0x1FF))
    return commands, order


# ------------------------------------------------------------------------------------------ mods

def skin_ini(name, character, kind="skin"):
    """mod.ini for a ctr-native skin (platform/native_skins.c reads kind, character, name)."""
    if character not in CHARACTERS:
        raise CtrError(f"unknown racer {character!r}: one of {', '.join(CHARACTERS)}")
    if kind not in ("skin", "costume"):
        raise CtrError("kind is skin or costume")
    clean = " ".join(str(name).split())
    return f"; written by the CTR-tools Blender add-on\nkind = {kind}\ncharacter = {character}\nname = {clean}\n"


def safe_folder_name(name):
    """A mod folder's name as ctr-native takes it: no path parts."""
    keep = "".join(ch for ch in str(name) if ch not in '\\/:*?"<>|').strip().strip(".")
    keep = keep.replace("..", "")
    if not keep:
        raise CtrError("the mod needs a name")
    return keep
