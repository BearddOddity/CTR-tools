# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""A .ctr model into Blender: one object per level of detail, colors, UVs, textures, shape keys."""

import json

import bpy

from . import ctr_model
from .textures import COLORS, rect_for
from .vram import load_vram

UNTEXTURED = "ctr_untextured"


def ctr_to_blender(p, scale):
    """CTR's Y up to Blender's Z up."""
    x, y, z = p
    return (x * scale, -z * scale, y * scale)


def material_name(key):
    page_x, page_y, pal_x, pal_y, bpp, blend = key
    return f"ctr_p{page_x}.{page_y}_c{pal_x}.{pal_y}_b{bpp}_m{blend}"


def _use_nodes(mat):
    # Blender 5 materials always use nodes (and warn when told to).
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True


def _set_srgb_colors(attr, values):
    """values: flat RGBA 0..1 in display (sRGB) space."""
    try:
        attr.data.foreach_set("color_srgb", values)
    except (AttributeError, TypeError):
        attr.data.foreach_set("color", values)


def _untextured_material():
    mat = bpy.data.materials.get(UNTEXTURED)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(UNTEXTURED)
    mat["ctr_untextured"] = True
    _use_nodes(mat)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    col = nt.nodes.new("ShaderNodeVertexColor")
    col.layer_name = "Col"
    col.location = (-400, 200)
    if bsdf is not None:
        nt.links.new(col.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def _textured_material(key, vram, cache):
    name = material_name(key)
    if name in cache:
        return cache[name]
    page_x, page_y, pal_x, pal_y, bpp, blend = key
    mat = bpy.data.materials.new(name)
    for k, v in zip(("ctr_page_x", "ctr_page_y", "ctr_pal_x", "ctr_pal_y", "ctr_bpp", "ctr_blend"), key):
        mat[k] = v
    _use_nodes(mat)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.location = (-600, 300)
    tex.interpolation = "Closest"
    col = nt.nodes.new("ShaderNodeVertexColor")
    col.layer_name = "Col"
    col.location = (-600, 0)
    # The PlayStation modulates a texel by the vertex color, 0x80 = 1.0.
    mix = nt.nodes.new("ShaderNodeVectorMath")
    mix.operation = "MULTIPLY"
    mix.location = (-350, 200)
    double = nt.nodes.new("ShaderNodeVectorMath")
    double.operation = "SCALE"
    double.location = (-180, 200)
    double.inputs["Scale"].default_value = 2.0
    nt.links.new(tex.outputs["Color"], mix.inputs[0])
    nt.links.new(col.outputs["Color"], mix.inputs[1])
    nt.links.new(mix.outputs["Vector"], double.inputs[0])
    if bsdf is not None:
        nt.links.new(double.outputs["Vector"], bsdf.inputs["Base Color"])
        nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = "CLIP"
        except TypeError:
            pass
    if vram is not None:
        img = bpy.data.images.new(name, 256, 256, alpha=True)
        rgba = vram.page_rgba(page_x, page_y, pal_x, pal_y, bpp)
        # Blender images start at the bottom row.
        rows = [rgba[r * 1024:(r + 1) * 1024] for r in range(255, -1, -1)]
        flat = b"".join(rows)
        img.pixels.foreach_set([c / 255.0 for c in flat])
        img.pack()
        tex.image = img
        # The page as imported: export writes back only the rectangles painted since.
        orig = img.copy()
        orig.name = name + ".orig"
        orig.use_fake_user = True
        orig.pack()
        mat["ctr_orig"] = orig.name
        if bpp in COLORS:
            mat["ctr_clut"] = [vram.word(pal_x * 16 + i, pal_y) for i in range(COLORS[bpp])]
    cache[name] = mat
    return mat


def build_mesh_object(mesh, scale, vram, mat_cache, name):
    frames = mesh.frames()
    nverts = mesh.vertex_count()
    tris = ctr_model.triangles(mesh)

    # Vertex array entries with the same bytes in every frame are one Blender vertex.
    key_to_vert = {}
    entry_to_vert = []
    rep_entry = []
    for i in range(nverts):
        key = tuple(f.verts[i] for f in frames)
        v = key_to_vert.get(key)
        if v is None:
            v = len(rep_entry)
            key_to_vert[key] = v
            rep_entry.append(i)
        entry_to_vert.append(v)

    world = [f.positions(mesh.scale) for f in frames]
    verts = [ctr_to_blender(world[0][i], scale) for i in rep_entry]

    faces, face_tris, seen, both = [], [], {}, set()
    for t in tris:
        vs = tuple(entry_to_vert[c[0]] for c in t.corners)
        if len(set(vs)) < 3:
            continue
        # One face per vertex set: Blender keeps no two faces on the same vertices. A back to back
        # pair is how a model draws both sides, so the face kept is marked double sided instead.
        sig = frozenset(vs)
        if sig in seen:
            first = faces[seen[sig]]
            i = first.index(vs[0])
            if (first[i:] + first[:i]) != vs:
                both.add(seen[sig])
            continue
        seen[sig] = len(faces)
        faces.append(vs)
        face_tris.append(t)

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)

    # Materials.
    mats, mat_index = [], {}
    def slot_for(mat):
        if mat.name not in mat_index:
            mat_index[mat.name] = len(mats)
            mats.append(mat)
            me.materials.append(mat)
        return mat_index[mat.name]

    poly_mats = []
    for t in face_tris:
        if t.tex:
            key = mesh.layouts[t.tex - 1].material_key()
            poly_mats.append(slot_for(_textured_material(key, vram, mat_cache)))
        else:
            poly_mats.append(slot_for(_untextured_material()))
    if poly_mats:
        me.polygons.foreach_set("material_index", poly_mats)

    # Each material keeps the texel rectangles the model's own layouts use: the only ones a skin may repaint.
    rects_by_mat = {}
    for t in face_tris:
        if t.tex:
            lay = mesh.layouts[t.tex - 1]
            rects_by_mat.setdefault(material_name(lay.material_key()), set()).add(rect_for(lay.uv[:3], lay.bpp))
    for mname, rects in rects_by_mat.items():
        mat = mat_cache[mname]   # its own name may carry a .001 when an earlier import made one
        rects |= set(tuple(r) for r in json.loads(mat.get("ctr_rects", "[]")))
        mat["ctr_rects"] = json.dumps(sorted(rects))

    # Corner colors, UVs and the double sided flag.
    col = me.color_attributes.new("Col", "BYTE_COLOR", "CORNER")
    uv = me.uv_layers.new(name="UVMap")
    rgba, uvs = [], []
    for t in face_tris:
        for k, (_entry, cidx) in enumerate(t.corners):
            r, g, b, _w = mesh.colors[cidx] if cidx < len(mesh.colors) else (128, 128, 128, 0)
            rgba += (r / 255.0, g / 255.0, b / 255.0, 1.0)
            if t.uv:
                u, v = t.uv[k]
                uvs += (u / 256.0, 1.0 - v / 256.0)
            else:
                uvs += (0.0, 0.0)
    # from_pydata keeps each face's loops in the order given.
    _set_srgb_colors(col, rgba)
    uv.data.foreach_set("uv", uvs)
    ds = me.attributes.new("ctr_double_sided", "BOOLEAN", "FACE")
    ds.data.foreach_set("value", [(not t.cull) or (i in both) for i, t in enumerate(face_tris)])

    flags = {}
    for r, g, b, w in mesh.colors:
        if w:
            flags[f"{r},{g},{b}"] = w
    if flags:
        me["ctr_color_flags"] = json.dumps(flags)

    me.validate()
    me.update()

    obj = bpy.data.objects.new(name, me)
    obj["ctr_mesh_name"] = mesh.name
    obj["ctr_lod_distance"] = mesh.lod_distance
    obj["ctr_flags"] = mesh.flags
    obj["ctr_unk0"] = mesh.unk0
    obj["ctr_unk4"] = mesh.unk4

    if mesh.animated:
        basis = obj.shape_key_add(name="Basis", from_mix=False)
        basis.interpolation = "KEY_LINEAR"
        info, fi = [], 0
        for anim in mesh.anims:
            for n in range(len(anim.frames)):
                key = obj.shape_key_add(name=f"{anim.name}|{n:03d}", from_mix=False)
                co = []
                for e in rep_entry:
                    co += ctr_to_blender(world[fi][e], scale)
                key.data.foreach_set("co", co)
                key.value = 0.0
                fi += 1
            info.append({"name": anim.name, "raw_frames": anim.num_frames_raw, "frames": len(anim.frames),
                         "compressed": anim.compressed})
        obj["ctr_anims"] = json.dumps(info)
    return obj


def import_ctr(context, filepath, vram_paths=(), scale=0.01, data=None, vram=None):
    """A model from filepath (or its bytes in data), its textures from vram_paths (or a Vram given)."""
    model = ctr_model.read_model(data) if data is not None else ctr_model.read_model_file(filepath)
    if vram is None and any(vram_paths):
        vram = load_vram([p for p in vram_paths if p])

    coll = bpy.data.collections.new(model.name or "ctr_model")
    coll["ctr_model_name"] = model.name
    coll["ctr_event"] = model.event
    context.scene.collection.children.link(coll)
    cache = {}
    objects = []
    for i, mesh in enumerate(model.meshes):
        obj = build_mesh_object(mesh, scale, vram, cache, mesh.name or f"{model.name}_{i}")
        obj["ctr_mesh_index"] = i
        obj["ctr_import_scale"] = scale
        coll.objects.link(obj)
        objects.append(obj)
    # Show the most detailed level; the others are there to edit or export.
    for obj in objects[1:]:
        obj.hide_set(True)
    if objects and context.view_layer is not None:
        for o in context.view_layer.objects:
            o.select_set(False)
        objects[0].select_set(True)
        context.view_layer.objects.active = objects[0]
    return model, objects
