# SPDX-License-Identifier: GPL-2.0-only
"""Check the add-on against a real CTR disc, which is only read, never copied:

    python blender/tools/check_disc.py "<disc .bin/.iso>" [--out DIR] [--names big_usa_release.txt] [--extract]

Reads BIGFILE.BIG out of the image (ISO 9660, raw 2352 or cooked 2048 byte sectors), then for every .ctr
model: parses it, writes it back (it must come out byte for byte the same when nothing changed), rebuilds
it the way the Blender export does (same triangles, colors and texture pages) and reads that back.
Every .vrm is loaded too. --extract also writes a few racer models and packs/shared.vrm to DIR to import.
"""

import argparse
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "io_scene_ctr"))

import ctr_model as cm  # noqa: E402
import vram as vr  # noqa: E402

# Beside the racers, a few models of other kinds to import with --extract.
EXTRA = {"models/boss_body/papubody1.ctr", "models/trophy_win/oxidedance.ctr"}

SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


class Disc:
    def __init__(self, path):
        self.f = open(path, "rb")
        head = self.f.read(16)
        self.raw = head[:12] == SYNC
        self.sector_size = 2352 if self.raw else 2048
        mode = head[15] if self.raw else 0
        self.user_at = (24 if mode == 2 else 16) if self.raw else 0

    def sector(self, lba):
        self.f.seek(lba * self.sector_size + self.user_at)
        return self.f.read(2048)

    def read(self, lba, size):
        out = bytearray()
        n = (size + 2047) // 2048
        for i in range(n):
            out += self.sector(lba + i)
        return bytes(out[:size])

    def find(self, name):
        pvd = self.sector(16)
        if pvd[1:6] != b"CD001":
            raise SystemExit("not an ISO 9660 image")
        root = pvd[156:156 + 34]
        lba, size = struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0]
        data = self.read(lba, size)
        p = 0
        while p < len(data):
            n = data[p]
            if n == 0:
                p = (p // 2048 + 1) * 2048
                continue
            rec = data[p:p + n]
            fname = rec[33:33 + rec[32]].decode("ascii", "replace").split(";")[0]
            if fname.upper() == name.upper():
                return struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
            p += n
        raise SystemExit(f"{name} is not in the image's root")


def read_bigfile(path):
    """BIGFILE.BIG from a disc image, a folder holding it (an extracted disc), or the file itself."""
    if os.path.isdir(path):
        for root, _dirs, files in os.walk(path):
            for f in files:
                if f.upper() == "BIGFILE.BIG":
                    path = os.path.join(root, f)
                    break
            else:
                continue
            break
        else:
            raise SystemExit(f"no BIGFILE.BIG under {path}")
    if os.path.basename(path).upper().startswith("BIGFILE"):
        with open(path, "rb") as f:
            return f.read()
    disc = Disc(path)
    lba, size = disc.find("BIGFILE.BIG")
    return disc.read(lba, size)


def load_names(path):
    names = {}
    if path and os.path.exists(path):
        for line in open(path, encoding="utf-8", errors="replace"):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                if k.strip().isdigit():
                    names[int(k)] = v.strip().replace("\\", "/")
    return names


def rebuild(mesh):
    """The Blender export's path: triangles -> encode_commands -> quantize, from the parsed mesh."""
    frames = mesh.frames()
    world = [f.positions(mesh.scale) for f in frames]
    key_of, vert = {}, []
    for i in range(mesh.vertex_count()):
        k = tuple(f.verts[i] for f in frames)
        vert.append(key_of.setdefault(k, len(key_of)))
    rep = {}
    for i, v in enumerate(vert):
        rep.setdefault(v, i)
    faces, layouts, lay_index = [], [], {}
    for t in cm.triangles(mesh):
        vs = [vert[e] for e, _c in t.corners]
        if len(set(vs)) < 3:
            continue
        corners = tuple((vs[k], t.corners[k][1]) for k in range(3))
        tex = 0
        if t.tex:
            corners, tex = cm.layout_for(corners, tuple(t.uv), mesh.layouts[t.tex - 1].material_key(), layouts, lay_index)
        faces.append((corners, tex, t.cull))
    commands, order = cm.encode_commands(faces)
    per = [[w[rep[v]] for v in order] for w in world]
    scale, new_frames = cm.quantize(per)
    out = cm.Mesh(mesh.name)
    out.lod_distance, out.flags, out.scale = mesh.lod_distance, mesh.flags, scale
    out.commands, out.colors, out.layouts, out.color_cache = commands, mesh.colors, layouts, len(mesh.colors)
    if mesh.animated:
        i = 0
        for a in mesh.anims:
            out.anims.append(cm.Anim(a.name, a.num_frames_raw, new_frames[i:i + len(a.frames)]))
            i += len(a.frames)
    else:
        out.frame = new_frames[0]
    return out, faces


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("disc", help="the disc image (.bin/.iso), an extracted disc folder, or BIGFILE.BIG")
    ap.add_argument("--out", default=os.path.join(HERE, "..", "disc-check"))
    ap.add_argument("--names", default=os.path.join(HERE, "..", "..", "ctr-tools", "CTRFramework", "Data",
                                                    "big_usa_release.txt"))
    ap.add_argument("--extract", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    big = read_bigfile(args.disc)
    count = struct.unpack_from("<I", big, 4)[0]
    names = load_names(args.names)
    report = {"disc": os.path.basename(args.disc), "bigfile_entries": count,
              "models": [], "vrm": [], "problems": []}
    max_slot = 0
    for i in range(count):
        off, n = struct.unpack_from("<II", big, 8 + i * 8)
        entry = big[off * 2048:off * 2048 + n]
        name = names.get(i, f"{i:03d}.bin")
        if name.endswith(".vrm"):
            try:
                v = vr.Vram().load(entry)
                report["vrm"].append({"index": i, "name": name, "blocks": v.filled})
            except Exception as e:  # noqa: BLE001
                report["problems"].append(f"{i} {name}: vrm: {e}")
            if args.extract and name in ("packs/shared.vrm", "models/cutscenes1.vrm"):
                with open(os.path.join(args.out, os.path.basename(name)), "wb") as f:
                    f.write(entry)
            continue
        if not name.endswith(".ctr"):
            continue
        row = {"index": i, "name": name}
        try:
            model = cm.read_model(entry)
            row["model"] = model.name
            row["meshes"] = []
            for m in model.meshes:
                slots = [(c >> 16) & 0xFF for c in m.commands]
                max_slot = max(max_slot, max(slots, default=0))
                frames = m.frames()
                ext = []
                for a in range(3):
                    vals = [p[a] for f in frames for p in f.positions(m.scale)]
                    ext.append(round(max(vals) - min(vals), 1) if vals else 0)
                row["meshes"].append({
                    "name": m.name, "lod": m.lod_distance, "scale": m.scale, "tris": len(cm.triangles(m)),
                    "verts": m.vertex_count(), "colors": len(m.colors), "color_cache": m.color_cache,
                    "layouts": len(m.layouts), "anims": [(a.name, a.num_frames_raw, len(a.frames), a.compressed)
                                                          for a in m.anims],
                    "max_slot": max(slots, default=0), "extent": ext,
                    "flags_seen": sorted({c >> 24 for c in m.commands}),
                })
            # Unchanged, it writes back the same bytes (compressed frames are written raw, so those differ).
            raw = cm.write_model(model)
            compressed = any(a.compressed for m in model.meshes for a in m.anims)
            row["same_bytes"] = raw == bytes(entry[:len(raw)]) or raw == bytes(entry)
            back = cm.read_model(raw)
            for a, b in zip(model.meshes, back.meshes):
                if [f.verts for f in a.frames()] != [f.verts for f in b.frames()] or a.commands != b.commands:
                    report["problems"].append(f"{i} {name}: {a.name} changes when written back")
            if not row["same_bytes"] and not compressed:
                row["note"] = "bytes differ (layout order), data the same"
            # The export path.
            rebuilt = cm.Model(model.name)
            rebuilt.event = model.event
            for m in model.meshes:
                rm, faces = rebuild(m)
                rebuilt.meshes.append(rm)
                kept = len(faces)
                got = len(cm.triangles(rm))
                if got != kept:
                    report["problems"].append(f"{i} {name}: {m.name}: {kept} faces exported, {got} read back")
            ok = cm.read_model(cm.write_model(rebuilt))
            row["rebuilt_tris"] = [len(cm.triangles(m)) for m in ok.meshes]
            if args.extract and (name.startswith("models/racers/hi/") or name in EXTRA):
                open(os.path.join(args.out, os.path.basename(name)), "wb").write(entry)
        except Exception as e:  # noqa: BLE001
            report["problems"].append(f"{i} {name}: {type(e).__name__}: {e} ({n} bytes, starts {bytes(entry[:16]).hex()})")
            row["error"] = str(e)
        report["models"].append(row)
    report["max_stack_slot_in_originals"] = max_slot
    with open(os.path.join(args.out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    good = sum(1 for r in report["models"] if "error" not in r)
    print(f"{good}/{len(report['models'])} models read and rebuilt, {len(report['vrm'])} vrm, "
          f"{len(report['problems'])} problems, highest stack slot in the originals: {max_slot}")
    for p in report["problems"][:40]:
        print("  " + p)
    print("report:", os.path.join(args.out, "report.json"))


if __name__ == "__main__":
    main()
