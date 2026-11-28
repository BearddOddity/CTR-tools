# SPDX-License-Identifier: GPL-2.0-only
"""Import models check_disc.py --extract wrote, export them again, and render each:

    blender -b --python-exit-code 1 --python blender/tools/blender_check.py -- <disc-check folder>
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

import io_scene_ctr  # noqa: E402
from io_scene_ctr import ctr_model as cm  # noqa: E402
from io_scene_ctr.export_ctr import export_ctr  # noqa: E402
from io_scene_ctr.import_ctr import import_ctr  # noqa: E402


def render(path, objs):
    scene = bpy.context.scene
    # EEVEE draws the materials as the add-on builds them: texture x vertex color, and vertex color alone
    # on untextured faces (Workbench would show those grey).
    engines = {e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    scene.render.engine = next(e for e in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "BLENDER_WORKBENCH") if e in engines)
    if scene.render.engine == "BLENDER_WORKBENCH":
        scene.display.shading.color_type = "TEXTURE"
        scene.display.shading.light = "FLAT"
    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world
    world.color = (1.0, 1.0, 1.0)
    try:
        bg = world.node_tree.nodes.get("Background")
        bg.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        bg.inputs["Strength"].default_value = 1.0
    except AttributeError:
        pass
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x = scene.render.resolution_y = 640
    scene.render.film_transparent = False
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    mid, size = (lo + hi) / 2, max((hi - lo).length, 1e-3)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scene.collection.objects.link(cam)
    # Front three-quarter view: CTR's -Z is Blender's +Y, so look from -Y/+X a little above.
    cam.location = mid + Vector((0.6, -1.0, 0.45)).normalized() * size * 1.6
    cam.rotation_euler = (mid - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(cam)


def main():
    folder = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "disc-check")
    # Blender reads a relative render path from its own folder, not this one.
    folder = os.path.abspath(folder)
    io_scene_ctr.register()
    vrm = os.path.join(folder, "shared.vrm")
    lines = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".ctr") or name.endswith(".export.ctr"):
            continue
        bpy.ops.wm.read_factory_settings(use_empty=True)
        vrms = [vrm] if os.path.exists(vrm) else []
        # Boss and cutscene models take their textures from models/cutscenes1.vrm.
        cut = os.path.join(folder, "cutscenes1.vrm")
        if name.startswith(("papubody", "oxidedance")) and os.path.exists(cut):
            vrms.insert(0, cut)
        model, objs = import_ctr(bpy.context, os.path.join(folder, name), vrms, 0.01)
        o = objs[0]
        dims = tuple(round(d, 3) for d in o.dimensions)
        textured = sum(1 for m in o.data.materials if m and "ctr_page_x" in m)
        plain = [i for i, m in enumerate(o.data.materials) if m and m.get("ctr_untextured")]
        untextured = sum(1 for p in o.data.polygons if p.material_index in plain)
        # Winding check: most faces of a closed-ish model point away from its middle.
        mid = sum((v.co for v in o.data.vertices), Vector()) / max(1, len(o.data.vertices))
        out_faces = sum(1 for p in o.data.polygons if p.normal.dot(p.center - mid) > 0)
        outward = round(100.0 * out_faces / max(1, len(o.data.polygons)))
        out = os.path.join(folder, name[:-4] + ".export.ctr")
        _m, stats = export_ctr(bpy.context, out, objs)
        back = cm.read_model_file(out)
        # CTR_NO_RENDER=1 where there is no GPU (the render aborts Blender there).
        if not os.environ.get("CTR_NO_RENDER"):
            try:
                render(os.path.join(folder, name[:-4] + ".png"), [o])
            except Exception as e:  # noqa: BLE001
                lines.append(f"{name}: no render ({e})")
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, name[:-4] + ".blend"))
        lines.append(f"{name}: {len(objs)} lods, {len(o.data.polygons)} faces, size {dims} m, {textured} textured "
                     f"materials, {untextured} untextured faces, {outward}% facing out, shape keys {len(o.data.shape_keys.key_blocks) if o.data.shape_keys else 0}; "
                     f"export {[s['triangles'] for s in stats]} tris, read back {len(back.meshes)} meshes")
    report = os.path.join(folder, "blender.txt")
    with open(report, "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
