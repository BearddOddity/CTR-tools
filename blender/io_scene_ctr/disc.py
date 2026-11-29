# SPDX-License-Identifier: GPL-2.0-only
# Part of CTR-tools (https://github.com/CTR-tools/CTR-tools).
"""The game's own files, read where they are: a disc image (.bin, .iso, .img or its .cue; raw 2352 or cooked 2048
byte sectors), an extracted disc folder, a folder holding either, or BIGFILE.BIG itself. Nothing is copied: each
entry is read from the disc when it is asked for.

The BIGFILE's names come from CTR-tools' file lists (data/big_*_release.txt), picked by the number of entries.
"""

import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
SYNC = b"\x00" + b"\xff" * 10 + b"\x00"
IMAGES = (".bin", ".iso", ".img")
NAME_LISTS = ("big_usa_release.txt", "big_pal_release.txt")


class DiscError(Exception):
    pass


class Image:
    """ISO 9660 in raw (2352) or cooked (2048) sectors."""

    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        head = self.f.read(16)
        self.raw = head[:12] == SYNC
        self.sector_size = 2352 if self.raw else 2048
        mode = head[15] if self.raw else 0
        self.user_at = (24 if mode == 2 else 16) if self.raw else 0

    def close(self):
        self.f.close()

    def sector(self, lba):
        self.f.seek(lba * self.sector_size + self.user_at)
        return self.f.read(2048)

    def read(self, lba, size):
        if not self.raw:
            self.f.seek(lba * 2048)
            return self.f.read(size)
        out = bytearray()
        for i in range((size + 2047) // 2048):
            out += self.sector(lba + i)
        return bytes(out[:size])

    def find(self, name):
        pvd = self.sector(16)
        if pvd[1:6] != b"CD001":
            raise DiscError(f"{os.path.basename(self.path)} is not a PlayStation disc image (no ISO 9660 volume)")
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
        raise DiscError(f"no {name} on {os.path.basename(self.path)}: is it Crash Team Racing?")


def _cue_image(path):
    folder = os.path.dirname(path)
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.upper().startswith("FILE"):
                name = line[4:].strip()
                name = name[1:name.index('"', 1)] if name.startswith('"') else name.split()[0]
                return os.path.join(folder, name)
    raise DiscError(f"{os.path.basename(path)} names no image file")


def locate(path):
    """("big", BIGFILE.BIG path) or ("image", disc image path) for what the person picked."""
    path = os.path.abspath(path)
    if os.path.isfile(path):
        low = path.lower()
        if os.path.basename(low) == "bigfile.big":
            return "big", path
        if low.endswith(".cue"):
            return "image", _cue_image(path)
        return "image", path
    if not os.path.isdir(path):
        raise DiscError(f"{path} doesn't exist")
    images = []
    for root, dirs, files in os.walk(path):
        dirs.sort()
        if root[len(path):].count(os.sep) >= 4:
            dirs[:] = []
        for f in sorted(files):
            if f.upper() == "BIGFILE.BIG":
                return "big", os.path.join(root, f)
            if f.lower().endswith(IMAGES):
                images.append(os.path.join(root, f))
    # The biggest image file is the disc (a folder may hold a small .bin beside it).
    images = [p for p in images if os.path.getsize(p) > 64 * 1024 * 1024] or images
    if images:
        return "image", max(images, key=os.path.getsize)
    raise DiscError(f"no Crash Team Racing disc in {path}: pick the .bin/.iso, its .cue, or BIGFILE.BIG")


def load_names(count):
    """Entry index -> name (forward slashes) from the file list made for a BIGFILE of this many entries."""
    best = {}
    for fname in NAME_LISTS:
        names = {}
        with open(os.path.join(HERE, "data", fname), encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip().isdigit():
                        names[int(k)] = v.strip().replace("\\", "/")
        if names and max(names) + 1 == count:
            return names
        if not best:
            best = names
    return best


class BigFile:
    def __init__(self, path):
        self.source = path
        kind, where = locate(path)
        self.where = where
        self.image = self.f = None
        try:
            self._open(kind, where)
        except Exception:
            self.close()
            raise
        self.names = load_names(self.count)

    def _open(self, kind, where):
        if kind == "big":
            self.image = None
            self.f = open(where, "rb")
            self.base = 0
            head = self._raw(0, 8)
        else:
            self.image = Image(where)
            self.base, _size = self.image.find("BIGFILE.BIG")
            head = self.image.read(self.base, 8)
        self.count = struct.unpack_from("<I", head, 4)[0]
        if not 0 < self.count < 10000:
            raise DiscError(f"{os.path.basename(where)}: BIGFILE.BIG doesn't look right ({self.count} entries)")
        table = self._read_at(0, 8 + 8 * self.count)
        self.entries = [struct.unpack_from("<II", table, 8 + 8 * i) for i in range(self.count)]

    def close(self):
        for f in (self.image, self.f):
            if f is not None:
                f.close()

    def _raw(self, offset, size):
        self.f.seek(offset)
        return self.f.read(size)

    def _read_at(self, sector, size):
        if self.image is None:
            return self._raw(sector * 2048, size)
        return self.image.read(self.base + sector, size)

    def name(self, i):
        return self.names.get(i, f"{i:03d}.bin")

    def index(self, name):
        name = name.replace("\\", "/").lower()
        for i, n in self.names.items():
            if n.lower() == name:
                return i
        raise DiscError(f"{name} is not in this BIGFILE")

    def read(self, i):
        sector, size = self.entries[i]
        return self._read_at(sector, size)

    def read_name(self, name):
        return self.read(self.index(name))

    def models(self):
        """(index, name) of every model (.ctr) with something in it."""
        return [(i, n) for i, n in sorted(self.names.items())
                if n.lower().endswith(".ctr") and i < self.count and self.entries[i][1] > 0]


def vram_names(model_name, names):
    """The VRAM files a model's textures are in, in load order: the shared pack, then its own (a .vrm beside it
    with the same name), or for the trophy, boss and cutscene models the cutscene layout its number picks."""
    have = {n.lower() for n in names.values()}
    out = ["packs/shared.vrm"]
    low = model_name.lower()
    own = low[:-4] + ".vrm"
    if own in have:
        out.append(own)
    elif low.startswith("models/") and not low.startswith("models/racers/"):
        stem = os.path.basename(low)[:-4]
        out.append("models/cutscenes2.vrm" if stem.endswith("2") else "models/cutscenes1.vrm")
    return [n for n in out if n in have]
