# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""Blender objects back to a .ctr model, and a ctr-native skin folder around one."""

import json
import os

import bpy

from . import ctr_model, textures
from .ctr_model import CtrError

# What ctr-native takes from a skin's textures.vrm.
MAX_BLOCKS = 1024
MAX_PIXEL_BYTES = 512 * 1024

MAT_KEYS = ("ctr_page_x", "ctr_page_y", "ctr_pal_x", "ctr_pal_y", "ctr_bpp", "ctr_blend")


def blender_to_ctr(p, scale):
    x, y, z = p
    return (x / scale, z / scale, -y / scale)


def _material_layout(mat):
    """A material's texture page and palette, or None when it is untextured."""
    if mat is None or mat.get("ctr_untextured"):
        return None
    if all(k in mat for k in MAT_KEYS):
        return tuple(int(mat[k]) for k in MAT_KEYS)
    if mat.node_tree is not None and any(n.type == "TEX_IMAGE" and n.image for n in mat.node_tree.nodes):
        raise CtrError(f"material {mat.name!r} has a texture of its own. A model can only use textures already "
                       "in the game's VRAM: give these faces a material from an imported CTR model "
                       "(ctr_p...), or make them untextured.")
    return None


def _corner_colors(me):
    """Each loop's color as 8 bit sRGB (128 grey with no color attribute)."""
    attr = me.color_attributes.active_color or (me.color_attributes[0] if len(me.color_attributes) else None)
    n = len(me.loops)
    if attr is None:
        return [(128, 128, 128)] * n
    values = [0.0] * (len(attr.data) * 4)
    try:
        attr.data.foreach_get("color_srgb", values)
    except (AttributeError, TypeError):
        attr.data.foreach_get("color", values)
    cols = [tuple(min(255, max(0, int(round(values[i * 4 + c] * 255)))) for c in range(3)) for i in range(len(attr.data))]
    if attr.domain == "POINT":
        return [cols[l.vertex_index] for l in me.loops]
    return cols


def _reduce_colors(colors, limit):
    """Fewer distinct colors by dropping low bits until they fit."""
    for drop in range(0, 8):
        mask = 0xFF & ~((1 << drop) - 1)
        half = (1 << drop) >> 1
        mapped = {c: tuple(min(255, (v & mask) + half) for v in c) for c in set(colors)}
        if len(set(mapped.values())) <= limit:
            return mapped, drop
    raise CtrError("too many colors")


def _anim_keys(obj):
    """[(anim name, raw frame count, [shape keys])] from keys named 'anim|frame'."""
    sk = obj.data.shape_keys
    if sk is None:
        return []
    groups = {}
    order = []
    for kb in sk.key_blocks[1:]:
        if "|" not in kb.name:
            continue
        name, _, frame = kb.name.rpartition("|")
        if name not in groups:
            groups[name] = []
            order.append(name)
        groups[name].append((frame, kb))
    raw = {}
    try:
        for a in json.loads(obj.get("ctr_anims", "[]")):
            raw[a["name"]] = a.get("raw_frames", a.get("frames", 0))
    except (ValueError, TypeError, KeyError):
        pass
    out = []
    for name in order:
        keys = [kb for _f, kb in sorted(groups[name], key=lambda fk: (len(fk[0]), fk[0]))]
        out.append((name[:16], int(raw.get(name, len(keys))), keys))
    return out


