# SPDX-License-Identifier: GPL-2.0-only
"""Repainted pages to VRAM blocks, without Blender: python blender/tests/test_textures.py"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "io_scene_ctr"))

import textures as tx  # noqa: E402
import vram as vr  # noqa: E402


def page_of(fill):
    return bytearray(bytes(fill) * (256 * 256))


def paint(page, rect, rgba):
    u0, v0, u1, v1 = rect
    for v in range(v0, v1):
        for u in range(u0, u1):
            o = v * 1024 + u * 4
            page[o:o + 4] = bytes(rgba)



class TextureTests(unittest.TestCase):
    def test_words(self):
        self.assertEqual(tx.to_word(0, 0, 0, 0), 0)
        self.assertEqual(tx.to_word(0, 0, 0, 255), 0x8000)
        self.assertEqual(tx.to_word(255, 0, 0, 255), 0x001F)
        self.assertEqual(tx.word_rgb(0x7FFF), (248, 248, 248))

    def test_rect_on_halfwords(self):
        self.assertEqual(tx.rect_for([(5, 10), (9, 12), (6, 20)], 0), (4, 10, 12, 21))
        self.assertEqual(tx.rect_for([(5, 10), (9, 12), (6, 20)], 1), (4, 10, 10, 21))
        self.assertEqual(tx.rect_for([(5, 10), (9, 12), (6, 20)], 2), (5, 10, 10, 21))
        self.assertEqual(tx.rect_for([(250, 0), (255, 255), (252, 3)], 0), (248, 0, 256, 256))

    def test_drop_contained(self):
        self.assertEqual(tx.drop_contained([(0, 0, 8, 8), (2, 2, 4, 4), (4, 0, 12, 4)]),
                         [(0, 0, 8, 8), (4, 0, 12, 4)])

    def test_palette(self):
        pal = tx.Palette([0, 0x001F, 0x03E0, 0x7C00])
        self.assertEqual(pal.index(0x03E0), 2)
        self.assertEqual(pal.index(0x001E), 1)     # nearest
        self.assertEqual(pal.index(0), 0)
        self.assertTrue(pal.holds({0, 0x7C00}))
        self.assertFalse(pal.holds({0x1234}))

    def test_median_cut(self):
        words = [0] * 5 + [0x001F] * 10 + [0x7C00] * 10 + [0x03E0] * 3
        pal = tx.median_cut(words, 16)
        self.assertEqual(len(pal), 16)
        self.assertEqual(pal[0], 0)
        for w in (0x001F, 0x7C00, 0x03E0):
            self.assertIn(w, pal)
        self.assertEqual(len(set(tx.median_cut([0x001F] * 4 + [0x7C00 + i for i in range(30)], 16))), 16 - 0)

    def test_unchanged_writes_nothing(self):
        page = page_of((248, 0, 0, 255))
        m = {"key": (9, 0, 3, 250, 2, 0), "page": page, "orig": bytes(page), "clut": None, "rects": [(0, 0, 16, 16)]}
        self.assertEqual(tx.vram_blocks([m]), ([], []))

    def test_16bit(self):
        orig = page_of((248, 0, 0, 255))
        page = bytearray(orig)
        paint(page, (2, 3, 6, 5), (0, 248, 0, 255))
        m = {"key": (9, 0, 0, 0, 2, 0), "page": page, "orig": bytes(orig), "clut": None,
             "rects": [(0, 0, 16, 16), (40, 40, 48, 48)]}
        blocks, notes = tx.vram_blocks([m])
        self.assertEqual(notes, [])
        self.assertEqual([b[:4] for b in blocks], [(9 * 64, 0, 16, 16)])
        self.assertEqual(blocks[0][4][3 * 16 + 2], 0x03E0)
        self.assertEqual(blocks[0][4][0], 0x001F)

    def test_4bit_old_palette(self):
        clut = [0, 0x001F, 0x03E0] + [0x7C00] * 13
        orig = page_of((248, 0, 0, 255))
        page = bytearray(orig)
        paint(page, (0, 0, 3, 2), (0, 248, 0, 255))
        paint(page, (3, 0, 4, 1), (0, 0, 0, 0))
        m = {"key": (9, 0, 3, 250, 0, 0), "page": page, "orig": bytes(orig), "clut": clut, "rects": [(0, 0, 8, 4)]}
        blocks, notes = tx.vram_blocks([m])
        self.assertEqual(notes, [])
        self.assertEqual(len(blocks), 1)
        x, y, w, h, words = blocks[0]
        self.assertEqual((x, y, w, h), (9 * 64, 0, 2, 4))
        self.assertEqual(words[0], 0x0222)          # texels 2,2,2,0
        self.assertEqual(words[1], 0x1111)
        # Read back through a VRAM that holds the old palette.
        vrm = tx.write_vrm([tx.clut_block(3, 250, clut)] + blocks)
        got = vr.Vram().load(vrm).page_rgba(9, 0, 3, 250, 0)
        for v in range(4):
            for u in range(8):
                o = v * 1024 + u * 4
                self.assertEqual(tx.to_word(*got[o:o + 4]), tx.to_word(*page[o:o + 4]), (u, v))

    def test_8bit_new_palette(self):
        clut = [0, 0x001F] + [0x001F] * 254
        orig = page_of((248, 0, 0, 255))
        page = bytearray(orig)
        colors = [(r * 8, g * 8, 0, 255) for r in range(4) for g in range(4)]
        for i, c in enumerate(colors):
            paint(page, (i, 0, i + 1, 1), c)
        a = {"key": (9, 0, 3, 250, 1, 0), "page": page, "orig": bytes(orig), "clut": clut, "rects": [(0, 0, 16, 2)]}
        other = page_of((248, 0, 0, 255))
        b = {"key": (10, 0, 3, 250, 1, 0), "page": other, "orig": bytes(other), "clut": clut, "rects": [(0, 0, 4, 4)]}
        blocks, notes = tx.vram_blocks([a, b])
        self.assertEqual(len(notes), 1)
        # Both pages drawn with the palette are written again, then the palette.
        self.assertEqual([bl[:4] for bl in blocks], [(9 * 64, 0, 8, 2), (10 * 64, 0, 2, 4), (48, 250, 256, 1)])
        got = vr.Vram().load(tx.write_vrm(blocks))
        pa = got.page_rgba(9, 0, 3, 250, 1)
        pb = got.page_rgba(10, 0, 3, 250, 1)
        for v in range(2):
            for u in range(16):
                o = v * 1024 + u * 4
                self.assertEqual(tx.to_word(*pa[o:o + 4]), tx.to_word(*page[o:o + 4]), (u, v))
        self.assertEqual(tx.to_word(*pb[0:4]), 0x001F)

    def test_semi_transparent_entries(self):
        # Palettes often set bit 15 (semi-transparency) on their colors: a painted color matches them anyway.
        clut = [0, 0x8555, 0x801F] + [0x9C00] * 13
        orig = page_of((248, 0, 0, 255))
        page = bytearray(orig)
        paint(page, (0, 0, 2, 1), tx.word_rgb(0x0555) + (255,))
        m = {"key": (9, 0, 3, 250, 0, 0), "page": page, "orig": bytes(orig), "clut": clut, "rects": [(0, 0, 4, 1)]}
        blocks, notes = tx.vram_blocks([m])
        self.assertEqual(notes, [])
        self.assertEqual(blocks[0][4], [0x2211])
        # A rebuilt palette keeps the old words of the colors it still has.
        paint(page, (2, 0, 3, 1), (0, 248, 0, 255))
        blocks, notes = tx.vram_blocks([m])
        self.assertEqual(len(notes), 1)
        pal = blocks[-1][4]
        self.assertIn(0x8555, pal)
        self.assertNotIn(0x0555, pal)

    def test_missing_palette(self):
        orig = page_of((248, 0, 0, 255))
        page = bytearray(orig)
        paint(page, (0, 0, 1, 1), (0, 248, 0, 255))
        m = {"key": (9, 0, 3, 250, 0, 0), "page": page, "orig": bytes(orig), "clut": None, "rects": [(0, 0, 4, 4)]}
        with self.assertRaises(tx.TextureError):
            tx.vram_blocks([m])

    def test_vrm_layout(self):
        data = tx.write_vrm([(64, 0, 2, 1, [1, 2])])
        self.assertEqual(struct.unpack_from("<I", data, 0)[0], 0x20)
        size = struct.unpack_from("<I", data, 4)[0]
        self.assertEqual(size, len(data) - 12)
        magic, flags, bsize, x, y, w, h = struct.unpack_from("<IIIHHHH", data, 8)
        self.assertEqual((magic, flags, bsize, x, y, w, h), (0x10, 2, 16, 64, 0, 2, 1))
        self.assertEqual(struct.unpack_from("<I", data, len(data) - 4)[0], 0)


if __name__ == "__main__":
    unittest.main()
