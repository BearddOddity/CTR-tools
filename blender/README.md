# CTR-tools for Blender

A Blender add-on to mod Crash Team Racing models: import a `.ctr` model, edit it, and export it back as a
`.ctr` the game loads, or straight into a [ctr-native](https://github.com/BearddOddity/ctr-native) skin
folder that its launcher's Mods tab picks up.

It is plain Python inside Blender (3.6 to 5.x), with no .NET or other program needed.

## Install

1. `python blender/build_zip.py` writes `blender/dist/ctr_tools-0.3.0.zip`.
2. In Blender: Edit > Preferences > Add-ons (4.2 and later: Get Extensions, then the menu at the top right)
   > Install from Disk, and pick the zip.
3. The add-on's preferences take your ctr-native **Mods folder** (its data folder's `mods\`) and an
   optional default **VRAM** file.

## Use

- **From your disc:** **File > Import > CTR model from disc**, or **Import from disc** in the **CTR** tab of the 3D
  view's sidebar. The first time, pick your disc: its `.bin`/`.iso` (or `.cue`), the folder holding it, an
  extracted disc folder, or `BIGFILE.BIG`. Then type to search the models (racers, podium dances, boss heads and
  bodies, ...) and pick one: it comes in with its textures, from the VRAM the game uses for it. The disc is only
  read, never copied, and it is remembered in the add-on's preferences.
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
  `mods\<name>\mod.ini` (`kind`, `character`, `name`) and `mods\<name>\model.ctr`, plus
  `mods\<name>\textures.vrm` when a texture was repainted. Turn it on in the launcher: Settings > Mods, then the
  racer's choice. The disc is never touched.
- **Repaint textures:** paint a `ctr_` material's page image (Texture Paint, or an image editor and reload), or
  pick a face's material and press **Paste image into CTR texture** in the sidebar to scale a picture into the
  texels those faces use. Save as ctr-native skin then writes only the texture rectangles that changed.

## What the game can take

- **Textures:** the racer's own texture pages, repainted. A skin may only write the texel rectangles the racer's
  own texture layouts use (and their palettes), so paint inside those: faces whose UVs reach outside them keep
  the disc's texels, and the export says how many. A 4 or 8 bit page keeps its 16 or 256 colors: new colors make
  the palette again from everything the racer draws with it (the export says so). At most 1024 blocks and 512 KB.
  A material with an image of its own is refused: use a `ctr_` material from an imported model (import it with
  its VRAM, so the page and palette are kept), or make the faces untextured.
- **Colors:** 128 per mesh. More are reduced (low bits dropped) and the export says so.
- **Size:** a vertex is one byte per axis, scaled per mesh: a mesh can be about 500 world units across.
- **Animations:** written uncompressed (the game reads either kind). Every frame needs the mesh's own
  vertices, so add or remove geometry before shaping the frames, or the shape keys follow the edit.
- **Commands:** each triangle is three draw commands; vertices are reused through the 88 stack slots the
  renderer keeps in the scratchpad.

## Tests

- `python blender/tests/test_ctr_model.py`, `test_textures.py` and `test_disc.py` check the reader, writer
  and texture blocks without Blender.
- `blender -b --python-exit-code 1 --python blender/tests/test_blender.py` (or any Python with the `bpy`
  module) imports, edits and exports inside Blender.

## License

GPL-2.0-only, as the rest of CTR-tools.
