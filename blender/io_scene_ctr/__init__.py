# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""Crash Team Racing models in Blender: import .ctr, edit, export .ctr or a ctr-native skin."""

bl_info = {
    "name": "CTR-tools: Crash Team Racing models (.ctr)",
    "author": "CTR-tools contributors",
    "version": (0, 2, 1),
    "blender": (3, 6, 0),
    "location": "File > Import/Export > CTR model (.ctr); 3D View > Sidebar > CTR",
    "description": "Import, edit and export Crash Team Racing models, and save them as ctr-native skins",
    "category": "Import-Export",
}

import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import ctr_model
from .ctr_model import CtrError

ADDON = __package__

CHARACTER_ITEMS = [(c, c.capitalize() if c not in ("ngin", "ntropy") else {"ngin": "N. Gin", "ntropy": "N. Tropy"}[c], "")
                   for c in ctr_model.CHARACTERS]


def prefs(context):
    addon = context.preferences.addons.get(ADDON)
    return addon.preferences if addon else None


class CTR_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON

    mods_dir: StringProperty(
        name="Mods folder",
        description="ctr-native's mods folder (its data folder\\mods); skins are saved in a folder of their own here",
        subtype="DIR_PATH",
    )
    vram_path: StringProperty(
        name="Default VRAM",
        description="A .vrm or .tim file the textures come from when an import names none",
        subtype="FILE_PATH",
    )

    def draw(self, context):
        self.layout.prop(self, "mods_dir")
        self.layout.prop(self, "vram_path")


class IMPORT_SCENE_OT_ctr(bpy.types.Operator, ImportHelper):
    """Import a Crash Team Racing model (.ctr)"""
    bl_idname = "import_scene.ctr"
    bl_label = "Import CTR model"
    bl_options = {"REGISTER", "UNDO", "PRESET"}

    filename_ext = ".ctr"
    filter_glob: StringProperty(default="*.ctr", options={"HIDDEN"})
    vram_path: StringProperty(
        name="VRAM",
        description="The .vrm (or .tim) holding this model's textures; empty = no textures, colors only",
        subtype="FILE_PATH",
    )
    vram_path_2: StringProperty(
        name="More VRAM",
        description="A second .vrm or .tim laid over the first (a level's beside the shared one)",
        subtype="FILE_PATH",
    )
    scale: FloatProperty(name="Scale", description="Blender units per CTR world unit", default=0.01, min=1e-6,
                         soft_max=1.0)

    def invoke(self, context, event):
        p = prefs(context)
        if p and not self.vram_path:
            self.vram_path = p.vram_path
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        from .import_ctr import import_ctr
        paths = [bpy.path.abspath(p) for p in (self.vram_path, self.vram_path_2) if p]
        try:
            model, objs = import_ctr(context, self.filepath, paths, self.scale)
        except (CtrError, OSError, ValueError, IndexError) as e:
            self.report({"ERROR"}, f"Can't read {os.path.basename(self.filepath)}: {e}")
            return {"CANCELLED"}
        anims = sum(len(m.anims) for m in model.meshes)
        self.report({"INFO"}, f"{model.name}: {len(objs)} level(s) of detail, {anims} animation(s)"
                    + ("" if paths else "; no VRAM given, so no textures"))
        return {"FINISHED"}


class _ExportOptions:
    selected_only: BoolProperty(name="Selected only", default=True,
                                description="Export the selected meshes; off = every mesh in the scene")
    scale: FloatProperty(name="Scale", default=0.0, min=0.0, soft_max=1.0,
                         description="Blender units per CTR world unit; 0 = the scale each object was imported with "
                                     "(0.01 for new ones)")


