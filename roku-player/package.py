#!/usr/bin/env python3
"""Build the install ZIP without copying personal links into the source tree."""

import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import zipfile
import zlib
import struct

SOURCE = Path(__file__).resolve().parent / "channel"
ZIP_DATE = (2026, 12, 5, 0, 0, 0)


def library_json(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or len(rows) > 8:
        raise ValueError("Expected an array of up to eight videos.")
    clean_rows = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Each video needs a title and URL.")
        title, url = row.get("title"), row.get("url")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 74:
            raise ValueError("Video titles must be between 1 and 74 characters.")
        if not isinstance(url, str) or len(url) > 1024:
            raise ValueError("Video URLs must be short HTTPS links.")
        link = urlsplit(url)
        if (
            not re.fullmatch(r"https://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?/[^\s#]+", url, re.I)
            or link.fragment
            or Path(link.path).suffix.lower() not in {".mkv", ".mp4", ".m3u8"}
            or not Path(link.path).stem
        ):
            raise ValueError("Use a direct HTTPS link to an MKV, MP4, or HLS video.")
        clean_rows.append({"title": title.strip(), "url": url})
    return json.dumps(clean_rows, ensure_ascii=False).encode("utf-8")


def tile_png(width, height):
    """Draw a play glyph over a subtle dark gradient."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    pixels = bytearray()
    for y in range(height):
        pixels.append(0)
        ny = y / height
        for x in range(width):
            nx = x / width
            triangle = 0.41 <= nx <= 0.63 and abs(ny - 0.50) <= (0.63 - nx) * 1.17
            if triangle:
                pixels.extend((243, 190, 115))
            else:
                light = round((nx * 0.65 + ny * 0.35) * 23)
                pixels.extend((16 + light, 24 + light, 32 + light))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def build(output, override):
    parsed_library = library_json(override or (SOURCE / "config/library.json"))
    entries = {
        file.relative_to(SOURCE).as_posix(): file.read_bytes()
        for file in sorted(SOURCE.rglob("*"))
        if file.is_file() and not file.name.startswith(".")
    }
    entries["config/library.json"] = parsed_library
    entries["images/tile-hd.png"] = tile_png(290, 218)
    entries["images/tile-sd.png"] = tile_png(214, 144)
    with zipfile.ZipFile(output, "w") as bundle:
        for path, content in sorted(entries.items()):
            info = zipfile.ZipInfo(path, ZIP_DATE)
            bundle.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED)
    print(f"Built {output.name} ({output.stat().st_size} bytes)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--library", type=Path)
    args = parser.parse_args()
    build(args.output, args.library)


if __name__ == "__main__":
    main()
