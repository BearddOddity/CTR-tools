# CTR-tools for Blender

A Blender add-on to mod Crash Team Racing models: import a `.ctr` model, edit it, and export it back as a
`.ctr` the game loads, or straight into a [ctr-native](https://github.com/BearddOddity/ctr-native) skin
folder that its launcher's Mods tab picks up.

It is plain Python inside Blender (3.6 to 5.x), with no .NET or other program needed.

## Install

1. `python blender/build_zip.py` writes `blender/dist/ctr_tools-0.1.0.zip`.
2. In Blender: Edit > Preferences > Add-ons (4.2 and later: Get Extensions, then the menu at the top right)
   > Install from Disk, and pick the zip.
3. The add-on's preferences take your ctr-native **Mods folder** (its data folder's `mods\`) and an
   optional default **VRAM** file.

## Use

- **File > Import > CTR model (.ctr)**, or the **CTR** tab in the 3D view's sidebar. Pick the model
  (for a racer, `models\racers\hi\crash.ctr` from BIGFILE.BIG: CTR-tools' bigtool or `blender/tools/check_disc.py --extract` gets it out) and, for
  textures, the `.vrm` holding them: `packs\shared.vrm` for the racers, `models\cutscenes1.vrm` (with
  shared.vrm as More VRAM) for the boss and cutscene models, or a level's `data.vrm`. Each level of detail
  becomes its own object in a collection named after the model; the most detailed one is shown.
  - Colors are a corner color attribute, `Col`.
  - Each texture page and palette becomes a material `ctr_p<page>_c<palette>_b<depth>_m<blend>`, and
    the UVs are the texture's pixels in that page.
  - An animated model gets a shape key per frame, named `<animation>|<frame>`.
  - `ctr_double_sided` (a face attribute) marks faces drawn from both sides.
- Edit as you like: move, add or delete geometry, paint colors, move UVs within a page, give faces another
  imported `ctr_` material, edit the shape keys.
- **File > Export > CTR model (.ctr)** writes the selected meshes, one level of detail each (in the order
  they were imported).
- **File > Export > CTR skin for ctr-native**, or **Save as ctr-native skin** in the sidebar, writes
  `mods\<name>\mod.ini` (`kind`, `character`, `name`) and `mods\<name>\model.ctr`. Turn it on in the
  launcher: Settings > Mods, then the racer's choice. The disc is never touched.

## What the game can take

- **Textures:** only those already in the game's VRAM. A material with an image of its own is refused on
  export: use a `ctr_` material from an imported model, or make the faces untextured (colors only).
  New textures are a later step.
- **Colors:** 128 per mesh. More are reduced (low bits dropped) and the export says so.
- **Size:** a vertex is one byte per axis, scaled per mesh: a mesh can be about 500 world units across.
- **Animations:** written uncompressed (the game reads either kind). Every frame needs the mesh's own
  vertices, so add or remove geometry before shaping the frames, or the shape keys follow the edit.
- **Commands:** each triangle is three draw commands; vertices are reused through the 88 stack slots the
  renderer keeps in the scratchpad.

## Tests

- `python blender/tests/test_ctr_model.py` checks the reader and writer without Blender.
- `blender -b --python-exit-code 1 --python blender/tests/test_blender.py` (or any Python with the `bpy`
  module) imports, edits and exports inside Blender.

## License

GPL-2.0-only, as the rest of CTR-tools.
