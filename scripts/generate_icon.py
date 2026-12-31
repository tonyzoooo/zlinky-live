"""Generate the ZLinky Live integration icons (brand/icon.png, brand/icon@2x.png).

Pure stdlib (zlib/struct): renders at 4x and downsamples for anti-aliasing.
Design: rounded-square navy badge with an amber lightning bolt.

Usage: python scripts/generate_icon.py [size] [output_path]
Defaults: 256, custom_components/zlinky_live/brand/icon.png
"""

import struct
import sys
import zlib

SIZE = int(sys.argv[1]) if len(sys.argv) > 1 else 256
OUT = (
    sys.argv[2] if len(sys.argv) > 2 else "custom_components/zlinky_live/brand/icon.png"
)
SS = 4  # supersampling factor
W = SIZE * SS

BG = (13, 71, 161, 255)  # #0D47A1 navy
BOLT = (255, 179, 0, 255)  # #FFB300 amber
MARGIN = 0.06 * W
RADIUS = 0.22 * W

# Lightning bolt polygon, normalized coords (x, y), y down.
BOLT_POLY = [
    (0.60, 0.10),
    (0.27, 0.54),
    (0.46, 0.54),
    (0.39, 0.90),
    (0.73, 0.44),
    (0.54, 0.44),
]


def in_rounded_rect(x, y):
    if not (MARGIN <= x < W - MARGIN and MARGIN <= y < W - MARGIN):
        return False
    cx = min(max(x, MARGIN + RADIUS), W - MARGIN - RADIUS)
    cy = min(max(y, MARGIN + RADIUS), W - MARGIN - RADIUS)
    return (x - cx) ** 2 + (y - cy) ** 2 <= RADIUS**2


def in_polygon(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i][0] * W, poly[i][1] * W
        xj, yj = poly[j][0] * W, poly[j][1] * W
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def render():
    rows = []
    for y in range(W):
        row = bytearray()
        for x in range(W):
            if in_rounded_rect(x + 0.5, y + 0.5):
                color = BOLT if in_polygon(x + 0.5, y + 0.5, BOLT_POLY) else BG
            else:
                color = (0, 0, 0, 0)
            row += bytes(color)
        rows.append(bytes(row))
    return rows


def downsample(rows):
    out = []
    for y in range(SIZE):
        row = bytearray()
        for x in range(SIZE):
            r = g = b = a = 0
            for dy in range(SS):
                src = rows[y * SS + dy]
                for dx in range(SS):
                    i = (x * SS + dx) * 4
                    r += src[i]
                    g += src[i + 1]
                    b += src[i + 2]
                    a += src[i + 3]
            n = SS * SS
            row += bytes((r // n, g // n, b // n, a // n))
        out.append(bytes(row))
    return out


def chunk(tag, data):
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def encode_png(rows):
    raw = b"".join(b"\x00" + row for row in rows)  # filter type 0 per row
    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)  # RGBA
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def main():
    png = encode_png(downsample(render()))
    with open(OUT, "wb") as f:
        f.write(png)
    print(f"wrote {OUT} ({len(png)} bytes, {SIZE}x{SIZE})")


if __name__ == "__main__":
    main()