class EXPORT_SCENE_OT_ctr(bpy.types.Operator, ExportHelper, _ExportOptions):
    """Export the selected meshes as a Crash Team Racing model (.ctr), one level of detail each"""
    bl_idname = "export_scene.ctr"
    bl_label = "Export CTR model"

    filename_ext = ".ctr"
    filter_glob: StringProperty(default="*.ctr", options={"HIDDEN"})
    model_name: StringProperty(name="Model name", description="Up to 16 characters; empty = the collection's",
                               maxlen=16)

    def execute(self, context):
        from .export_ctr import export_ctr, gather_objects
        objs = gather_objects(context, self.selected_only)
        try:
            model, stats = export_ctr(context, self.filepath, objs, scale=self.scale or None,
                                      name=self.model_name or None)
        except CtrError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, _stats_line(model, stats))
        return {"FINISHED"}


def _stats_line(model, stats):
    tris = sum(s["triangles"] for s in stats)
    reduced = [s["object"] for s in stats if s["colors_reduced_bits"]]
    line = f"{model.name}: {len(stats)} mesh(es), {tris} triangles"
    if reduced:
        line += f"; colors reduced to 128 in {', '.join(reduced)}"
    return line


class CTR_OT_export_skin(bpy.types.Operator, _ExportOptions):
    """Save the selected meshes as a racer's skin for ctr-native: mods\\<name>\\mod.ini and model.ctr.
    Turn it on in the launcher's Mods tab"""
    bl_idname = "ctr.export_skin"
    bl_label = "Save as ctr-native skin"
    bl_options = {"REGISTER"}

    mod_name: StringProperty(name="Name", description="Shown in the launcher, and the folder's name", default="My skin")
    character: EnumProperty(name="Racer", items=CHARACTER_ITEMS, default="crash")
    kind: EnumProperty(name="Kind", items=[("skin", "Skin", ""), ("costume", "Costume", "")], default="skin")
    mods_dir: StringProperty(name="Mods folder", subtype="DIR_PATH",
                             description="ctr-native's data folder\\mods (kept in the add-on's preferences)")
    write_textures: BoolProperty(name="Repainted textures", default=True,
                                 description="Write the racer's texture rectangles painted since import to "
                                             "textures.vrm, which ctr-native loads while the skin is on")

    def invoke(self, context, event):
        p = prefs(context)
        if p and not self.mods_dir:
            self.mods_dir = p.mods_dir
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "mod_name")
        col.prop(self, "character")
        col.prop(self, "kind")
        col.prop(self, "mods_dir")
        col.prop(self, "selected_only")
        col.prop(self, "write_textures")
        col.label(text="Paint over the racer's own textures (ctr_ materials); new pages can't be added.",
                  icon="INFO")

    def execute(self, context):
        from .export_ctr import export_skin, gather_objects
        p = prefs(context)
        if p and self.mods_dir and self.mods_dir != p.mods_dir:
            p.mods_dir = self.mods_dir
        objs = gather_objects(context, self.selected_only)
        try:
            folder, model, stats = export_skin(context, self.mods_dir, self.mod_name, self.character, self.kind, objs,
                                               scale=self.scale or None, write_textures=self.write_textures)
        except (CtrError, OSError) as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        notes = stats[0].get("texture_notes", []) if stats else []
        for n in notes[1:]:
            self.report({"WARNING"}, n)
        tex = f" {notes[0]}." if notes and notes[0].endswith("textures.vrm") else ""
        self.report({"INFO"}, f"Saved {folder}. {_stats_line(model, stats)}.{tex} Turn it on in the launcher's Mods tab.")
        return {"FINISHED"}


