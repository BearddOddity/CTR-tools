# SPDX-License-Identifier: GPL-2.0-only
"""The add-on inside Blender: blender -b --python-exit-code 1 --python blender/tests/test_blender.py
(or a Python with the bpy module: python blender/tests/test_blender.py)."""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import io_scene_ctr  # noqa: E402
from io_scene_ctr import ctr_model as cm  # noqa: E402
from io_scene_ctr.export_ctr import export_ctr, export_skin, gather_objects  # noqa: E402
from io_scene_ctr.import_ctr import import_ctr  # noqa: E402
from io_scene_ctr import textures as tx  # noqa: E402
from io_scene_ctr import vram as vr  # noqa: E402
from test_ctr_model import VramTests, build  # noqa: E402


def tri_set(mesh):
    """Each triangle as world positions (rounded) with its corner colors, order-free per face."""
    frames = mesh.frames()
    pos = frames[0].positions(mesh.scale)
    out = []
    for t in cm.triangles(mesh):
        corners = [(tuple(round(c, 1) for c in pos[e]), mesh.colors[ci][:3]) for e, ci in t.corners]
        i = corners.index(min(corners))
        out.append((tuple(corners[i:] + corners[:i]), t.cull, bool(t.tex)))
    return sorted(out)


class BlenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            io_scene_ctr.register()
        except ValueError:
            pass
        cls.tmp = tempfile.mkdtemp()

    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def write(self, model, name):
        path = os.path.join(self.tmp, name)
        cm.write_model_file(path, model)
        return path

    def test_import_export_static(self):
        model, *_ = build(textured=True)
        src = self.write(model, "cube.ctr")
        vram = VramTests().tim(0, 576, 0, 64, 4, [0x2110] * 256, (48, 250, 16, [0] + [0x7FFF] * 15))
        vpath = os.path.join(self.tmp, "cube.tim")
        with open(vpath, "wb") as f:
            f.write(vram)
        _model, objs = import_ctr(bpy.context, src, [vpath], 0.01)
        self.assertEqual(len(objs), 1)
        obj = objs[0]
        self.assertEqual(len(obj.data.polygons), 12)
        mats = [m.name for m in obj.data.materials]
        self.assertIn("ctr_untextured", mats)
        self.assertTrue(any(m.startswith("ctr_p9.0_c3.250") for m in mats))
        self.assertTrue(any(m.node_tree.nodes.get("Image Texture") and m.node_tree.nodes["Image Texture"].image
                            for m in obj.data.materials if m.name != "ctr_untextured"))

        out = os.path.join(self.tmp, "cube_out.ctr")
        back_model, stats = export_ctr(bpy.context, out, [obj])
        back = cm.read_model_file(out)
        self.assertEqual(back.name, "cube")
        self.assertEqual(back.event, 3)
        self.assertEqual(tri_set(back.meshes[0]), tri_set(model.meshes[0]))
        # The same UVs, page and palette on every textured triangle.
        want = sorted(l.pack() for l in model.meshes[0].layouts)
        got = sorted(l.pack() for l in back.meshes[0].layouts)
        self.assertEqual([g[2:4] + g[6:8] for g in got], [w[2:4] + w[6:8] for w in want])

    def test_import_export_animated(self):
        model, *_ = build(anim=True)
        src = self.write(model, "anim.ctr")
        _m, objs = import_ctr(bpy.context, src, [], 0.01)
        obj = objs[0]
        keys = [k.name for k in obj.data.shape_keys.key_blocks]
        self.assertEqual(keys, ["Basis", "idle|000", "idle|001", "turn|000"])
        out = os.path.join(self.tmp, "anim_out.ctr")
        export_ctr(bpy.context, out, [obj])
        back = cm.read_model_file(out)
        m = back.meshes[0]
        self.assertEqual([(a.name, len(a.frames)) for a in m.anims], [("idle", 2), ("turn", 1)])
        for fa, fb in zip(model.meshes[0].frames(), m.frames()):
            pa = sorted(tuple(round(c) for c in p) for p in fa.positions(model.meshes[0].scale))
            pb = sorted(tuple(round(c) for c in p) for p in fb.positions(m.scale))
            self.assertEqual(sorted(set(pa)), sorted(set(pb)))

    def test_new_mesh_as_skin(self):
        bpy.ops.mesh.primitive_monkey_add(size=0.5)
        obj = bpy.context.active_object
        obj.data.color_attributes.new("Col", "BYTE_COLOR", "CORNER")
        mods = os.path.join(self.tmp, "mods")
        folder, model, stats = export_skin(bpy.context, mods, "Gold Crash", "crash", "skin", [obj])
        self.assertEqual(folder, os.path.join(mods, "Gold Crash"))
        with open(os.path.join(folder, "mod.ini")) as f:
            ini = f.read()
        self.assertIn("character = crash", ini)
        back = cm.read_model_file(os.path.join(folder, "model.ctr"))
        self.assertEqual(len(cm.triangles(back.meshes[0])), sum(len(p.vertices) - 2 for p in obj.data.polygons))

    def test_own_texture_refused(self):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        mat = bpy.data.materials.new("mine")
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.new("mine", 4, 4)
        obj.data.materials.append(mat)
        with self.assertRaises(cm.CtrError):
            export_ctr(bpy.context, os.path.join(self.tmp, "x.ctr"), [obj])

    def _textured_import(self):
        model, *_ = build(textured=True)
        src = self.write(model, "tex.ctr")
        clut = [0] + [0x7FFF] + [0x001F] * 14
        data = VramTests().tim(0, 576, 0, 64, 4, [0x2110] * 256, (48, 250, 16, clut))
        vpath = os.path.join(self.tmp, "tex.tim")
        with open(vpath, "wb") as f:
            f.write(data)
        _model, objs = import_ctr(bpy.context, src, [vpath], 0.01)
        mat = next(m for m in objs[0].data.materials if "ctr_page_x" in m)
        return objs, mat, data

    def _set_texel(self, img, u, v, rgba):
        px = [0.0] * (256 * 256 * 4)
        img.pixels.foreach_get(px)
        o = ((255 - v) * 256 + u) * 4
        px[o:o + 4] = [c / 255.0 for c in rgba]
        img.pixels.foreach_set(px)

    def test_skin_textures(self):
        import json
        objs, mat, tim = self._textured_import()
        rects = [tuple(r) for r in json.loads(mat["ctr_rects"])]
        self.assertTrue(rects)
        self.assertEqual(len(mat["ctr_clut"]), 16)
        img = mat.node_tree.nodes["Image Texture"].image
        mods = os.path.join(self.tmp, "mods_tex")

        # Nothing painted: no textures.vrm.
        folder, _m, stats = export_skin(bpy.context, mods, "Tex", "crash", "skin", objs)
        self.assertFalse(os.path.exists(os.path.join(folder, "textures.vrm")))

        # A color the palette holds: the old palette, only the rectangle painted.
        u0, v0 = rects[0][0], rects[0][1]
        self._set_texel(img, u0, v0, (248, 248, 248, 255))
        folder, _m, stats = export_skin(bpy.context, mods, "Tex", "crash", "skin", objs)
        path = os.path.join(folder, "textures.vrm")
        with open(path, "rb") as f:
            vrm = f.read()
        v = vr.Vram().load(tim).load(vrm)
        page = v.page_rgba(9, 0, 3, 250, 0)
        o = v0 * 1024 + u0 * 4
        self.assertEqual(tx.to_word(*page[o:o + 4]), 0x7FFF)
        # Every block lies inside the racer's rectangles, in VRAM halfwords.
        allowed = [(576 + r[0] // 4, r[1], 576 + r[2] // 4, r[3]) for r in rects]
        p = 4
        while True:
            size = int.from_bytes(vrm[p:p + 4], "little")
            if not size:
                break
            x, y, w, h = (int.from_bytes(vrm[p + 16 + 2 * i:p + 18 + 2 * i], "little") for i in range(4))
            self.assertTrue(any(a[0] <= x and a[1] <= y and x + w <= a[2] and y + h <= a[3] for a in allowed))
            p += 4 + size

        # A new color: the palette is made again and written too.
        self._set_texel(img, u0 + 1, v0, (0, 248, 0, 255))
        folder, _m, stats = export_skin(bpy.context, mods, "Tex", "crash", "skin", objs)
        self.assertTrue(any("palette" in n for n in stats[0]["texture_notes"]))
        with open(path, "rb") as f:
            v = vr.Vram().load(tim).load(f.read())
        page = v.page_rgba(9, 0, 3, 250, 0)
        self.assertEqual(tx.to_word(*page[o + 4:o + 8]), 0x03E0)
        self.assertEqual(tx.to_word(*page[o:o + 4]), 0x7FFF)

        # Undo the paint: the old textures.vrm goes.
        img.pixels.foreach_set(list(bpy.data.images[mat["ctr_orig"]].pixels))
        export_skin(bpy.context, mods, "Tex", "crash", "skin", objs)
        self.assertFalse(os.path.exists(path))

    def test_paste_texture(self):
        objs, mat, _tim = self._textured_import()
        pic = bpy.data.images.new("pic", 4, 4, alpha=True)
        pic.pixels.foreach_set([0.0, 1.0, 0.0, 1.0] * 16)
        pic.filepath_raw = os.path.join(self.tmp, "pic.png")
        pic.file_format = "PNG"
        pic.save()
        bpy.context.view_layer.objects.active = objs[0]
        objs[0].active_material_index = list(objs[0].data.materials).index(mat)
        self.assertEqual(bpy.ops.ctr.paste_texture(filepath=pic.filepath_raw), {"FINISHED"})
        img = mat.node_tree.nodes["Image Texture"].image
        px = [0.0] * (256 * 256 * 4)
        img.pixels.foreach_get(px)
        greens = sum(1 for i in range(0, len(px), 4) if px[i + 1] > 0.9 and px[i] < 0.1)
        self.assertGreater(greens, 0)

    def test_import_from_disc(self):
        import test_disc
        tim = VramTests().tim(0, 576, 0, 64, 4, [0x2110] * 256, (48, 250, 16, [0] + [0x7FFF] * 15))
        vrm = test_disc.struct.pack("<II", 0x20, len(tim)) + tim + b"\0\0\0\0"
        model, *_ = build(textured=True)
        big = test_disc.bigfile({test_disc.CRASH: cm.write_model(model), test_disc.SHARED: vrm})
        folder = os.path.join(self.tmp, "disc")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "CTR.iso"), "wb") as f:
            f.write(test_disc.iso(big))
        io_scene_ctr.set_disc_path(bpy.context, folder)
        items = io_scene_ctr._model_items(None, bpy.context)
        self.assertEqual([i[1] for i in items], ["racers/hi/crash.ctr"])
        self.assertEqual(bpy.ops.import_scene.ctr_disc(model=items[0][0]), {"FINISHED"})
        obj = bpy.context.view_layer.objects.active
        self.assertEqual(obj["ctr_disc_entry"], "models/racers/hi/crash.ctr")
        self.assertTrue(any(m.get("ctr_clut") for m in obj.data.materials))

    def test_operators_registered(self):
        self.assertTrue(hasattr(bpy.ops.import_scene, "ctr"))
        self.assertTrue(hasattr(bpy.ops.export_scene, "ctr"))
        self.assertTrue(hasattr(bpy.ops.ctr, "export_skin"))
        model, *_ = build()
        src = self.write(model, "op.ctr")
        self.assertEqual(bpy.ops.import_scene.ctr(filepath=src), {"FINISHED"})
        out = os.path.join(self.tmp, "op_out.ctr")
        bpy.ops.object.select_all(action="SELECT")
        self.assertEqual(bpy.ops.export_scene.ctr(filepath=out), {"FINISHED"})
        self.assertTrue(os.path.getsize(out) > 0)


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
