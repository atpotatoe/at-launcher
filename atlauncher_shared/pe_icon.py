"""The icon inside a Windows .exe, read straight from its PE resources: no Windows APIs, no Pillow.

`exe_icon_png(path)` returns the largest image of the first icon group as PNG bytes (icons stored as PNG are
returned as they are; BMP/DIB ones are converted), or None. `icon_tint(png)` gives a muted color taken from the
icon, used to tint the generated cover of games without artwork.

Everything is bounds-checked: a truncated, hostile or non-PE file gives None, never an exception.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Optional

RT_ICON = 3
RT_GROUP_ICON = 14
MAX_EXE_BYTES = 512 * 1024 * 1024  # Read at most this much of the file (games put their icon in the first MBs)
MAX_RESOURCE_BYTES = 64 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class _Bad(Exception):
    pass


class _PE:
    def __init__(self, data: bytes) -> None:
        self.data = data
        if len(data) < 64 or data[:2] != b"MZ":
            raise _Bad("not MZ")
        pe = self.u32(0x3C)
        if self.slice(pe, 4) != b"PE\0\0":
            raise _Bad("not PE")
        n_sections = self.u16(pe + 6)
        opt_size = self.u16(pe + 20)
        opt = pe + 24
        magic = self.u16(opt)
        if magic == 0x10B:
            dirs = opt + 96
        elif magic == 0x20B:
            dirs = opt + 112
        else:
            raise _Bad("unknown optional header")
        n_dirs = self.u32(dirs - 4)
        if n_dirs <= 2:
            raise _Bad("no resource directory")
        self.res_rva = self.u32(dirs + 2 * 8)
        self.res_size = self.u32(dirs + 2 * 8 + 4)
        if not self.res_rva or not self.res_size or self.res_size > MAX_RESOURCE_BYTES:
            raise _Bad("no resources")
        self.sections = []
        sec = opt + opt_size
        for i in range(min(n_sections, 96)):
            base = sec + i * 40
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", self.slice(base + 8, 16))
            self.sections.append((vaddr, max(vsize, rsize), raddr, rsize))
        self.res_off = self.rva_to_off(self.res_rva)

    def slice(self, off: int, size: int) -> bytes:
        if off < 0 or size < 0 or off + size > len(self.data):
            raise _Bad("out of bounds")
        return self.data[off : off + size]

    def u16(self, off: int) -> int:
        return struct.unpack_from("<H", self.slice(off, 2))[0]

    def u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.slice(off, 4))[0]

    def rva_to_off(self, rva: int) -> int:
        for vaddr, vsize, raddr, rsize in self.sections:
            if vaddr <= rva < vaddr + vsize and rva - vaddr < rsize:
                return raddr + (rva - vaddr)
        raise _Bad("rva outside sections")

    def _entries(self, dir_off: int) -> list[tuple[int, bool, int, bool]]:
        """(id, has_name, offset, is_dir) for each entry of a resource directory."""
        named = self.u16(dir_off + 12)
        ids = self.u16(dir_off + 14)
        out = []
        for i in range(min(named + ids, 4096)):
            e = dir_off + 16 + i * 8
            name, target = self.u32(e), self.u32(e + 4)
            out.append((name & 0x7FFFFFFF, bool(name & 0x80000000), target & 0x7FFFFFFF, bool(target & 0x80000000)))
        return out

    def _first_data(self, off: int, is_dir: bool, depth: int = 0) -> bytes:
        """The data of the first leaf under a directory (the first language of a resource)."""
        if depth > 4:
            raise _Bad("resource tree too deep")
        if not is_dir:
            leaf = self.res_off + off
            rva, size = self.u32(leaf), self.u32(leaf + 4)
            if size > MAX_RESOURCE_BYTES:
                raise _Bad("resource too big")
            return self.slice(self.rva_to_off(rva), size)
        entries = self._entries(self.res_off + off)
        if not entries:
            raise _Bad("empty directory")
        _, _, child, child_is_dir = entries[0]
        return self._first_data(child, child_is_dir, depth + 1)

    def resources(self, type_id: int) -> dict[int, bytes]:
        """{resource id: data} for every resource of a type with a numeric id."""
        out: dict[int, bytes] = {}
        for tid, named, off, is_dir in self._entries(self.res_off):
            if named or tid != type_id or not is_dir:
                continue
            for rid, rnamed, roff, rdir in self._entries(self.res_off + off):
                try:
                    out[rid if not rnamed else -1 - len(out)] = self._first_data(roff, rdir)
                except _Bad:
                    continue
        return out


def _png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    stride = width * 4
    raw = b"".join(b"\0" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _dib_to_rgba(dib: bytes) -> tuple[int, int, bytes]:
    """A BMP icon image (BITMAPINFOHEADER + pixels + AND mask) as (width, height, RGBA top-down)."""
    if len(dib) < 40:
        raise _Bad("short dib")
    hsize, width, height2, _planes, bpp = struct.unpack_from("<IiiHH", dib, 0)
    compression = struct.unpack_from("<I", dib, 16)[0]
    height = abs(height2) // 2
    if hsize < 40 or not (0 < width <= 512) or not (0 < height <= 512) or compression not in (0, 3):
        raise _Bad("unsupported dib")
    colors = struct.unpack_from("<I", dib, 32)[0] or (1 << bpp if bpp <= 8 else 0)
    pal_off = hsize
    pix_off = pal_off + colors * 4
    stride = ((width * bpp + 31) // 32) * 4
    mask_stride = ((width + 31) // 32) * 4
    mask_off = pix_off + stride * height
    if bpp not in (1, 4, 8, 24, 32) or mask_off > len(dib):
        raise _Bad("unsupported depth")
    palette = [dib[pal_off + i * 4 : pal_off + i * 4 + 3] for i in range(min(colors, 256))] if bpp <= 8 else []
    has_mask = mask_off + mask_stride * height <= len(dib)
    out = bytearray(width * height * 4)
    any_alpha = False
    for y in range(height):
        row = pix_off + (height - 1 - y) * stride  # Bottom-up
        mrow = mask_off + (height - 1 - y) * mask_stride
        for x in range(width):
            if bpp == 32:
                b, g, r, a = dib[row + x * 4 : row + x * 4 + 4]
                any_alpha = any_alpha or a != 0
            elif bpp == 24:
                b, g, r = dib[row + x * 3 : row + x * 3 + 3]
                a = 255
            else:
                bit = x * bpp
                byte = dib[row + bit // 8]
                idx = (byte >> (8 - bpp - bit % 8)) & ((1 << bpp) - 1)
                b, g, r = palette[idx] if idx < len(palette) else (0, 0, 0)
                a = 255
            if bpp != 32 and has_mask and (dib[mrow + x // 8] >> (7 - x % 8)) & 1:
                a = 0
            o = (y * width + x) * 4
            out[o : o + 4] = bytes((r, g, b, a))
    if bpp == 32 and not any_alpha:  # Old 32-bit icons leave alpha at 0 and use the AND mask
        for y in range(height):
            mrow = mask_off + (height - 1 - y) * mask_stride
            for x in range(width):
                masked = has_mask and (dib[mrow + x // 8] >> (7 - x % 8)) & 1
                out[(y * width + x) * 4 + 3] = 0 if masked else 255
    return width, height, bytes(out)


def _group_entries(group: bytes) -> list[tuple[int, int, int]]:
    """(size in px, bits per pixel, RT_ICON id) for each image of an icon group, best first."""
    if len(group) < 6:
        return []
    _reserved, kind, count = struct.unpack_from("<HHH", group, 0)
    if kind != 1:
        return []
    out = []
    for i in range(min(count, 64)):
        off = 6 + i * 14
        if off + 14 > len(group):
            break
        w, h, _cc, _r, _planes, bpp, _bytes, rid = struct.unpack_from("<BBBBHHIH", group, off)
        out.append((max(w or 256, h or 256), bpp, rid))
    return sorted(out, key=lambda e: (e[0], e[1]), reverse=True)


def icon_png_from_bytes(data: bytes) -> Optional[bytes]:
    try:
        pe = _PE(data)
        groups = pe.resources(RT_GROUP_ICON)
        if not groups:
            return None
        icons = pe.resources(RT_ICON)
        # Some games carry a small extra group (a window icon) besides the main one: take the group with the
        # biggest image, the earliest on a tie
        candidates = [e for _gid, g in sorted(groups.items(), key=lambda kv: (kv[0] < 0, kv[0])) for e in [_group_entries(g)] if e]
        if not candidates:
            return None
        best = max(candidates, key=lambda entries: entries[0][0])
        for _size, _bpp, rid in best:
            img = icons.get(rid)
            if not img:
                continue
            if img.startswith(PNG_SIGNATURE):
                return img
            try:
                w, h, rgba = _dib_to_rgba(img)
            except (_Bad, struct.error, IndexError):
                continue
            return _png(w, h, rgba)
    except (_Bad, struct.error, IndexError, ValueError):
        return None
    return None


def exe_icon_png(path: Path | str) -> Optional[bytes]:
    """The .exe's own icon as PNG bytes, or None (not a PE, no icon, unreadable)."""
    try:
        p = Path(path)
        if not p.is_file():
            return None
        with p.open("rb") as fh:
            data = fh.read(MAX_EXE_BYTES)
    except OSError:
        return None
    return icon_png_from_bytes(data)