class CTR_OT_paste_texture(bpy.types.Operator, ImportHelper):
    """Put a picture over the active material's texture: it is scaled into the rectangle the faces with that
    material use in the page (paint it further in Texture Paint, then Save as skin)"""
    bl_idname = "ctr.paste_texture"
    bl_label = "Paste image into CTR texture"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.bmp;*.tga;*.tif;*.tiff", options={"HIDDEN"})
    only_selected_faces: BoolProperty(name="Selected faces only", default=False,
                                      description="Fit the picture to the selected faces' UVs, not every face "
                                                  "with the material")

    @classmethod
    def poll(cls, context):
        o = context.active_object
        m = o.active_material if o else None
        return m is not None and "ctr_page_x" in m

    def execute(self, context):
        from .export_ctr import _material_image, _page_bytes
        obj = context.active_object
        mat = obj.active_material
        page_img = _material_image(mat)
        if page_img is None:
            self.report({"ERROR"}, "this material has no texture page (import with a VRAM file)")
            return {"CANCELLED"}
        if obj.mode == "EDIT":
            bpy.ops.object.mode_set(mode="OBJECT")
        me = obj.data
        uv = me.uv_layers.active
        slot = obj.active_material_index
        us, vs = [], []
        for p in me.polygons:
            if p.material_index != slot or (self.only_selected_faces and not p.select):
                continue
            for li in p.loop_indices:
                u, v = uv.data[li].uv
                us.append(min(255, max(0, int(round(u * 256)))))
                vs.append(min(255, max(0, int(round((1 - v) * 256)))))
        if not us:
            self.report({"ERROR"}, "no faces use this material")
            return {"CANCELLED"}
        u0, u1, v0, v1 = min(us), max(us) + 1, min(vs), max(vs) + 1
        try:
            src = bpy.data.images.load(self.filepath, check_existing=False)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        sw, sh = src.size
        spx = [0.0] * (sw * sh * 4)
        src.pixels.foreach_get(spx)
        bpy.data.images.remove(src)
        page = [0.0] * (256 * 256 * 4)
        page_img.pixels.foreach_get(page)
        w, h = u1 - u0, v1 - v0
        for y in range(h):
            # Page row v0 + y is Blender row 255 - (v0 + y); the picture's top row is its last.
            sy = min(sh - 1, int((h - 1 - y) * sh / h))
            prow = (255 - (v0 + y)) * 256
            for x in range(w):
                sx = min(sw - 1, int(x * sw / w))
                si = (sy * sw + sx) * 4
                di = (prow + u0 + x) * 4
                page[di:di + 4] = spx[si:si + 4]
        page_img.pixels.foreach_set(page)
        page_img.update()
        page_img.pack()
        self.report({"INFO"}, f"Pasted into {mat.name} at {u0},{v0} ({w}x{h} texels)")
        return {"FINISHED"}


class VIEW3D_PT_ctr(bpy.types.Panel):
    bl_label = "Crash Team Racing"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CTR"

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator(IMPORT_SCENE_OT_ctr.bl_idname, icon="IMPORT")
        col.operator(EXPORT_SCENE_OT_ctr.bl_idname, icon="EXPORT")
        col.operator(CTR_OT_export_skin.bl_idname, icon="MOD_CLOTH")
        col.operator(CTR_OT_paste_texture.bl_idname, icon="IMAGE_DATA")
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            return
        box = self.layout.box()
        box.label(text=obj.name, icon="MESH_DATA")
        me = obj.data
        tris = sum(len(p.vertices) - 2 for p in me.polygons)
        box.label(text=f"{tris} triangles, {len(me.vertices)} vertices")
        if "ctr_lod_distance" in obj:
            box.prop(obj, '["ctr_lod_distance"]', text="LOD distance")
        if me.shape_keys:
            frames = sum(1 for k in me.shape_keys.key_blocks[1:] if "|" in k.name)
            box.label(text=f"{frames} animation frames (shape keys)")
        textured = sum(1 for m in me.materials if m and "ctr_page_x" in m)
        box.label(text=f"{textured} CTR texture material(s)")


def menu_import(self, context):
    self.layout.operator(IMPORT_SCENE_OT_ctr.bl_idname, text="CTR model (.ctr)")


def menu_export(self, context):
    self.layout.operator(EXPORT_SCENE_OT_ctr.bl_idname, text="CTR model (.ctr)")
    self.layout.operator(CTR_OT_export_skin.bl_idname, text="CTR skin for ctr-native")


CLASSES = (CTR_AddonPreferences, IMPORT_SCENE_OT_ctr, EXPORT_SCENE_OT_ctr, CTR_OT_export_skin, CTR_OT_paste_texture,
           VIEW3D_PT_ctr)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
