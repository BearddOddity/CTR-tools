# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""Repainted texture pages back to VRAM: the rectangles the model's own texture layouts use, packed as the page's
4, 8 or 16 bit texels, and new palettes where the old ones can't hold the new colors.

The result is a list of VRAM blocks (x, y, w, h in halfwords, the halfwords), written as a .vrm
(0x20, then [u32 size][TIM] for each block, then 0), each TIM a 16 bit image block, so a loader only
has to copy every block to its place in VRAM.
"""

import struct

STRETCH = {0: 4, 1: 2, 2: 1}     # texels per halfword
COLORS = {0: 16, 1: 256}


class TextureError(Exception):
    pass


def to_word(r, g, b, a):
    """RGBA bytes to a PlayStation color: 0 is see-through, so an opaque black is 0x8000."""
    if a < 128:
        return 0
    c = (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)
    return c or 0x8000


def color_key(w):
    """A color as shown: the semi-transparency bit (bit 15) left out, except on black, where it is what makes
    the texel opaque."""
    return w if w in (0, 0x8000) else w & 0x7FFF


def word_rgb(c):
    return ((c & 0x1F) << 3, ((c >> 5) & 0x1F) << 3, ((c >> 10) & 0x1F) << 3)


def rect_for(uvs, bpp):
    """The texel rectangle (u0, v0, u1, v1), ends excluded, around a triangle's UVs, its u edges on whole
    halfwords."""
    us = [u for u, _ in uvs]
    vs = [v for _, v in uvs]
    s = STRETCH[bpp]
    u0 = min(us) // s * s
    u1 = min(256, -(-(max(us) + 1) // s) * s)
    return (u0, min(vs), u1, min(256, max(vs) + 1))


def drop_contained(rects):
    """The rectangles without any that lies inside another (never a union: a block must stay inside one of the
    racer's own texture rectangles, which is all the game lets a skin write)."""
    rects = sorted(set(tuple(r) for r in rects), key=lambda r: -(r[2] - r[0]) * (r[3] - r[1]))
    out = []
    for r in rects:
        if not any(o[0] <= r[0] and o[1] <= r[1] and r[2] <= o[2] and r[3] <= o[3] for o in out):
            out.append(r)
    return sorted(out)


def inside_any(rect, rects):
    return any(o[0] <= rect[0] and o[1] <= rect[1] and rect[2] <= o[2] and rect[3] <= o[3] for o in rects)


def texels(page, rect):
    """RGBA tuples of a 256x256 page (bytes, top row first) inside rect, row by row."""
    u0, v0, u1, v1 = rect
    out = []
    for v in range(v0, v1):
        row = v * 1024
        for u in range(u0, u1):
            o = row + u * 4
            out.append(tuple(page[o:o + 4]))
    return out


def rect_changed(page, orig, rect):
    u0, v0, u1, v1 = rect
    for v in range(v0, v1):
        a = v * 1024 + u0 * 4
        b = v * 1024 + u1 * 4
        if page[a:b] != orig[a:b]:
            # Only a real difference: see-through texels count as the same whatever their color.
            for o in range(a, b, 4):
                pa, po = page[o:o + 4], orig[o:o + 4]
                if to_word(*pa) != to_word(*po):
                    return True
    return False


class Palette:
    def __init__(self, words):
        self.words = list(words)
        self.keys = [color_key(w) for w in self.words]
        self.rgb = [word_rgb(w) for w in self.words]
        self.cache = {}

    def index(self, word):
        """The entry that shows word: exact if there is one, else the nearest color."""
        hit = self.cache.get(word)
        if hit is not None:
            return hit
        key = color_key(word)
        if word == 0:
            best = self.words.index(0) if 0 in self.words else 0
        elif key in self.keys:
            best = self.keys.index(key)
        else:
            r, g, b = word_rgb(word)
            best, dist = 0, None
            for i, (pr, pg, pb) in enumerate(self.rgb):
                if self.words[i] == 0:
                    continue
                d = (pr - r) ** 2 + (pg - g) ** 2 + (pb - b) ** 2
                if dist is None or d < dist:
                    best, dist = i, d
        self.cache[word] = best
        return best

    def holds(self, words):
        have = set(self.keys)
        return all(color_key(w) in have for w in words)


def median_cut(words, count):
    """A palette of at most count colors for these PlayStation colors (0, see-through, kept as entry 0)."""
    clear = 0 in words
    colors = {}
    for w in words:
        if w:
            colors[w] = colors.get(w, 0) + 1
    room = count - (1 if clear else 0)
    boxes = [list(colors.items())]
    while len(boxes) < room:
        # Split the box with the widest channel range.
        best, best_range, best_ch = None, -1, 0
        for i, box in enumerate(boxes):
            if len(box) < 2:
                continue
            for ch in range(3):
                vals = [word_rgb(w)[ch] for w, _ in box]
                rng = max(vals) - min(vals)
                if rng > best_range:
                    best, best_range, best_ch = i, rng, ch
        if best is None:
            break
        box = sorted(boxes.pop(best), key=lambda wc: word_rgb(wc[0])[best_ch])
        total = sum(c for _, c in box)
        acc, cut = 0, 1
        for k, (_, c) in enumerate(box):
            acc += c
            if acc * 2 >= total:
                cut = max(1, min(len(box) - 1, k + 1))
                break
        boxes += [box[:cut], box[cut:]]
    out = [0] if clear else []
    for box in boxes:
        if not box:
            continue
        total = sum(c for _, c in box)
        r = sum(word_rgb(w)[0] * c for w, c in box) / total
        g = sum(word_rgb(w)[1] * c for w, c in box) / total
        b = sum(word_rgb(w)[2] * c for w, c in box) / total
        out.append(to_word(int(r), int(g), int(b), 255))
    while len(out) < count:
        out.append(out[-1] if out else 0)
    return out[:count]


def encode_rect(page, rect, page_x, page_y, bpp, palette=None):
    """A rectangle of the page as a VRAM block: (x, y, w, h, halfwords)."""
    u0, v0, u1, v1 = rect
    s = STRETCH[bpp]
    w = (u1 - u0) // s
    out = []
    for v in range(v0, v1):
        for hx in range(w):
            word = 0
            for k in range(s):
                u = u0 + hx * s + k
                o = v * 1024 + u * 4
                c = to_word(*page[o:o + 4])
                if bpp == 2:
                    word = c
                else:
                    word |= palette.index(c) << ((4 if bpp == 0 else 8) * k)
            out.append(word)
    return (page_x * 64 + u0 // s, page_y * 256 + v0, w, v1 - v0, out)


def clut_block(pal_x, pal_y, words):
    return (pal_x * 16, pal_y, len(words), 1, list(words))


def vram_blocks(materials):
    """VRAM blocks for repainted pages.

    materials: dicts of key (page_x, page_y, pal_x, pal_y, bpp, blend), page (RGBA, top row first), orig
    (the page as imported, or None to write every rectangle), clut (the palette's words) and rects (texel
    rectangles the model uses). A palette that can't show a changed rectangle's colors is made again from
    every rectangle the model draws with it, and written too. Returns (blocks, notes).
    """
    blocks, notes = [], []
    by_clut = {}
    for m in materials:
        page_x, page_y, pal_x, pal_y, bpp, _blend = m["key"]
        rects = drop_contained(m["rects"])
        changed = [r for r in rects if m["orig"] is None or rect_changed(m["page"], m["orig"], r)]
        if bpp == 2:
            blocks += [encode_rect(m["page"], r, page_x, page_y, 2) for r in changed]
            continue
        # Kept even when unchanged: a palette made again must be written into every page drawn with it.
        by_clut.setdefault((pal_x, pal_y, bpp), []).append((m, rects, changed))

    for (pal_x, pal_y, bpp), entries in by_clut.items():
        if not any(changed for _m, _rects, changed in entries):
            continue
        clut = entries[0][0]["clut"]
        if not clut or len(clut) < COLORS[bpp]:
            raise TextureError(f"no palette kept for the texture at palette {pal_x},{pal_y}: import the model again")
        pal = Palette(clut[:COLORS[bpp]])
        new_words = set()
        for m, _rects, changed in entries:
            for r in changed:
                new_words.update(to_word(*t) for t in texels(m["page"], r))
        if pal.holds(new_words):
            for m, _rects, changed in entries:
                page_x, page_y = m["key"][0], m["key"][1]
                blocks += [encode_rect(m["page"], r, page_x, page_y, bpp, pal) for r in changed]
            continue
        # New colors: one palette for everything the model draws with this one.
        every = []
        for m, rects, _changed in entries:
            for r in rects:
                every += [to_word(*t) for t in texels(m["page"], r)]
        made = median_cut(every, COLORS[bpp])
        # A color the old palette had keeps its old word, semi-transparency bit and all.
        old = {color_key(w): w for w in reversed(clut[:COLORS[bpp]])}
        pal = Palette([old.get(color_key(w), w) for w in made])
        for m, rects, _changed in entries:
            page_x, page_y = m["key"][0], m["key"][1]
            blocks += [encode_rect(m["page"], r, page_x, page_y, bpp, pal) for r in rects]
        blocks.append(clut_block(pal_x, pal_y, pal.words))
        notes.append(f"palette {pal_x},{pal_y} made again for the new colors ({COLORS[bpp]} at most)")
    return blocks, notes


def tim_block(block):
    x, y, w, h, words = block
    body = struct.pack(f"<{len(words)}H", *words)
    return struct.pack("<II", 0x10, 2) + struct.pack("<IHHHH", 12 + len(body), x, y, w, h) + body


def write_vrm(blocks):
    out = bytearray(struct.pack("<I", 0x20))
    for b in blocks:
        tim = tim_block(b)
        out += struct.pack("<I", len(tim)) + tim
    out += struct.pack("<I", 0)
    return bytes(out)