def mesh_from_object(obj, scale, stats=None):
    """One ctr_model.Mesh from a Blender mesh object (its own data, world transform applied)."""
    me = obj.data
    mw = obj.matrix_world
    me.calc_loop_triangles()
    flags_by_color = {}
    try:
        flags_by_color = {tuple(int(x) for x in k.split(",")): int(v) for k, v in json.loads(me.get("ctr_color_flags", "{}")).items()}
    except (ValueError, TypeError):
        pass

    loop_colors = _corner_colors(me)
    uv_layer = me.uv_layers.active
    ds_attr = me.attributes.get("ctr_double_sided")
    ds = [False] * len(me.polygons)
    if ds_attr is not None and ds_attr.domain == "FACE":
        ds_attr.data.foreach_get("value", ds)

    used = [loop_colors[l] for tri in me.loop_triangles for l in tri.loops]
    mapped, dropped = _reduce_colors(used or [(128, 128, 128)], ctr_model.MAX_COLORS)
    palette, color_index = [], {}
    for c in used or [(128, 128, 128)]:
        m = mapped[c]
        if m not in color_index:
            color_index[m] = len(palette)
            palette.append(m + (flags_by_color.get(m, 0),))

    layouts, layout_index = [], {}
    faces = []
    for tri in me.loop_triangles:
        mat = me.materials[tri.material_index] if tri.material_index < len(me.materials) else None
        key = _material_layout(mat)
        vs = tuple(tri.vertices)
        cols = [color_index[mapped[loop_colors[l]]] for l in tri.loops]
        corners = tuple((vs[i], cols[i]) for i in range(3))
        tex = 0
        if key is not None:
            if uv_layer is None:
                raise CtrError(f"{obj.name}: textured faces need a UV map")
            uvs = []
            for l in tri.loops:
                u, v = uv_layer.data[l].uv
                uvs.append((min(255, max(0, int(round(u * 256)))), min(255, max(0, int(round((1.0 - v) * 256))))))
            corners, tex = ctr_model.layout_for(corners, tuple(uvs), key, layouts, layout_index)
            if tex > ctr_model.MAX_LAYOUTS:
                raise CtrError(f"{obj.name}: more than {ctr_model.MAX_LAYOUTS} textured triangles with their own "
                               "UVs; share more UVs or split the mesh")
        faces.append((corners, tex, not ds[tri.polygon_index]))
    if not faces:
        raise CtrError(f"{obj.name}: no faces")

    commands, order = ctr_model.encode_commands(faces)

    def world(co):
        return blender_to_ctr(tuple(mw @ co), scale)

    anims = _anim_keys(obj)
    if anims:
        per_frame = []
        for _name, _raw, keys in anims:
            for kb in keys:
                per_frame.append([world(kb.data[v].co) for v in order])
        mesh_scale, frames = ctr_model.quantize(per_frame)
    else:
        mesh_scale, frames = ctr_model.quantize([[world(me.vertices[v].co) for v in order]])

    mesh = ctr_model.Mesh(str(obj.get("ctr_mesh_name", obj.name))[:16])
    mesh.unk0 = int(obj.get("ctr_unk0", 0))
    mesh.lod_distance = int(obj.get("ctr_lod_distance", 0xFFFF)) & 0xFFFF
    mesh.flags = int(obj.get("ctr_flags", 0))
    mesh.unk4 = int(obj.get("ctr_unk4", 0))
    mesh.scale = mesh_scale
    mesh.commands = commands
    mesh.colors = palette
    mesh.color_cache = len(palette)
    mesh.layouts = layouts
    if anims:
        i = 0
        for name, raw, keys in anims:
            mesh.anims.append(ctr_model.Anim(name, raw, frames[i:i + len(keys)]))
            i += len(keys)
    else:
        mesh.frame = frames[0]
    if stats is not None:
        stats.append({"object": obj.name, "triangles": len(faces), "vertices": len(order), "colors": len(palette),
                      "colors_reduced_bits": dropped, "layouts": len(layouts), "anims": len(mesh.anims),
                      "frames": len(frames)})
    return mesh


def gather_objects(context, selected_only=True, collection=None):
    if collection is not None:
        objs = [o for o in collection.all_objects if o.type == "MESH"]
    elif selected_only:
        objs = [o for o in context.selected_objects if o.type == "MESH"]
    else:
        objs = [o for o in context.scene.objects if o.type == "MESH"]
    return sorted(objs, key=lambda o: (int(o.get("ctr_mesh_index", 1 << 20)), o.name))


def model_from_objects(objs, name=None, event=None, scale=None, stats=None):
    if not objs:
        raise CtrError("no mesh objects to export")
    coll = objs[0].users_collection[0] if objs[0].users_collection else None
    model = ctr_model.Model(str(name or (coll.get("ctr_model_name") if coll else None) or objs[0].name)[:16])
    model.event = int(event if event is not None else (coll.get("ctr_event", 0) if coll else 0))
    for o in objs:
        s = scale if scale else float(o.get("ctr_import_scale", 0.01))
        model.meshes.append(mesh_from_object(o, s, stats))
    return model


def export_ctr(context, filepath, objs, scale=None, name=None):
    stats = []
    model = model_from_objects(objs, name=name, scale=scale, stats=stats)
    raw = ctr_model.write_model(model)
    # Read it back as the game would: a file this add-on can't read is never left behind.
    ctr_model.read_model(raw)
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    with open(filepath, "wb") as f:
        f.write(raw)
    return model, stats


