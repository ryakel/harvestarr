"""Plain colored posters, drawn here so that no real artwork is needed."""

import colorsys
import struct
import zlib

WIDTH, HEIGHT = 100, 150


def draw(number: int) -> bytes:
    """A PNG that fades from one color to another, different for each number."""
    hue = number * 0.381966 % 1

    def color(share: float) -> bytes:
        parts = colorsys.hsv_to_rgb((hue + share * 0.12) % 1, 0.55, 0.75 - share * 0.45)
        return bytes(int(part * 255) for part in parts)

    rows = b"".join(b"\0" + color(y / HEIGHT) * WIDTH for y in range(HEIGHT))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
