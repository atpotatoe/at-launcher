"""Reading a game's icon out of its .exe (PE resources), and the generated cover that shows it."""

from __future__ import annotations

import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from atlauncher_shared.pe_icon import _decode_png, cached_exe_icon, exe_icon_png, icon_png_from_bytes, icon_tint, png_size
from atlauncher_shared.placeholder_art import placeholder_svg


def dib_32(size: int, rgba: tuple[int, int, int, int]) -> bytes:
    """A 32-bit BMP icon image: header (height doubled for the AND mask), BGRA pixels bottom-up, then the mask."""
    r, g, b, a = rgba
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = bytes((b, g, r, a)) * (size * size)
    mask = b"\0" * (((size + 31) // 32) * 4 * size)
    return header + pixels + mask


def tiny_png(size: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    raw = b"".join(b"\0" + bytes(rgb + (255,)) * size for _ in range(size))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def build_pe(icons: dict[int, bytes], groups: dict[int, list[tuple[int, int]]]) -> bytes:
    """A minimal PE32+ whose only section is .rsrc, holding RT_ICON images and RT_GROUP_ICON groups.

    `groups` maps a group id to [(size px, icon id)]."""
    sect_rva, sect_off = 0x1000, 0x200

    leaves: list[tuple[int, int, bytes]] = [(3, rid, data) for rid, data in icons.items()]
    for gid, entries in groups.items():
        body = struct.pack("<HHH", 0, 1, len(entries))
        for size, rid in entries:
            body += struct.pack("<BBBBHHIH", size % 256, size % 256, 0, 0, 1, 32, len(icons[rid]), rid)
        leaves.append((14, gid, body))

    types = sorted({t for t, _, _ in leaves})
    # Layout: root dir, one dir per type, one dir per (type, id) with one language, data entries, then the data
    def dir_header(n: int) -> bytes:
        return struct.pack("<IIHHHH", 0, 0, 0, 0, 0, n)

    root_size = 16 + 8 * len(types)
    type_dirs, name_dirs, entries_blob, data_blob = b"", b"", b"", b""
    by_type = {t: [(rid, data) for tt, rid, data in leaves if tt == t] for t in types}
    type_dir_offs, off = {}, root_size
    for t in types:
        type_dir_offs[t] = off
        off += 16 + 8 * len(by_type[t])
    name_dir_offs, n = {}, off
    for t in types:
        for rid, _ in by_type[t]:
            name_dir_offs[(t, rid)] = n
            n += 16 + 8
    entry_offs, e = {}, n
    for t in types:
        for rid, _ in by_type[t]:
            entry_offs[(t, rid)] = e
            e += 16
    data_offs, d = {}, e
    for t in types:
        for rid, data in by_type[t]:
            data_offs[(t, rid)] = d
            d += (len(data) + 7) // 8 * 8

    root = dir_header(len(types)) + b"".join(struct.pack("<II", t, 0x80000000 | type_dir_offs[t]) for t in types)
    for t in types:
        type_dirs += dir_header(len(by_type[t])) + b"".join(
            struct.pack("<II", rid, 0x80000000 | name_dir_offs[(t, rid)]) for rid, _ in by_type[t]
        )
    for t in types:
        for rid, data in by_type[t]:
            name_dirs += dir_header(1) + struct.pack("<II", 1033, entry_offs[(t, rid)])
            entries_blob += struct.pack("<IIII", sect_rva + data_offs[(t, rid)], len(data), 0, 0)
            data_blob += data + b"\0" * ((len(data) + 7) // 8 * 8 - len(data))
    rsrc = root + type_dirs + name_dirs + entries_blob + data_blob

    pe_off = 0x80
    dos = b"MZ" + b"\0" * 58 + struct.pack("<I", pe_off)
    dos += b"\0" * (pe_off - len(dos))
    opt_size = 112 + 16 * 8
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, opt_size, 0x22)
    opt = struct.pack("<H", 0x20B) + b"\0" * 106 + struct.pack("<I", 16)
    dirs = [(0, 0)] * 16
    dirs[2] = (sect_rva, len(rsrc))
    opt += b"".join(struct.pack("<II", a, s) for a, s in dirs)
    section = b".rsrc\0\0\0" + struct.pack("<IIIIIIHHI", len(rsrc), sect_rva, len(rsrc), sect_off, 0, 0, 0, 0, 0x40000040)
    headers = dos + coff + opt + section
    return headers + b"\0" * (sect_off - len(headers)) + rsrc


class PEIconTest(unittest.TestCase):
    def test_biggest_bmp_image_becomes_a_png(self) -> None:
        exe = build_pe({1: dib_32(16, (255, 0, 0, 255)), 2: dib_32(48, (0, 128, 255, 255))}, {1: [(16, 1), (48, 2)]})
        png = icon_png_from_bytes(exe)
        self.assertIsNotNone(png)
        self.assertEqual(png_size(png), 48)
        w, h, ch, px = _decode_png(png)
        self.assertEqual((w, h, ch), (48, 48, 4))
        self.assertEqual(px[:4], bytes((0, 128, 255, 255)))

    def test_png_images_are_returned_as_they_are(self) -> None:
        stored = tiny_png(64, (10, 200, 30))
        exe = build_pe({5: stored}, {1: [(64, 5)]})
        self.assertEqual(icon_png_from_bytes(exe), stored)

    def test_the_group_with_the_biggest_image_wins(self) -> None:
        exe = build_pe(
            {1: dib_32(32, (1, 1, 1, 255)), 2: tiny_png(128, (200, 50, 50))},
            {1: [(32, 1)], 2: [(128, 2)]},
        )
        self.assertEqual(png_size(icon_png_from_bytes(exe)), 128)

    def test_broken_files_give_none(self) -> None:
        good = build_pe({1: dib_32(32, (1, 2, 3, 255))}, {1: [(32, 1)]})
        for bad in (b"", b"MZ", b"not an exe at all", good[:300], good[:-40], b"MZ" + b"\xff" * 400):
            self.assertIsNone(icon_png_from_bytes(bad))
        self.assertIsNone(exe_icon_png("/nonexistent/game.exe"))

    def test_tint_follows_the_icon_but_stays_dark(self) -> None:
        tint = icon_tint(tiny_png(32, (220, 40, 40)))
        r, g, b = (int(tint[i : i + 2], 16) for i in (1, 3, 5))
        self.assertGreater(r, g)
        self.assertLessEqual(max(r, g, b), 110)

    def test_cache_reads_the_exe_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe = base / "Game.exe"
            exe.write_bytes(build_pe({1: dib_32(64, (0, 0, 255, 255))}, {1: [(64, 1)]}))
            png, px, tint = cached_exe_icon(str(exe), base / "art")
            self.assertEqual(px, 64)
            self.assertTrue(tint)
            exe.unlink()  # From now on the cached copy is used
            self.assertEqual(cached_exe_icon(str(exe), base / "art")[0], png)
            # A file without an icon is remembered too
            plain = base / "Plain.exe"
            plain.write_bytes(b"MZ" + b"\0" * 100)
            self.assertEqual(cached_exe_icon(str(plain), base / "art2"), (None, 0, None))
            self.assertTrue((base / "art2" / "exe-icon.none").exists())

    def test_cover_embeds_the_icon_and_tint(self) -> None:
        png = tiny_png(64, (200, 30, 30))
        svg = placeholder_svg("Psych Engine", "cover", "Proton", "Standalone", icon_png=png, icon_px=64, tint="#641E1E")
        self.assertIn("data:image/png;base64,", svg)
        self.assertIn("#641E1E", svg)
        self.assertIn("image-rendering:pixelated", svg)  # Small icons keep crisp pixels
        self.assertNotIn("data:image", placeholder_svg("Psych Engine", "cover"))
        self.assertNotIn("<script", svg)


if __name__ == "__main__":
    unittest.main()