def _page_bytes(img):
    """A 256x256 Blender image as RGBA bytes, top row first."""
    if tuple(img.size) != (256, 256):
        raise CtrError(f"image {img.name!r} is {img.size[0]}x{img.size[1]}: a texture page stays 256x256")
    px = [0.0] * (256 * 256 * 4)
    img.pixels.foreach_get(px)
    rows = []
    for r in range(255, -1, -1):
        rows.append(bytes(min(255, max(0, int(round(c * 255)))) for c in px[r * 1024:(r + 1) * 1024]))
    return b"".join(rows)


def _material_image(mat):
    if mat.node_tree is None:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "TEX_IMAGE" and n.image is not None:
            return n.image
    return None


def skin_texture_blocks(objs):
    """VRAM blocks for the texture pages painted since import, limited to the racer's own texture rectangles.

    Returns (blocks, notes).
    """
    import json
    mats, notes, outside = {}, [], 0
    for obj in objs:
        me = obj.data
        uv_layer = me.uv_layers.active
        me.calc_loop_triangles()
        for tri in me.loop_triangles:
            mat = me.materials[tri.material_index] if tri.material_index < len(me.materials) else None
            key = _material_layout(mat)
            if key is None or uv_layer is None:
                continue
            if mat.name not in mats:
                mats[mat.name] = (mat, key, [tuple(r) for r in json.loads(mat.get("ctr_rects", "[]"))])
            uvs = [(min(255, max(0, int(round(uv_layer.data[l].uv[0] * 256)))),
                    min(255, max(0, int(round((1.0 - uv_layer.data[l].uv[1]) * 256))))) for l in tri.loops]
            if not textures.inside_any(textures.rect_for(uvs, key[4]), mats[mat.name][2]):
                outside += 1
    work = []
    for mat, key, rects in mats.values():
        img = _material_image(mat)
        if img is None or not rects:
            continue
        orig = bpy.data.images.get(mat.get("ctr_orig", ""))
        work.append({"key": key, "page": _page_bytes(img), "orig": _page_bytes(orig) if orig else None,
                     "clut": list(mat.get("ctr_clut", [])), "rects": rects})
    blocks, more = textures.vram_blocks(work)
    notes += more
    if outside:
        notes.append(f"{outside} triangle(s) draw outside the racer's own textures: the game won't let a skin write "
                     "there, so those texels stay as the disc has them")
    pixel_bytes = sum(2 * w * h for _x, _y, w, h, _d in blocks)
    if len(blocks) > MAX_BLOCKS or pixel_bytes > MAX_PIXEL_BYTES:
        raise CtrError(f"{len(blocks)} texture blocks, {pixel_bytes // 1024} KB: ctr-native takes at most "
                       f"{MAX_BLOCKS} blocks and {MAX_PIXEL_BYTES // 1024} KB")
    return blocks, notes


def export_skin(context, mods_dir, mod_name, character, kind, objs, scale=None, write_textures=True):
    """mods/<mod_name>/mod.ini + model.ctr (+ textures.vrm), the layout ctr-native's Mods tab reads."""
    if not mods_dir:
        raise CtrError("set the mods folder (ctr-native's data folder\\mods) first")
    folder = os.path.join(bpy.path.abspath(mods_dir), ctr_model.safe_folder_name(mod_name))
    ini = ctr_model.skin_ini(mod_name, character, kind)
    blocks, notes = skin_texture_blocks(objs) if write_textures else ([], [])
    os.makedirs(folder, exist_ok=True)
    model, stats = export_ctr(context, os.path.join(folder, "model.ctr"), objs, scale=scale, name=character)
    with open(os.path.join(folder, "mod.ini"), "w", encoding="utf-8", newline="\n") as f:
        f.write(ini)
    tex_path = os.path.join(folder, "textures.vrm")
    if blocks:
        with open(tex_path, "wb") as f:
            f.write(textures.write_vrm(blocks))
        notes.insert(0, f"{len(blocks)} texture block(s) in textures.vrm")
    elif write_textures and os.path.exists(tex_path):
        os.remove(tex_path)   # nothing repainted any more: an old one would still paint
    if stats:
        stats[0]["texture_notes"] = notes
    return folder, model, stats