# ---- Reading a PNG back, for the tint (only what icons use: 8-bit RGB/RGBA, not interlaced) ----


def _decode_png(png: bytes) -> Optional[tuple[int, int, int, bytes]]:
    """(width, height, channels, raw pixels top-down) of a simple PNG, or None."""
    if not png.startswith(PNG_SIGNATURE):
        return None
    pos, idat, ihdr = 8, b"", None
    while pos + 8 <= len(png):
        length, kind = struct.unpack_from(">I4s", png, pos)
        body = png[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body[:13])
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += 12 + length
    if not ihdr:
        return None
    width, height, depth, color, _c, _f, interlace = ihdr
    channels = {2: 3, 6: 4}.get(color)
    if depth != 8 or channels is None or interlace or width * height > 1024 * 1024:
        return None
    try:
        raw = zlib.decompress(idat)
    except zlib.error:
        return None
    stride = width * channels
    if len(raw) < (stride + 1) * height:
        return None
    out = bytearray(stride * height)
    prev = bytearray(stride)
    for y in range(height):
        ftype = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = prev[i]
            ul = prev[i - channels] if i >= channels else 0
            if ftype == 1:
                line[i] = (line[i] + left) & 255
            elif ftype == 2:
                line[i] = (line[i] + up) & 255
            elif ftype == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif ftype == 4:
                p = left + up - ul
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - ul)
                pred = left if pa <= pb and pa <= pc else (up if pb <= pc else ul)
                line[i] = (line[i] + pred) & 255
        out[y * stride : (y + 1) * stride] = line
        prev = line
    return width, height, channels, bytes(out)


