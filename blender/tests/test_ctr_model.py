# SPDX-License-Identifier: GPL-2.0-only
"""The .ctr reader and writer without Blender: python3 blender/tests/test_ctr_model.py"""

import os
import random
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "io_scene_ctr"))

import ctr_model as cm  # noqa: E402
import vram as vr  # noqa: E402


def cube_faces():
    v = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = []
    for a, b, c, d in quads:
        tris += [(a, b, c), (a, c, d)]
    return [tuple(p * 40.0 - 20.0 for p in q) for q in v], tris


def build(anim=False, textured=False):
    pts, tris = cube_faces()
    faces = []
    layouts = []
    for i, (a, b, c) in enumerate(tris):
        tex = 0
        if textured and i % 2 == 0:
            layouts.append(cm.TextureLayout(((i, 0), (i, 16), (i + 8, 16), (i + 8, 16)), 3, 250, 9, 0, 3, 0))
            tex = len(layouts)
        faces.append((((a, i % 5), (b, (i + 1) % 5), (c, (i + 2) % 5)), tex, i % 3 != 0))
    commands, order = cm.encode_commands(faces, slots=4)
    mesh = cm.Mesh("cube_hi")
    mesh.commands = commands
    mesh.colors = [(20 * k, 255 - 20 * k, 7 * k, 0) for k in range(5)]
    mesh.color_cache = len(mesh.colors)
    mesh.layouts = layouts
    if anim:
        per = [[tuple(c * (1 + f / 10) for c in pts[v]) for v in order] for f in range(3)]
        mesh.scale, frames = cm.quantize(per)
        mesh.anims = [cm.Anim("idle", 3, frames[:2]), cm.Anim("turn", 1, frames[2:])]
    else:
        mesh.scale, frames = cm.quantize([[pts[v] for v in order]])
        mesh.frame = frames[0]
    model = cm.Model("cube")
    model.event = 3
    model.meshes = [mesh]
    return model, faces, order, pts


