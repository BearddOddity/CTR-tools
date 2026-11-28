# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""PlayStation VRAM from CTR's .vrm and plain .tim files, and texture pages read out of it.

A .vrm is 0x20, then [u32 size][TIM] pairs (the game loads two), ended by a 0. A TIM is 0x10, flags
(bits 0-2 pixel mode, bit 3 = a CLUT block), then the CLUT block and the image block, each
[u32 bytes][u16 x][u16 y][u16 w][u16 h][halfwords]. VRAM is 1024 x 512 halfwords.
"""

import struct

WIDTH = 1024
HEIGHT = 512


class VramError(Exception):
    pass


class Vram:
    def __init__(self):
        self.words = [0] * (WIDTH * HEIGHT)
        self.filled = []   # (x, y, w, h) rectangles a file wrote

    def blit(self, x, y, w, h, halfwords):
        for row in range(h):
            yy = y + row
            if not 0 <= yy < HEIGHT:
                continue
            base = yy * WIDTH
            src = row * w
            for col in range(w):
                xx = x + col
                if 0 <= xx < WIDTH:
                    self.words[base + xx] = halfwords[src + col]
        self.filled.append((x, y, w, h))

    def load_tim(self, data, at=0):
        """Put one TIM's blocks where they belong; returns the offset after it."""
        magic, flags = struct.unpack_from("<II", data, at)
        if magic != 0x10:
            raise VramError("not a TIM image")
        p = at + 8
        blocks = 2 if flags & 8 else 1
        for _ in range(blocks):
            size, x, y, w, h = struct.unpack_from("<IHHHH", data, p)
            count = w * h
            if p + 12 + count * 2 > len(data):
                raise VramError("TIM block runs past the end of the file")
            self.blit(x, y, w, h, struct.unpack_from(f"<{count}H", data, p + 12))
            p += size
        return p

    def load(self, data):
        """A .vrm (several TIMs) or a single .tim."""
        if len(data) >= 4 and struct.unpack_from("<I", data, 0)[0] == 0x20:
            p = 4
            while p + 4 <= len(data):
                size = struct.unpack_from("<I", data, p)[0]
                if size == 0:
                    break
                self.load_tim(data, p + 4)
                p += 4 + size
        else:
            self.load_tim(data, 0)
        return self

    def load_file(self, path):
        with open(path, "rb") as f:
            return self.load(f.read())

    def word(self, x, y):
        return self.words[(y % HEIGHT) * WIDTH + (x % WIDTH)]

    def page_rgba(self, page_x, page_y, pal_x, pal_y, bpp):
        """A 256 x 256 texture page as RGBA bytes (top row first), as the GPU samples it.

        bpp: 0 = 4 bit with a 16 color CLUT, 1 = 8 bit with 256 colors, 2 = 15 bit direct.
        Color 0x0000 is transparent, as on the PlayStation.
        """
        x0 = page_x * 64
        y0 = page_y * 256
        cx = pal_x * 16
        out = bytearray(256 * 256 * 4)
        clut = None
        if bpp in (0, 1):
            n = 16 if bpp == 0 else 256
            clut = [self.word(cx + i, pal_y) for i in range(n)]
        for v in range(256):
            row = (v * 256) * 4
            for u in range(256):
                if bpp == 0:
                    hw = self.word(x0 + (u >> 2), y0 + v)
                    c = clut[(hw >> ((u & 3) * 4)) & 0xF]
                elif bpp == 1:
                    hw = self.word(x0 + (u >> 1), y0 + v)
                    c = clut[(hw >> ((u & 1) * 8)) & 0xFF]
                else:
                    c = self.word(x0 + u, y0 + v)
                o = row + u * 4
                out[o] = ((c & 0x1F) * 527 + 23) >> 6
                out[o + 1] = (((c >> 5) & 0x1F) * 527 + 23) >> 6
                out[o + 2] = (((c >> 10) & 0x1F) * 527 + 23) >> 6
                out[o + 3] = 0 if c == 0 else 255
        return bytes(out)


def load_vram(paths):
    vram = Vram()
    for p in paths:
        vram.load_file(p)
    return vram