def png_size(png: bytes) -> int:
    """The larger side of a PNG, from its header (0 when it isn't one)."""
    if not png.startswith(PNG_SIGNATURE) or len(png) < 24:
        return 0
    width, height = struct.unpack_from(">II", png, 16)
    return max(width, height)


def icon_tint(png: bytes) -> Optional[str]:
    """A muted color from the icon (its average visible color, saturated pixels counting more), as #RRGGBB."""
    decoded = _decode_png(png)
    if decoded is None:
        return None
    width, height, channels, px = decoded
    step = max(1, (width * height) // 4096)  # Sample about 4k pixels
    tr = tg = tb = tw = 0.0
    for i in range(0, width * height, step):
        o = i * channels
        r, g, b = px[o], px[o + 1], px[o + 2]
        a = px[o + 3] if channels == 4 else 255
        if a < 128:
            continue
        sat = max(r, g, b) - min(r, g, b)
        w = 1 + sat / 32
        tr, tg, tb, tw = tr + r * w, tg + g * w, tb + b * w, tw + w
    if tw == 0:
        return None
    r, g, b = tr / tw, tg / tw, tb / tw
    # Keep it quiet next to real cover art: dark, like the built-in tints (#3B4A63...)
    peak = max(r, g, b, 1)
    scale = 100 / peak
    r, g, b = (min(255, int(c * scale)) for c in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


MIN_DRAWN_ICON_PX = 32  # Smaller icons only lend their color to the cover


def cached_exe_icon(exe_path: Optional[str], cache_dir: Path) -> tuple[Optional[bytes], int, Optional[str]]:
    """(icon PNG, its size, tint) for a game's .exe, read once and kept in `cache_dir` (`exe-icon.png`, or an
    `exe-icon.none` marker when the file has none). The icon is None when it's too small to draw."""
    png_file = cache_dir / "exe-icon.png"
    none_file = cache_dir / "exe-icon.none"
    png: Optional[bytes] = None
    try:
        if png_file.is_file():
            png = png_file.read_bytes()
        elif not none_file.exists() and exe_path and str(exe_path).lower().endswith(".exe"):
            png = exe_icon_png(exe_path)
            cache_dir.mkdir(parents=True, exist_ok=True)
            if png:
                png_file.write_bytes(png)
            else:
                none_file.touch()
    except OSError:
        pass
    if not png:
        return None, 0, None
    size = png_size(png)
    return (png if size >= MIN_DRAWN_ICON_PX else None), size, icon_tint(png)


__all__ = ["cached_exe_icon", "exe_icon_png", "icon_png_from_bytes", "icon_tint", "png_size"]