class ModelTests(unittest.TestCase):
    def test_round_trip_static(self):
        model, faces, order, pts = build(textured=True)
        raw = cm.write_model(model)
        back = cm.read_model(raw)
        self.assertEqual(back.name, "cube")
        self.assertEqual(back.event, 3)
        m = back.meshes[0]
        self.assertEqual(m.commands, model.meshes[0].commands)
        self.assertEqual(m.colors, model.meshes[0].colors)
        self.assertEqual([l.pack() for l in m.layouts], [l.pack() for l in model.meshes[0].layouts])
        self.assertEqual(m.frame.verts, model.meshes[0].frame.verts)
        self.assertEqual(cm.write_model(back), raw)

    def test_triangles_are_the_faces(self):
        model, faces, order, pts = build(textured=True)
        tris = cm.triangles(model.meshes[0])
        self.assertEqual(len(tris), len(faces))
        for t, (corners, tex, cull) in zip(tris, faces):
            self.assertEqual([(order[e], c) for e, c in t.corners], list(corners))
            self.assertEqual(t.tex, tex)
            self.assertEqual(t.cull, cull)
            if tex:
                lay = model.meshes[0].layouts[tex - 1]
                # Face order (a, b, c) holds layout UVs 0, 2, 1.
                self.assertEqual(t.uv, [lay.uv[0], lay.uv[2], lay.uv[1]])

    def test_positions_survive_quantizing(self):
        model, faces, order, pts = build()
        m = model.meshes[0]
        got = m.frame.positions(m.scale)
        for e, p in enumerate(got):
            want = pts[order[e]]
            for a in range(3):
                self.assertAlmostEqual(p[a], want[a], delta=m.scale[a] / cm.MODEL_UNIT)

    def test_animated_round_trip(self):
        model, *_ = build(anim=True)
        raw = cm.write_model(model)
        back = cm.read_model(raw)
        m = back.meshes[0]
        self.assertEqual([a.name for a in m.anims], ["idle", "turn"])
        self.assertEqual([len(a.frames) for a in m.anims], [2, 1])
        want = [f.verts for f in model.meshes[0].frames()]
        self.assertEqual([f.verts for f in m.frames()], want)
        self.assertEqual(cm.write_model(back), raw)

    def test_interpolated_frame_count(self):
        model, *_ = build(anim=True)
        model.meshes[0].anims[0].num_frames_raw = 0x8000 | 3   # 3 shown, (3-1)//2+1 = 2 stored
        back = cm.read_model(cm.write_model(model))
        self.assertEqual(back.meshes[0].anims[0].num_frames_raw, 0x8003)
        self.assertEqual(len(back.meshes[0].anims[0].frames), 2)

    def test_pointer_map(self):
        model, *_ = build(textured=True)
        raw = cm.write_model(model)
        data, ptrs = cm.read_container(raw)
        self.assertTrue(ptrs)
        for p in ptrs:
            value = struct.unpack_from("<I", data, p)[0]
            self.assertTrue(0 < value < len(data), hex(p))
        # Every pointer field the header holds is in the map.
        self.assertIn(0x14, ptrs)
        for off in (0x20, 0x28, 0x2C):
            self.assertIn(0x18 + off, ptrs)

    def test_stack_slots_stay_in_the_scratchpad(self):
        rnd = random.Random(1)
        faces = [(tuple((rnd.randrange(500), 0) for _ in range(3)), 0, True) for _ in range(2000)]
        faces = [f for f in faces if len({c[0] for c in f[0]}) == 3]
        commands, order = cm.encode_commands(faces)
        self.assertTrue(all(((c >> 16) & 0xFF) < cm.STACK_SLOTS for c in commands))
        mesh = cm.Mesh()
        mesh.commands = commands
        mesh.colors = [(1, 2, 3, 0)]
        mesh.frame = cm.Frame((0, 0, 0), [(0, 0, 0)] * len(order))
        tris = cm.triangles(mesh)
        self.assertEqual([[order[e] for e, _ in t.corners] for t in tris], [[c[0] for c in f[0]] for f in faces])

    def test_decompress(self):
        # Two vertices: the first sets x=10 (8 bits), z/y by base; the second adds to them.
        def delta(bits, base):
            bx, bz, by = bits
            px, pz, py = base
            return ((((px // 2) & 0x7F) << 25) | ((pz & 0xFF) << 17) | ((py & 0xFF) << 9)
                    | (bx << 6) | (bz << 3) | by)
        deltas = [delta((7, 0, 0), (0, 5, 6)), delta((1, 0, 0), (2, 1, 1))]
        bits = ""
        bits += format(10, "08b") + "0" + "0"            # v0: x = 10, z += 0 + 5, y += 0 + 6
        bits += "01" + "0" + "1"                          # v1: x += 1 + 2, z += 0 + 1, y += -1 + 1
        bits = bits.ljust(32, "0")
        stream = struct.pack("<I", int(bits, 2))
        verts = cm.decompress_frame(stream, deltas)
        self.assertEqual(verts, [(10, 6, 5), (13, 6, 6)])

    def strip_mesh(self, commands, nverts):
        mesh = cm.Mesh()
        mesh.commands = commands
        mesh.colors = [(k, k, k, 0) for k in range(8)]
        mesh.layouts = [cm.TextureLayout(((1, 2), (3, 4), (5, 6), (5, 6)), page_x=1),
                        cm.TextureLayout(((7, 8), (9, 10), (11, 12), (11, 12)), page_x=2)]
        mesh.frame = cm.Frame((0, 0, 0), [(i, 0, 0) for i in range(nverts)])
        return mesh

    def cmd(self, flags, slot, color=0, tex=0):
        return (flags << 24) | (slot << 16) | (color << 9) | tex

    def test_strip_rules(self):
        S, L = cm.CMD_NEW_STRIP, cm.CMD_SWAP
        commands = [
            self.cmd(S, 1, 0, 1),   # the strip's first command: the first triangle's texture
            self.cmd(L, 2, 1, 0),   # swap before the fourth vertex does nothing
            self.cmd(0, 3, 2, 2),
            self.cmd(L, 4, 3, 2),   # fourth vertex with swap: (v1, v3, v4), not (v2, v3, v4)
        ]
        tris = cm.triangles(self.strip_mesh(commands, 4))
        self.assertEqual(len(tris), 2)
        self.assertEqual(tris[0].tex, 1)
        self.assertEqual(sorted(e for e, _ in tris[0].corners), [0, 1, 2])
        self.assertEqual(tris[1].tex, 2)
        self.assertEqual(sorted(e for e, _ in tris[1].corners), [0, 2, 3])

    def test_color_only_command(self):
        S = cm.CMD_NEW_STRIP
        commands = [self.cmd(S, 1, 1), self.cmd(0, 2, 1), (5 << 9) | (6 << 2), self.cmd(0, 3, 7)]
        mesh = self.strip_mesh(commands, 3)
        self.assertEqual(mesh.vertex_count(), 3)
        t = cm.triangles(mesh)[0]
        # It recolors the strip's last two vertices (5, 6), then v3 brings its own (7).
        self.assertEqual(sorted(c for _, c in t.corners), [5, 6, 7])

    def test_axis_order(self):
        # Stored bytes are (x, z, y): the second byte is the model's Z.
        f = cm.Frame((0, 10, 20), [(1, 2, 3)])
        x, y, z = f.positions((4096, 4096, 4096))[0]
        self.assertEqual((x, y, z), (1.0, 13.0, 22.0))
        scale, frames = cm.quantize([[(1.0, 13.0, 22.0), (2.0, 14.0, 25.0)]])
        back = frames[0].positions(scale)
        self.assertAlmostEqual(back[1][2], 25.0, delta=scale[2] / cm.MODEL_UNIT)

    def test_layouts_shared_across_turns(self):
        layouts, index = [], {}
        key = (9, 0, 3, 250, 0, 3)
        c1, t1 = cm.layout_for(((0, 0), (1, 0), (2, 0)), ((1, 1), (2, 2), (3, 3)), key, layouts, index)
        c2, t2 = cm.layout_for(((1, 0), (2, 0), (0, 0)), ((2, 2), (3, 3), (1, 1)), key, layouts, index)
        self.assertEqual((t1, t2, len(layouts)), (1, 1, 1))
        self.assertEqual(c1, c2)

    def test_skin_ini(self):
        ini = cm.skin_ini("Gold  Crash", "crash")
        self.assertIn("kind = skin", ini)
        self.assertIn("character = crash", ini)
        self.assertIn("name = Gold Crash", ini)
        with self.assertRaises(cm.CtrError):
            cm.skin_ini("x", "spyro")
        self.assertEqual(cm.safe_folder_name("../Gold: Crash"), "Gold Crash")
        with self.assertRaises(cm.CtrError):
            cm.safe_folder_name("..")

    def test_too_big(self):
        with self.assertRaises(cm.CtrError):
            cm.quantize([[(0, 0, 0), (100000, 0, 0)]])


class VramTests(unittest.TestCase):
    def tim(self, bpp, x, y, w, h, words, clut=None):
        flags = bpp | (8 if clut else 0)
        out = struct.pack("<II", 0x10, flags)
        if clut:
            cx, cy, cw, cwords = clut
            out += struct.pack("<IHHHH", 12 + 2 * len(cwords), cx, cy, cw, 1) + struct.pack(f"<{len(cwords)}H", *cwords)
        out += struct.pack("<IHHHH", 12 + 2 * len(words), x, y, w, h) + struct.pack(f"<{len(words)}H", *words)
        return out

    def test_4bit_page(self):
        clut = [0] + [0x7FFF] + [0x001F] * 14
        words = [0x2110] * (64 * 4)  # texels 0,1,1,2 per halfword
        data = self.tim(0, 576, 0, 64, 4, words, (16 * 3, 250, 16, clut))
        vrm = struct.pack("<II", 0x20, len(data)) + data + struct.pack("<I", 0)
        v = vr.Vram().load(vrm)
        rgba = v.page_rgba(9, 0, 3, 250, 0)
        self.assertEqual(rgba[0:4], bytes([0, 0, 0, 0]))           # index 0, color 0: transparent
        self.assertEqual(rgba[4:8], bytes([255, 255, 255, 255]))   # index 1: white
        self.assertEqual(rgba[12:16], bytes([255, 0, 0, 255]))     # index 2: 0x001F is red


if __name__ == "__main__":
    unittest.main()
