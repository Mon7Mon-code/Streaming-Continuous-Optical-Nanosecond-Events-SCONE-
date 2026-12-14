"""Write small synthetic .cine files for tests. Never use or commit a real lab recording.

Owner: Moniejan.

Layout (little-endian, matches the verified lab files; see docs/FEATURES.md, F1):

    CINEFILEHEADER (44 B) | BITMAPINFOHEADER (40 B) | setup (filler) | image-offset table
    (ImageCount x int64) | per image: annotation (u32 size, then padding) + biSizeImage bytes
"""

from __future__ import annotations

import struct
from pathlib import Path

CINE_HEADER = struct.Struct("<2sHHHiIiIIIIQ")  # 44 bytes
BITMAP_HEADER = struct.Struct("<IiiHHIIiiII")  # 40 bytes
SETUP_FILLER_SIZE = 128
ANNOTATION_SIZE = 8


def cine_bytes(
    frame_count: int = 3, width: int = 16, height: int = 8, bytes_per_pixel: int = 2
) -> bytes:
    """Return the bytes of a complete, uncompressed synthetic .cine file."""
    bi_size_image = width * height * bytes_per_pixel
    off_image_header = CINE_HEADER.size
    off_setup = off_image_header + BITMAP_HEADER.size
    off_image_offsets = off_setup + SETUP_FILLER_SIZE
    first_frame = off_image_offsets + frame_count * 8
    frame_stride = ANNOTATION_SIZE + bi_size_image
    offsets = [first_frame + i * frame_stride for i in range(frame_count)]

    header = CINE_HEADER.pack(
        b"CI", CINE_HEADER.size, 0, 1, 0, frame_count * 10, 0, frame_count,
        off_image_header, off_setup, off_image_offsets, 0,
    )  # fmt: skip
    bitmap = BITMAP_HEADER.pack(
        BITMAP_HEADER.size, width, height, 1, 8 * bytes_per_pixel, 0, bi_size_image, 0, 0, 0, 0
    )
    table = struct.pack(f"<{frame_count}q", *offsets)
    frames = b"".join(
        struct.pack("<I", ANNOTATION_SIZE)
        + b"\0" * (ANNOTATION_SIZE - 4)
        + bytes([i % 256]) * bi_size_image
        for i in range(frame_count)
    )
    return header + bitmap + b"\0" * SETUP_FILLER_SIZE + table + frames


def write_cine(path: Path, **kwargs: int) -> Path:
    """Write a complete synthetic .cine to ``path`` and return the path."""
    path.write_bytes(cine_bytes(**kwargs))
    return path
