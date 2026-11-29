# SPDX-License-Identifier: GPL-2.0-only
"""Reading models out of a disc image, without Blender: python blender/tests/test_disc.py"""

import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "io_scene_ctr"))
sys.path.insert(0, HERE)

import ctr_model as cm  # noqa: E402
import disc  # noqa: E402
import vram as vr  # noqa: E402
from test_ctr_model import VramTests, build  # noqa: E402

COUNT = 607                     # the USA BIGFILE
CRASH, SHARED, PAPU, CUT1 = 242, 258, 476, 364


def bigfile(entries):
    """A BIGFILE.BIG: entries {index: bytes}, the rest empty."""
    data, table, sector = bytearray(), [], (8 + 8 * COUNT + 2047) // 2048
    for i in range(COUNT):
        e = entries.get(i, b"")
        table.append((sector if e else 0, len(e)))
        padded = e + b"\0" * (-len(e) % 2048)
        data += padded
        sector += len(padded) // 2048
    head = struct.pack("<II", 0, COUNT) + b"".join(struct.pack("<II", *t) for t in table)
    return head.ljust(-(-len(head) // 2048) * 2048, b"\0") + data


def dir_record(name, lba, size, flags=0):
    ident = name.encode()
    n = 33 + len(ident) + (len(ident) + 1) % 2
    return (struct.pack("<BB", n, 0) + struct.pack("<I", lba) + struct.pack(">I", lba) + struct.pack("<I", size)
            + struct.pack(">I", size) + b"\0" * 7 + bytes([flags, 0, 0]) + struct.pack("<H", 1) + struct.pack(">H", 1)
            + bytes([len(ident)]) + ident).ljust(n, b"\0")


def iso(big):
    """A cooked (2048) ISO 9660 image with BIGFILE.BIG in its root."""
    root_lba, big_lba = 18, 19
    root = (dir_record("\0", root_lba, 2048, 2) + dir_record("\1", root_lba, 2048, 2)
            + dir_record("BIGFILE.BIG;1", big_lba, len(big))).ljust(2048, b"\0")
    pvd = bytearray(2048)
    pvd[0:6] = b"\x01CD001"
    pvd[156:156 + 34] = dir_record("\0", root_lba, 2048, 2)
    return bytes(16 * 2048) + bytes(pvd) + b"\xff" + bytes(2047) + root + big


def raw(image):
    out = bytearray()
    for i in range(len(image) // 2048):
        out += disc.SYNC + b"\0\0\0\x02" + b"\0" * 8 + image[i * 2048:(i + 1) * 2048] + b"\0" * 280
    return bytes(out)


class DiscTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        model, *_ = build(textured=True)
        cls.model = cm.write_model(model)
        tim = VramTests().tim(0, 576, 0, 64, 4, [0x2110] * 256, (48, 250, 16, [0] + [0x7FFF] * 15))
        cls.vrm = struct.pack("<II", 0x20, len(tim)) + tim + b"\0\0\0\0"
        cls.big = bigfile({CRASH: cls.model, SHARED: cls.vrm, PAPU: cls.model, CUT1: cls.vrm})
        cls.image = iso(cls.big)

    def write(self, rel, data):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def check(self, big):
        self.assertEqual(big.count, COUNT)
        self.assertEqual(big.name(CRASH), "models/racers/hi/crash.ctr")
        self.assertEqual(big.read(CRASH), self.model)
        self.assertEqual([i for i, _n in big.models()], [CRASH, PAPU])
        self.assertEqual(cm.read_model(big.read(CRASH)).name, "cube")
        v = vr.Vram().load(big.read_name("packs/shared.vrm"))
        self.assertEqual(v.word(48 + 1, 250), 0x7FFF)
        big.close()

    def test_cooked_iso(self):
        self.check(disc.BigFile(self.write("cooked/ctr.iso", self.image)))

    def test_raw_bin_and_cue(self):
        self.write("raw/CTR (USA).bin", raw(self.image))
        cue = self.write("raw/CTR (USA).cue", b'FILE "CTR (USA).bin" BINARY\n  TRACK 01 MODE2/2352\n')
        self.check(disc.BigFile(cue))

    def test_folder_with_image_or_extracted(self):
        self.write("folder/disc/ctr.iso", self.image)
        self.check(disc.BigFile(os.path.join(self.tmp, "folder")))
        self.write("extracted/CTR/BIGFILE.BIG", self.big)
        self.check(disc.BigFile(os.path.join(self.tmp, "extracted")))
        self.check(disc.BigFile(os.path.join(self.tmp, "extracted", "CTR", "BIGFILE.BIG")))

    def test_not_a_disc(self):
        path = self.write("junk/x.iso", bytes(40 * 2048))
        with self.assertRaises(disc.DiscError):
            disc.BigFile(path)
        os.makedirs(os.path.join(self.tmp, "empty"), exist_ok=True)
        with self.assertRaises(disc.DiscError):
            disc.BigFile(os.path.join(self.tmp, "empty"))

    def test_vram_names(self):
        names = disc.load_names(COUNT)
        self.assertEqual(disc.vram_names("models/racers/hi/crash.ctr", names), ["packs/shared.vrm"])
        self.assertEqual(disc.vram_names("models/boss_body/papubody1.ctr", names),
                         ["packs/shared.vrm", "models/cutscenes1.vrm"])
        self.assertEqual(disc.vram_names("models/trophy_win/crashdance2.ctr", names),
                         ["packs/shared.vrm", "models/cutscenes2.vrm"])
        self.assertEqual(disc.vram_names("models/misc/aku1.ctr", names), ["packs/shared.vrm", "models/misc/aku1.vrm"])
        self.assertEqual(max(disc.load_names(723)), 722)   # PAL


if __name__ == "__main__":
    unittest.main()
