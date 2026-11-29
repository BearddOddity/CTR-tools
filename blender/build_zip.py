# SPDX-License-Identifier: GPL-2.0-only
"""Pack the add-on for Blender: python blender/build_zip.py -> blender/dist/ctr_tools-<version>.zip

Install it in Blender with Edit > Preferences > Add-ons (Get Extensions on 4.2+) > Install from Disk.
"""

import os
import re
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "io_scene_ctr")


def main():
    with open(os.path.join(SRC, "blender_manifest.toml"), encoding="utf-8") as f:
        version = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M).group(1)
    out_dir = os.path.join(HERE, "dist")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"ctr_tools-{version}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(SRC)):
            if name.endswith((".py", ".toml")):
                z.write(os.path.join(SRC, name), f"io_scene_ctr/{name}")
        for name in sorted(os.listdir(os.path.join(SRC, "data"))):
            z.write(os.path.join(SRC, "data", name), f"io_scene_ctr/data/{name}")
        z.write(os.path.join(HERE, "..", "LICENSE"), "io_scene_ctr/LICENSE")
    print(out)


if __name__ == "__main__":
    main()
